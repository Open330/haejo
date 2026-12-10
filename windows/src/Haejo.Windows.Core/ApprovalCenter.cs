using System.Text.Json;
using System.Text.Json.Nodes;

namespace Haejo.Windows.Core;

public enum ApprovalChoice { Once, Task, Always, Deny }

/// <summary>
/// Menu approval (opt-in, <c>require_menu_approval</c>), ported from setup/ApprovalCenter.swift.
/// The CLI asks here for consequential confirm steps; the person answers on a card. Grants given
/// on a card (this task, always) answer later requests at once. This process is the only place a
/// decision or grant is made: the pipe has no operation that decides, it only asks, claims and
/// consumes. Windows has no helper, so the native operations are refused.
/// </summary>
public sealed class ApprovalCenter
{
    public sealed class Request
    {
        internal Request(string id, JsonObject request, JsonArray items, DateTimeOffset created)
        {
            Id = id; Body = request; Items = items; Created = created;
        }
        public string Id { get; }
        public JsonObject Body { get; }
        public JsonArray Items { get; }
        public DateTimeOffset Created { get; }
        /// <summary>pending allowed denied expired timeout claimed completed partial</summary>
        public string Status { get; internal set; } = "pending";
        public string Scope { get; internal set; } = "";
        internal string? RunId;
        internal readonly HashSet<int> Consumed = [];
        internal readonly ManualResetEventSlim Decided = new(false);
        public bool IsRuntime => Id.StartsWith("rt_", StringComparison.Ordinal);
    }

    sealed record Grant(string Key, string Owner, DateTimeOffset Expires);

    public static readonly TimeSpan PendingLifetime = TimeSpan.FromMinutes(30);
    public static readonly TimeSpan TaskLifetime = TimeSpan.FromHours(1);

    readonly object state = new();
    readonly Dictionary<string, Request> requests = [];
    readonly List<Grant> taskGrants = [];
    readonly TimeProvider clock;

    public ApprovalCenter(string productDirectory, TimeProvider? clock = null)
    {
        Directory = productDirectory;
        this.clock = clock ?? TimeProvider.System;
    }

    public string Directory { get; }
    public string AlwaysPath => Path.Combine(Directory, "approvals", "always.json");

    /// <summary>Shows a card for the request: (request, how long it may stay, whether broader choices may be offered).</summary>
    public Action<Request, TimeSpan, bool> Present { get; set; } = (_, _, _) => { };

    /// <summary>
    /// The signer of the app a request targets, resolved here and never taken from the caller.
    /// null means "cannot tell one app": such a request gets no broader grant. Windows does not
    /// resolve Authenticode signers yet, so every request is unidentified (once / deny only).
    /// </summary>
    public Func<string, string?> TeamResolver { get; set; } = _ => null;

    // ------------------------------------------------------------------ protocol

    /// <param name="callerGone">The asker closed its end: a runtime card ends with it.</param>
    /// <param name="stopping">The server is shutting down: every wait returns now, so its pipe can close.</param>
    public JsonObject Handle(JsonObject message, Func<bool>? callerGone = null, Func<bool>? stopping = null)
    {
        stopping ??= () => false;
        var gone = callerGone ?? (() => false);
        callerGone = () => gone() || stopping();
        return (message["op"] as JsonValue)?.TryGetValue(out string? op) == true ? op switch
        {
            "plan" => Plan(message, stopping),
            "resume" => Resume(message),
            "claim" => Claim(message),
            "consume" => Consume(message),
            "finish" => Finish(message),
            "runtime" => Runtime(message, callerGone),
            // Only a signed helper may ask about native input; there is none on Windows.
            "native_check" => new JsonObject { ["status"] = "refused" },
            _ => new JsonObject { ["status"] = "invalid" },
        } : new JsonObject { ["status"] = "invalid" };
    }

    static string? Str(JsonNode? node) => node is JsonValue v && v.TryGetValue(out string? s) ? s : null;
    static double? Num(JsonNode? node) => node is JsonValue v && v.GetValueKind() == JsonValueKind.Number
        && double.TryParse(v.ToJsonString(), System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out var d)
        && double.IsFinite(d) ? d : null;
    static int? Int(JsonNode? node) => Num(node) is double d && d == Math.Floor(d) && Math.Abs(d) < int.MaxValue ? (int)d : null;

    public static string Key(JsonObject request, JsonObject item)
    {
        var effects = (item["effects"] as JsonArray ?? []).Select(Str).OfType<string>().Order(StringComparer.Ordinal);
        return string.Join('\u001f', Str(request["target"]) ?? "", Str(request["team"]) ?? "",
            string.Join(',', effects), Str(item["destination"]) ?? "", Str(item["object_type"]) ?? "");
    }

    static IEnumerable<string> Effects(JsonObject item) => (item["effects"] as JsonArray ?? []).Select(Str).OfType<string>();

    /// <summary>Payments and credential entry are approved one at a time, never by a broader grant.</summary>
    public static bool Sensitive(JsonObject item) =>
        Str(item["class"]) is "financial" or "credential" || Effects(item).Any(e => e is "financial" or "credential");

    public static bool IrreversibleDelete(JsonObject item) =>
        Effects(item).Contains("delete") && Str(item["reversibility"]) == "irreversible";

    public static string TaskHint(JsonObject request) => Str(request["task_hint"]) ?? "";

    public static bool Identifiable(JsonObject request) => !(request["unidentified"] is JsonValue v && v.TryGetValue(out bool b) && b);

    /// <summary>Which choices a card may offer for these items.</summary>
    public static IReadOnlyList<ApprovalChoice> Choices(IEnumerable<JsonObject> items, bool task = true, bool identified = true)
    {
        if (!identified) return [ApprovalChoice.Once, ApprovalChoice.Deny];
        var list = items.ToList();
        var result = new List<ApprovalChoice> { ApprovalChoice.Once };
        if (task && !list.Any(Sensitive)) result.Add(ApprovalChoice.Task);
        if (!list.Any(i => Sensitive(i) || IrreversibleDelete(i))) result.Add(ApprovalChoice.Always);
        result.Add(ApprovalChoice.Deny);
        return result;
    }

    public IReadOnlyList<ApprovalChoice> ChoicesFor(Request entry, bool offerBroader) => offerBroader
        ? Choices(entry.Items.OfType<JsonObject>(), task: TaskHint(entry.Body).Length > 0, identified: Identifiable(entry.Body))
        : [ApprovalChoice.Once, ApprovalChoice.Deny];

    /// <summary>Sorted-key JSON, so equal values compare equal whatever order the caller wrote.</summary>
    public static string Canonical(JsonNode? node) => node switch
    {
        null => "null",
        JsonObject o => "{" + string.Join(',', o.OrderBy(p => p.Key, StringComparer.Ordinal)
            .Select(p => JsonSerializer.Serialize(p.Key) + ":" + Canonical(p.Value))) + "}",
        JsonArray a => "[" + string.Join(',', a.Select(Canonical)) + "]",
        JsonValue v when Num(v) is double d => d.ToString("R", System.Globalization.CultureInfo.InvariantCulture),
        _ => node.ToJsonString(),
    };

    JsonObject Identified(JsonObject raw)
    {
        var copy = (JsonObject)raw.DeepClone();
        var team = TeamResolver(Str(raw["target"]) ?? "");
        if (team is not null) { copy["team"] = team; copy.Remove("unidentified"); }
        else { copy["team"] = null; copy["unidentified"] = true; }
        return copy;
    }

    bool CoveredLocked(JsonObject request, JsonObject item)
    {
        if (Sensitive(item) || !Identifiable(request)) return false;
        var key = Key(request, item);
        var owner = TaskHint(request);
        var now = clock.GetUtcNow();
        if (owner.Length > 0 && taskGrants.Any(g => g.Key == key && g.Owner == owner && g.Expires > now)) return true;
        return !IrreversibleDelete(item) && LoadAlways().Contains(key);
    }

    public bool Covered(JsonObject request, JsonObject item) { lock (state) return CoveredLocked(request, item); }

    string NewId(string prefix, int length) => prefix + Guid.NewGuid().ToString("N")[..length];

    static TimeSpan Wait(JsonObject message, double fallback, double max) =>
        TimeSpan.FromSeconds(Math.Min(Math.Max(Num(message["wait"]) ?? fallback, 1), max));

    /// <summary>Waits for the decision in slices so a caller that leaves ends its card.</summary>
    void Await(Request entry, TimeSpan wait, Func<bool> callerGone, string onTimeout, Func<bool>? stopping = null)
    {
        // Real elapsed time (a monotonic timestamp), not the wall clock grants use.
        var started = clock.GetTimestamp();
        while (!entry.Decided.Wait(TimeSpan.FromMilliseconds(250)))
        {
            if (stopping?.Invoke() == true) break;
            if (callerGone()) { lock (state) if (entry.Status == "pending") entry.Status = "cancelled"; break; }
            if (clock.GetElapsedTime(started) >= wait) { if (onTimeout.Length > 0) lock (state) if (entry.Status == "pending") entry.Status = onTimeout; break; }
        }
    }

    JsonObject Plan(JsonObject message, Func<bool> stopping)
    {
        if (message["request"] is not JsonObject raw || raw["items"] is not JsonArray items || items.Count == 0
            || items.Any(i => i is not JsonObject)) return new() { ["status"] = "invalid" };
        var request = Identified(raw);
        var entry = new Request(NewId("ap_", 16), request, (JsonArray)items.DeepClone(), clock.GetUtcNow());
        bool immediate;
        lock (state)
        {
            Prune();
            requests[entry.Id] = entry;
            immediate = entry.Items.OfType<JsonObject>().All(i => CoveredLocked(request, i));
            if (immediate) { entry.Status = "allowed"; entry.Scope = "grant"; }
        }
        if (immediate) return new() { ["status"] = "allowed", ["approval_id"] = entry.Id, ["scope"] = "grant" };
        Present(entry, PendingLifetime, true);
        // The card stays up for its own lifetime; this call only waits so long, then says pending.
        // A caller that leaves does not cancel it: the card can still be resumed with --approval.
        // A server that stops ends only this wait, never the card.
        Await(entry, Wait(message, 45, 120), () => false, "", stopping);
        lock (state)
        {
            return new() { ["status"] = entry.Status, ["approval_id"] = entry.Id, ["scope"] = entry.Scope };
        }
    }

    JsonObject Resume(JsonObject message)
    {
        if (Str(message["approval_id"]) is not string id || message["request"] is not JsonObject raw)
            return new() { ["status"] = "invalid" };
        var request = Identified(raw);
        lock (state)
        {
            Prune();
            if (!requests.TryGetValue(id, out var entry)) return new() { ["status"] = "expired", ["approval_id"] = id };
            // The whole approved request must be the same: steps, contracts, recipients, payloads and app.
            foreach (var field in new[] { "flow_digest", "params_digest", "target", "team", "task_hint", "window_id" })
                if (Canonical(entry.Body[field]) != Canonical(request[field]))
                    return new() { ["status"] = "mismatch", ["approval_id"] = id };
            if (Canonical(entry.Items) != Canonical(request["items"] ?? new JsonArray()))
                return new() { ["status"] = "mismatch", ["approval_id"] = id };
            return new() { ["status"] = entry.Status, ["approval_id"] = id, ["scope"] = entry.Scope };
        }
    }

    JsonObject Claim(JsonObject message)
    {
        if (Str(message["approval_id"]) is not string id || Str(message["run_id"]) is not { Length: > 0 } run)
            return new() { ["ok"] = false, ["reason"] = "invalid" };
        lock (state)
        {
            if (!requests.TryGetValue(id, out var entry)) return new() { ["ok"] = false, ["reason"] = "expired" };
            if (entry.Status != "allowed" || entry.RunId is not null)
                return new() { ["ok"] = false, ["reason"] = entry.RunId is not null ? "claimed" : entry.Status };
            entry.RunId = run; entry.Status = "claimed";
            return new() { ["ok"] = true };
        }
    }

    /// <summary>Check and spend in one step: the run owns the request, the item and payload match,
    /// the step has not been spent, and a broader grant still stands.</summary>
    JsonObject Consume(JsonObject message)
    {
        if (Str(message["approval_id"]) is not string id || Str(message["run_id"]) is not string run
            || Int(message["step"]) is not int step) return new() { ["ok"] = false, ["reason"] = "invalid" };
        var digest = Str(message["payload_digest"]);
        lock (state)
        {
            if (!requests.TryGetValue(id, out var entry) || entry.Status != "claimed" || entry.RunId != run
                || entry.Items.OfType<JsonObject>().FirstOrDefault(i => Int(i["step"]) == step) is not JsonObject item
                || Str(item["payload_digest"]) is not string expected || expected != digest)
                return new() { ["ok"] = false, ["reason"] = "mismatch" };
            if (entry.Consumed.Contains(step)) return new() { ["ok"] = false, ["reason"] = "consumed" };
            if (entry.Scope != "once" && !CoveredLocked(entry.Body, item)) return new() { ["ok"] = false, ["reason"] = "revoked" };
            entry.Consumed.Add(step);
            return new() { ["ok"] = true };
        }
    }

    JsonObject Finish(JsonObject message)
    {
        if (Str(message["approval_id"]) is not string id || Str(message["run_id"]) is not string run)
            return new() { ["ok"] = false };
        lock (state)
        {
            if (!requests.TryGetValue(id, out var entry) || entry.RunId != run) return new() { ["ok"] = false };
            entry.Status = Str(message["outcome"]) == "completed" ? "completed" : "partial";
            return new() { ["ok"] = true };
        }
    }

    JsonObject Runtime(JsonObject message, Func<bool> callerGone)
    {
        var item = message["item"] as JsonObject;
        var request = Identified(new JsonObject
        {
            ["target"] = Str(message["target"]) ?? "",
            ["task_hint"] = Str(message["task_hint"]),
        });
        if (item is not null && Covered(request, item)) return new() { ["status"] = "allowed", ["scope"] = "grant" };
        var described = (JsonObject?)item?.DeepClone() ?? [];
        if (described["describe"] is null) described["describe"] = (Str(message["question"]) ?? "") is var q && q.Length > 4000 ? q[..4000] : q;
        var entry = new Request(NewId("rt_", 8), request, [described], clock.GetUtcNow());
        var wait = Wait(message, 600, 600);
        lock (state) { Prune(); requests[entry.Id] = entry; }
        Present(entry, wait, item is not null);
        Await(entry, wait, callerGone, "timeout");
        lock (state)
        {
            requests.Remove(entry.Id);
            return new() { ["status"] = entry.Status == "pending" ? "timeout" : entry.Status, ["scope"] = entry.Scope };
        }
    }

    // ------------------------------------------------------------------ decisions

    /// <summary>The person's answer on a card. Only choices the card offered reach here.</summary>
    public void Decide(Request entry, ApprovalChoice choice)
    {
        var always = false;
        lock (state)
        {
            if (entry.Status != "pending") return;
            switch (choice)
            {
                case ApprovalChoice.Deny: entry.Status = "denied"; break;
                case ApprovalChoice.Once: entry.Status = "allowed"; entry.Scope = "once"; break;
                case ApprovalChoice.Task:
                    // Bound to the task that asked; another task gets its own card.
                    entry.Status = "allowed"; entry.Scope = "task";
                    var owner = TaskHint(entry.Body);
                    foreach (var item in entry.Items.OfType<JsonObject>())
                        if (!Sensitive(item) && owner.Length > 0 && Identifiable(entry.Body))
                            taskGrants.Add(new Grant(Key(entry.Body, item), owner, clock.GetUtcNow() + TaskLifetime));
                    break;
                case ApprovalChoice.Always:
                    entry.Status = "allowed"; entry.Scope = "always"; always = true; break;
            }
        }
        if (always)
        {
            var keys = LoadAlways();
            foreach (var item in entry.Items.OfType<JsonObject>())
                if (!Sensitive(item) && !IrreversibleDelete(item) && Identifiable(entry.Body)) keys.Add(Key(entry.Body, item));
            SaveAlways(keys);
        }
        entry.Decided.Set();
    }

    /// <summary>A card that closed unanswered (its time ran out or it was dismissed).</summary>
    public void Abandon(Request entry)
    {
        lock (state) if (entry.Status == "pending") entry.Status = entry.IsRuntime ? "timeout" : "expired";
        entry.Decided.Set();
    }

    public bool IsPending(Request entry) { lock (state) return entry.Status == "pending"; }

    void Prune()
    {
        var now = clock.GetUtcNow();
        taskGrants.RemoveAll(g => g.Expires <= now);
        foreach (var (id, entry) in requests.ToList())
        {
            if (now - entry.Created <= PendingLifetime) continue;
            if (entry.Status == "pending") { entry.Status = "expired"; entry.Decided.Set(); }
            if (entry.Status != "claimed") requests.Remove(id);
        }
    }

    // ------------------------------------------------------------------ always grants (owned by this app)

    public HashSet<string> LoadAlways()
    {
        try
        {
            var info = new FileInfo(AlwaysPath);
            if (!info.Exists || info.LinkTarget is not null || info.Length > 1 << 20) return [];
            return JsonNode.Parse(File.ReadAllBytes(AlwaysPath)) is JsonArray list
                ? list.Select(Str).OfType<string>().ToHashSet(StringComparer.Ordinal) : [];
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException) { return []; }
    }

    public void SaveAlways(IEnumerable<string> keys)
    {
        var folder = Path.GetDirectoryName(AlwaysPath)!;
        System.IO.Directory.CreateDirectory(folder);
        if (new DirectoryInfo(folder).LinkTarget is not null) throw new IOException("approvals folder is a link");
        var bytes = JsonSerializer.SerializeToUtf8Bytes(keys.Order(StringComparer.Ordinal).ToArray());
        var temporary = Path.Combine(folder, ".always-" + Guid.NewGuid().ToString("N") + ".tmp");
        try
        {
            File.WriteAllBytes(temporary, bytes);
            File.Move(temporary, AlwaysPath, overwrite: true);
        }
        finally { if (File.Exists(temporary)) File.Delete(temporary); }
    }

    public void ClearAlways() => SaveAlways([]);

    // ------------------------------------------------------------------ card text

    public static string Title(Request entry, Func<int, string?>? processName = null) =>
        "Haejo 승인 요청" + (Str(entry.Body["target"]) is { Length: > 0 } target ? " — " + TargetLabel(target, processName) : "");

    /// <summary>A <c>pid:N</c> target names a process the person cannot recognise; show its name too.</summary>
    public static string TargetLabel(string target, Func<int, string?>? processName = null)
    {
        if (!target.StartsWith("pid:", StringComparison.Ordinal) || !int.TryParse(target.AsSpan(4), System.Globalization.NumberStyles.None,
                System.Globalization.CultureInfo.InvariantCulture, out var pid)) return target;
        return processName?.Invoke(pid) is { Length: > 0 } name ? $"{name} (pid {pid})" : target;
    }

    public static string Summary(Request entry)
    {
        var lines = new List<string>();
        foreach (var item in entry.Items.OfType<JsonObject>())
        {
            var line = "• " + (Str(item["describe"]) is { Length: > 0 } d ? d : "확인이 필요한 단계");
            if (Str(item["destination"]) is { Length: > 0 } destination && !line.Contains(destination, StringComparison.Ordinal))
                line += $" (받는 곳: {destination})";
            lines.Add(line);
        }
        if (TaskHint(entry.Body) is { Length: > 0 } task) lines.Add("작업: " + task);
        if (entry.Body["window_id"] is JsonValue w && w.GetValueKind() == JsonValueKind.Number) lines.Add("창: " + w.ToJsonString());
        if (entry.Items.OfType<JsonObject>().Any(Sensitive)) lines.Add("결제·송금·자격 증명 입력은 매번 확인합니다.");
        if (!Identifiable(entry.Body)) lines.Add("대상 앱의 서명자를 확인할 수 없어 이번 요청만 답할 수 있습니다.");
        return string.Join('\n', lines);
    }

    public static string Label(ApprovalChoice choice) => choice switch
    {
        ApprovalChoice.Once => "이번만 허용",
        ApprovalChoice.Task => "이 작업 동안 허용(1시간)",
        ApprovalChoice.Always => "항상 허용",
        _ => "거절",
    };
}
