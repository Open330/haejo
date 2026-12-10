using System.IO.Pipes;
using System.Text;
using System.Text.Json.Nodes;
using Haejo.Windows.Core;

namespace Haejo.Windows.Core.Tests;

sealed class ManualClock : TimeProvider
{
    public DateTimeOffset Now = new(2026, 12, 9, 12, 0, 0, TimeSpan.Zero);
    public override DateTimeOffset GetUtcNow() => Now;
}

public sealed class ApprovalTests : IDisposable
{
    readonly string folder = Path.Combine(Path.GetTempPath(), "haejo-approval-" + Guid.NewGuid().ToString("N"));
    readonly ManualClock clock = new();
    readonly ApprovalCenter center;
    readonly List<(ApprovalCenter.Request Entry, IReadOnlyList<ApprovalChoice> Choices)> shown = [];
    ApprovalChoice? answer = ApprovalChoice.Once;

    public ApprovalTests()
    {
        center = new ApprovalCenter(folder, clock);
        center.Present = (entry, _, broader) =>
        {
            lock (shown) shown.Add((entry, center.ChoicesFor(entry, broader)));
            if (answer is ApprovalChoice choice) center.Decide(entry, choice);
        };
    }

    public void Dispose() { if (Directory.Exists(folder)) Directory.Delete(folder, recursive: true); }

    static JsonObject Item(int step, string digest = "d1", string[]? effects = null, string reversibility = "irreversible") => new()
    {
        ["step"] = step, ["effects"] = new JsonArray((effects ?? ["transmit"]).Select(e => (JsonNode?)e).ToArray()),
        ["destination"] = "slack:#team", ["object_type"] = "message", ["selection_count"] = null,
        ["reversibility"] = reversibility, ["describe"] = "메시지 보내기", ["payload_digest"] = digest,
    };

    static JsonObject Request(string task = "", params JsonObject[] items) => new()
    {
        ["flow_name"] = "send-msg", ["flow_digest"] = "f", ["params_digest"] = "p", ["target"] = "slack.exe",
        ["window_id"] = null, ["task_hint"] = task.Length > 0 ? task : null,
        ["items"] = new JsonArray(items.Length > 0 ? items.Select(i => (JsonNode)i).ToArray() : [Item(1)]),
    };

    JsonObject Plan(JsonObject request, double wait = 1) =>
        center.Handle(new JsonObject { ["op"] = "plan", ["request"] = request, ["wait"] = wait });

    JsonObject Op(string op, string id, string run = "r1", int step = 1, string digest = "d1") => center.Handle(new JsonObject
    {
        ["op"] = op, ["approval_id"] = id, ["run_id"] = run, ["step"] = step, ["payload_digest"] = digest, ["outcome"] = "completed",
    });

    static string S(JsonNode? n) => n!.GetValue<string>();
    static bool B(JsonNode? n) => n!.GetValue<bool>();

    [Fact]
    public void UnidentifiedAppGetsOnlyOnceOrDeny()
    {
        var reply = Plan(Request("t1"));
        Assert.Equal("allowed", S(reply["status"]));
        Assert.Equal("once", S(reply["scope"]));
        Assert.Equal([ApprovalChoice.Once, ApprovalChoice.Deny], shown.Single().Choices);
        Assert.Contains("서명자를 확인할 수 없어", ApprovalCenter.Summary(shown.Single().Entry));
    }

    [Fact]
    public void OneApprovalRunsOneCommandAndEachStepOnce()
    {
        var id = S(Plan(Request())["approval_id"]);
        Assert.True(B(Op("claim", id)["ok"]));
        Assert.Equal("claimed", S(Op("claim", id, run: "r2")["reason"]));
        Assert.Equal("mismatch", S(Op("consume", id, run: "r2")["reason"]));
        Assert.Equal("mismatch", S(Op("consume", id, digest: "changed")["reason"]));
        Assert.True(B(Op("consume", id)["ok"]));
        Assert.Equal("consumed", S(Op("consume", id)["reason"]));
        Assert.True(B(Op("finish", id)["ok"]));
        Assert.Equal("claimed", S(Op("claim", id, run: "r3")["reason"]));
    }

    [Fact]
    public void DenyAndUnclaimedRequestsDoNotRun()
    {
        answer = ApprovalChoice.Deny;
        var reply = Plan(Request());
        Assert.Equal("denied", S(reply["status"]));
        Assert.Equal("denied", S(Op("claim", S(reply["approval_id"]))["reason"]));
        Assert.Equal("expired", S(Op("claim", "ap_unknown")["reason"]));
        Assert.Equal("invalid", S(center.Handle(new JsonObject { ["op"] = "claim", ["approval_id"] = "x" })["reason"]));
    }

    [Fact]
    public void PendingCardCanBeResumedOnlyForTheSameRequest()
    {
        answer = null;
        var pending = Plan(Request("t1"));
        Assert.Equal("pending", S(pending["status"]));
        var id = S(pending["approval_id"]);
        JsonObject Resume(JsonObject request) => center.Handle(new JsonObject { ["op"] = "resume", ["approval_id"] = id, ["request"] = request });
        Assert.Equal("pending", S(Resume(Request("t1"))["status"]));
        center.Decide(shown.Single().Entry, ApprovalChoice.Once);
        Assert.Equal("allowed", S(Resume(Request("t1"))["status"]));
        Assert.Equal("mismatch", S(Resume(Request("t2"))["status"]));
        Assert.Equal("mismatch", S(Resume(Request("t1", Item(1, digest: "other")))["status"]));
        var reordered = Request("t1"); var target = reordered["target"]; reordered.Remove("target"); reordered["target"] = target?.DeepClone();
        Assert.Equal("allowed", S(Resume(reordered)["status"]));
        clock.Now += ApprovalCenter.PendingLifetime + TimeSpan.FromSeconds(1);
        // An allowed, unclaimed request also ends with its lifetime.
        Assert.Equal("expired", S(Resume(Request("t1"))["status"]));
    }

    [Fact]
    public void DecisionsOnlyComeFromTheCardNeverTheCaller()
    {
        answer = null;
        var reply = center.Handle(new JsonObject { ["op"] = "plan", ["request"] = Request(), ["wait"] = 1, ["decision"] = "once", ["status"] = "allowed" });
        Assert.Equal("pending", S(reply["status"]));
        foreach (var op in new[] { "decide", "allow", "grant", "native_decide" })
            Assert.Equal("invalid", S(center.Handle(new JsonObject { ["op"] = op, ["approval_id"] = reply["approval_id"]!.DeepClone() })["status"]));
        Assert.Equal("refused", S(center.Handle(new JsonObject { ["op"] = "native_check", ["item"] = new JsonObject { ["class"] = "transmit" } })["status"]));
        Assert.Equal("invalid", S(center.Handle(new JsonObject { ["op"] = 3 })["status"]));
        Assert.Equal("invalid", S(center.Handle(new JsonObject { ["op"] = "plan", ["request"] = new JsonObject { ["items"] = new JsonArray() } })["status"]));
        Assert.Equal("invalid", S(center.Handle(new JsonObject { ["op"] = "plan", ["request"] = new JsonObject { ["items"] = new JsonArray(1) } })["status"]));
    }

    [Fact]
    public void TaskGrantCoversOnlyTheSameTaskForAnHour()
    {
        center.TeamResolver = _ => "SIGNER";
        answer = ApprovalChoice.Task;
        Assert.Equal("task", S(Plan(Request("t1"))["scope"]));
        answer = null;
        Assert.Equal("grant", S(Plan(Request("t1"))["scope"]));
        Assert.Equal("pending", S(Plan(Request("t2"))["status"]));
        clock.Now += ApprovalCenter.TaskLifetime;
        Assert.Equal("pending", S(Plan(Request("t1"))["status"]));
    }

    [Fact]
    public void AlwaysGrantIsSavedAndClearingItRevokesTheNextStep()
    {
        center.TeamResolver = _ => "SIGNER";
        answer = ApprovalChoice.Always;
        Plan(Request());
        Assert.Single(center.LoadAlways());
        answer = null;
        var id = S(Plan(Request())["approval_id"]);
        Assert.True(B(Op("claim", id)["ok"]));
        center.ClearAlways();
        Assert.Equal("revoked", S(Op("consume", id)["reason"]));
        // Another signer is another app.
        center.TeamResolver = _ => "OTHER";
        answer = ApprovalChoice.Always; Plan(Request()); answer = null;
        center.TeamResolver = _ => "SIGNER";
        Assert.Equal("pending", S(Plan(Request())["status"]));
    }

    [Fact]
    public void SensitiveAndIrreversibleDeletesAreNeverBroadlyGranted()
    {
        center.TeamResolver = _ => "SIGNER";
        var pay = Item(1, effects: ["financial"]);
        var credential = new JsonObject { ["step"] = 2, ["class"] = "credential", ["payload_digest"] = "d2" };
        var delete = Item(3, effects: ["delete"]);
        Assert.Equal([ApprovalChoice.Once, ApprovalChoice.Deny], ApprovalCenter.Choices([pay]));
        Assert.Equal([ApprovalChoice.Once, ApprovalChoice.Deny], ApprovalCenter.Choices([credential]));
        Assert.Equal([ApprovalChoice.Once, ApprovalChoice.Task, ApprovalChoice.Deny], ApprovalCenter.Choices([delete]));
        Assert.Equal([ApprovalChoice.Once, ApprovalChoice.Deny], ApprovalCenter.Choices([Item(1)], task: false, identified: false));
        // Even a forged always file does not cover them.
        center.SaveAlways([ApprovalCenter.Key(new JsonObject { ["target"] = "slack.exe", ["team"] = "SIGNER" }, pay),
                           ApprovalCenter.Key(new JsonObject { ["target"] = "slack.exe", ["team"] = "SIGNER" }, delete)]);
        answer = null;
        Assert.Equal("pending", S(Plan(Request("", pay))["status"]));
        Assert.Equal("pending", S(Plan(Request("", delete))["status"]));
    }

    [Fact]
    public void RuntimeQuestionTimesOutOrEndsWhenTheCallerLeaves()
    {
        answer = null;
        var reply = center.Handle(new JsonObject { ["op"] = "runtime", ["target"] = "notepad.exe", ["question"] = "저장할까요?", ["wait"] = 1 });
        Assert.Equal("timeout", S(reply["status"]));
        Assert.Equal("저장할까요?", S(shown.Single().Entry.Items[0]!["describe"]));
        Assert.Equal([ApprovalChoice.Once, ApprovalChoice.Deny], shown.Single().Choices);
        var gone = center.Handle(new JsonObject { ["op"] = "runtime", ["question"] = "q", ["wait"] = 30 }, callerGone: () => true);
        Assert.Equal("cancelled", S(gone["status"]));
        Assert.False(center.IsPending(shown[1].Entry));
        answer = ApprovalChoice.Deny;
        Assert.Equal("denied", S(center.Handle(new JsonObject { ["op"] = "runtime", ["question"] = "q", ["item"] = Item(1) })["status"]));
    }

    [Fact]
    public void AbandonedCardsEndAsExpiredOrTimeout()
    {
        answer = null;
        var plan = Plan(Request());
        var entry = shown.Single().Entry;
        center.Abandon(entry);
        Assert.Equal("expired", entry.Status);
        center.Decide(entry, ApprovalChoice.Once);   // a late click changes nothing
        Assert.Equal("expired", S(Op("claim", S(plan["approval_id"]))["reason"]));
    }

    [Fact]
    public void AlwaysFileThatIsMalformedOrALinkGrantsNothing()
    {
        Directory.CreateDirectory(Path.GetDirectoryName(center.AlwaysPath)!);
        File.WriteAllText(center.AlwaysPath, "{\"not\":\"a list\"}");
        Assert.Empty(center.LoadAlways());
        File.WriteAllText(center.AlwaysPath, "[1, null, \"k\"]");
        Assert.Equal(["k"], center.LoadAlways());
    }

    [Fact]
    public void SummaryNamesDestinationTaskAndSensitiveRule()
    {
        answer = null;
        Plan(Request("보고서 보내기", Item(1, effects: ["financial"])));
        var text = ApprovalCenter.Summary(shown.Single().Entry);
        Assert.Contains("• 메시지 보내기 (받는 곳: slack:#team)", text);
        Assert.Contains("작업: 보고서 보내기", text);
        Assert.Contains("결제·송금·자격 증명 입력은 매번 확인합니다.", text);
        Assert.Equal("Haejo 승인 요청 — slack.exe", ApprovalCenter.Title(shown.Single().Entry));
    }

    [Fact]
    public void PidTargetsShowTheProcessName()
    {
        Assert.Equal("notepad (pid 7456)", ApprovalCenter.TargetLabel("pid:7456", pid => pid == 7456 ? "notepad" : null));
        Assert.Equal("pid:9", ApprovalCenter.TargetLabel("pid:9", _ => null));
        Assert.Equal("pid:-1", ApprovalCenter.TargetLabel("pid:-1", _ => "x"));
        Assert.Equal("notepad.exe", ApprovalCenter.TargetLabel("notepad.exe", _ => "x"));
    }

    [Fact]
    public async Task PipeAnswersOneLinePerConnection()
    {
        if (!OperatingSystem.IsWindows()) return;
        var name = "haejo-approval-test-" + Guid.NewGuid().ToString("N");
        using var server = new ApprovalPipeServer(center, name);
        server.Start();
        // Someone else cannot take the name while we hold it.
        Assert.ThrowsAny<Exception>(() => { if (OperatingSystem.IsWindows()) new ApprovalPipeServer(center, name).Start(); });
        async Task<JsonObject> Ask(string line)
        {
            using var client = new NamedPipeClientStream(".", name, PipeDirection.InOut);
            await client.ConnectAsync(5000);
            var bytes = Encoding.UTF8.GetBytes(line + "\n");
            await client.WriteAsync(bytes);
            using var reader = new StreamReader(client, Encoding.UTF8);
            return (JsonObject)JsonNode.Parse((await reader.ReadLineAsync())!)!;
        }
        Assert.Equal("invalid", S((await Ask("{\"op\":\"nope\"}"))["status"]));
        Assert.Equal("invalid", S((await Ask("not json"))["status"]));
        var plan = await Ask(new JsonObject { ["op"] = "plan", ["request"] = Request(), ["wait"] = 1 }.ToJsonString());
        Assert.Equal("allowed", S(plan["status"]));
        Assert.True(B((await Ask(new JsonObject { ["op"] = "claim", ["approval_id"] = S(plan["approval_id"]), ["run_id"] = "r" }.ToJsonString()))["ok"]));
    }

    static async Task<NamedPipeClientStream> SendRuntime(string name)
    {
        var client = new NamedPipeClientStream(".", name, PipeDirection.InOut);
        await client.ConnectAsync(5000);
        var line = new JsonObject { ["op"] = "runtime", ["target"] = "notepad.exe", ["question"] = "q", ["wait"] = 30 }.ToJsonString();
        await client.WriteAsync(Encoding.UTF8.GetBytes(line + "\n"));
        await client.FlushAsync();
        return client;
    }

    async Task<ApprovalCenter.Request> Shown()
    {
        for (var i = 0; i < 100; i++) { lock (shown) if (shown.Count > 0) return shown[0].Entry; await Task.Delay(50); }
        throw new TimeoutException("no card");
    }

    [Fact]
    public async Task CallerThatLeavesEndsItsCard()
    {
        if (!OperatingSystem.IsWindows()) return;
        answer = null;
        var name = "haejo-approval-test-" + Guid.NewGuid().ToString("N");
        using var server = new ApprovalPipeServer(center, name);
        server.Start();
        var client = await SendRuntime(name);
        var entry = await Shown();
        Assert.True(center.IsPending(entry));
        client.Dispose();
        for (var i = 0; i < 40 && center.IsPending(entry); i++) await Task.Delay(100);
        Assert.False(center.IsPending(entry));
    }

    [Fact]
    public async Task ApprovalTurnedOffAndOnTakesThePipeAgain()
    {
        if (!OperatingSystem.IsWindows()) return;
        answer = null;
        var name = "haejo-approval-test-" + Guid.NewGuid().ToString("N");
        var server = new ApprovalPipeServer(center, name);
        server.Start();
        var client = await SendRuntime(name);
        var entry = await Shown();
        // Like approval_pipe.py, the asker reads its answer and then closes its end; the name
        // lasts until it does.
        var reader = new StreamReader(client, Encoding.UTF8);
        var answered = reader.ReadLineAsync();
        await Task.Run(server.Dispose);
        Assert.False(center.IsPending(entry));
        Assert.Equal("cancelled", S(JsonNode.Parse((await answered)!)!["status"]));
        reader.Dispose();
        using var again = new ApprovalPipeServer(center, name);
        again.Start();
    }

    [Fact]
    public async Task StoppingEndsAPlanWaitButKeepsItsCard()
    {
        answer = null;
        var stopping = false;
        var reply = Task.Run(() => center.Handle(new JsonObject { ["op"] = "plan", ["request"] = Request(), ["wait"] = 60 },
            stopping: () => stopping));
        var entry = await Shown();
        stopping = true;
        Assert.Same(reply, await Task.WhenAny(reply, Task.Delay(5000)));
        Assert.Equal("pending", S((await reply)["status"]));
        Assert.True(center.IsPending(entry));
    }

    [Fact]
    public async Task StoppedServerStillSendsAPendingPlanItsId()
    {
        if (!OperatingSystem.IsWindows()) return;
        answer = null;
        var name = "haejo-approval-test-" + Guid.NewGuid().ToString("N");
        var server = new ApprovalPipeServer(center, name);
        server.Start();
        using var client = new NamedPipeClientStream(".", name, PipeDirection.InOut);
        await client.ConnectAsync(5000);
        var line = new JsonObject { ["op"] = "plan", ["request"] = Request(), ["wait"] = 60 }.ToJsonString();
        await client.WriteAsync(Encoding.UTF8.GetBytes(line + "\n"));
        var entry = await Shown();
        var stopped = Task.Run(server.Dispose);
        using var reader = new StreamReader(client, Encoding.UTF8);
        var reply = (JsonObject)JsonNode.Parse((await reader.ReadLineAsync())!)!;
        await stopped;
        Assert.Equal("pending", S(reply["status"]));
        Assert.Equal(entry.Id, S(reply["approval_id"]));
        Assert.True(center.IsPending(entry));
    }
}
