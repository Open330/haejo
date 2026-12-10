using System.Text.Json;
using System.Text.Json.Serialization;

namespace Haejo.Windows.Core;

/// <summary>The JSON `haejo activity --json` prints (haejo/activity.py, schema 1).</summary>
public sealed record ActivityReport
{
    public string Type { get; init; } = "";
    public int Schema { get; init; }
    public string Directory { get; init; } = "";
    public bool LoggingEnabled { get; init; } = true;
    public int RetentionDays { get; init; } = 30;
    public bool More { get; init; }
    public IReadOnlyList<ActivityGroup> Groups { get; init; } = [];

    static readonly JsonSerializerOptions Options = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        NumberHandling = JsonNumberHandling.Strict,
    };

    /// <summary>Parses the command's output; a different type or schema is refused.</summary>
    public static ActivityReport Parse(string json)
    {
        var report = JsonSerializer.Deserialize<ActivityReport>(json, Options)
                     ?? throw new FormatException("empty activity report");
        if (report.Type != "activity" || report.Schema != 1)
            throw new FormatException($"unsupported activity report: {report.Type} schema {report.Schema}");
        return report;
    }
}

/// <summary>Every call made for one task, or one call made outside any task.</summary>
public sealed record ActivityGroup
{
    public string Key { get; init; } = "";
    public string? TaskId { get; init; }
    public ActivityTask? Task { get; init; }
    public IReadOnlyList<ActivityRun> Runs { get; init; } = [];
    public DateTimeOffset LatestAt { get; init; }
    /// <summary>completed, unverified, failed, incomplete, in_progress, abandoned, closed, records_only.</summary>
    public string Status { get; init; } = "";
    public bool Failed { get; init; }
    public bool Complete { get; init; }
    public bool IsTask => TaskId is not null;
}

public sealed record ActivityTask
{
    public string Id { get; init; } = "";
    public string Goal { get; init; } = "";
    public string Detail { get; init; } = "";
    public string State { get; init; } = "";
    public string? Result { get; init; }
    public IReadOnlyList<ActivityNote> Notes { get; init; } = [];
    /// <summary>Invocation id → the agent's `--why` for that call.</summary>
    public IReadOnlyDictionary<string, string> Reasons { get; init; } = new Dictionary<string, string>();
}

public sealed record ActivityNote
{
    public DateTimeOffset At { get; init; }
    public string Text { get; init; } = "";
}

public sealed record ActivityRun
{
    public string Name { get; init; } = "";
    public string Command { get; init; } = "";
    public string Target { get; init; } = "";
    public DateTimeOffset StartedAt { get; init; }
    public double ElapsedMs { get; init; }
    public int? ExitCode { get; init; }
    public string Error { get; init; } = "";
    public bool Truncated { get; init; }
    public bool Damaged { get; init; }
    public int? ModelCalls { get; init; }
    public string? TaskId { get; init; }
    public string? InvocationId { get; init; }
    /// <summary>completed, unverified, failed or incomplete.</summary>
    public string Status { get; init; } = "";
    public IReadOnlyList<ActivityStep> Steps { get; init; } = [];
}

public sealed record ActivityStep
{
    public string Operation { get; init; } = "";
    public string Action { get; init; } = "";
    public string Target { get; init; } = "";
    public double ElapsedMs { get; init; }
    /// <summary>unconfirmed, responded, failed or rechecked.</summary>
    public string Outcome { get; init; } = "";
    public string Error { get; init; } = "";
}
