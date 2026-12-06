namespace Haejo.Windows.Core;

public enum ActivityFilter { All, Failed, Incomplete }

/// <summary>One row of the history list.</summary>
public sealed record ActivityRow(string Key, string Title, string StatusText, string StatusCode, string Apps, string Time, ActivityGroup Group)
{
    /// <summary>What a screen reader announces for the row.</summary>
    public string AccessibleName => $"{Title}, {StatusText}, {Apps}, {Time}";
    public override string ToString() => AccessibleName;
}

public enum DetailKind { Heading, Field, Run, Reason, Step, Note, Warning }

/// <summary>One line of the detail pane; the window styles it by kind.</summary>
public sealed record DetailLine(DetailKind Kind, string Text, string? StatusCode = null)
{
    /// <summary>What item containers and screen readers show for the line.</summary>
    public override string ToString() => Text;
}

/// <summary>Filtering, searching and describing groups, as setup/ActivityCenter.swift does.</summary>
public static class ActivityView
{
    public const int MaxRunsShown = 30;
    public const int MaxStepsShown = 6;

    public static string Title(ActivityGroup group)
    {
        if (group.TaskId is null) return group.Runs.Count > 0 ? ActivityLabels.Command(group.Runs[0].Command) : "Haejo 실행";
        if (!string.IsNullOrEmpty(group.Task?.Goal)) return group.Task.Goal;
        return "작업 " + group.TaskId[..Math.Min(10, group.TaskId.Length)];
    }

    /// <summary>Up to three app names, oldest call first, then "외 N".</summary>
    public static string Apps(ActivityGroup group)
    {
        var seen = new List<string>();
        foreach (var run in group.Runs.Reverse())
        {
            var name = ActivityLabels.App(run.Target);
            if (!seen.Contains(name)) seen.Add(name);
        }
        return string.Join(", ", seen.Take(3)) + (seen.Count > 3 ? $" 외 {seen.Count - 3}" : "");
    }

    public static ActivityRow Row(ActivityGroup group, DateTimeOffset now, TimeZoneInfo zone) =>
        new(group.Key, Title(group), ActivityLabels.Status(group.Status), group.Status, Apps(group),
            ActivityLabels.Time(group.LatestAt, now, zone), group);

    public static bool Matches(ActivityGroup group, ActivityFilter filter, string query)
    {
        if (filter == ActivityFilter.Failed && !group.Failed) return false;
        if (filter == ActivityFilter.Incomplete && group.Complete) return false;
        query = query.Trim();
        if (query.Length == 0) return true;
        var words = new List<string> { Title(group), ActivityLabels.Status(group.Status), group.Task?.Detail ?? "" };
        foreach (var run in group.Runs)
        {
            words.Add(ActivityLabels.Command(run.Command));
            words.Add(ActivityLabels.App(run.Target));
            words.Add(run.Target);
        }
        return string.Join(' ', words).Contains(query, StringComparison.CurrentCultureIgnoreCase);
    }

    public static IReadOnlyList<ActivityRow> Rows(ActivityReport report, ActivityFilter filter, string query, DateTimeOffset now, TimeZoneInfo zone) =>
        report.Groups.Where(g => Matches(g, filter, query)).Select(g => Row(g, now, zone)).ToList();

    /// <summary>"최근 12개 실행 · 작업 3개 · 실패 1개 · 5개 표시 · 새 기록 저장 꺼짐".</summary>
    public static string Summary(ActivityReport report, int shown)
    {
        var off = report.LoggingEnabled ? "" : " · 새 기록 저장 꺼짐";
        if (report.Groups.Count == 0) return report.LoggingEnabled ? "아직 실행 기록이 없어요." : "새 기록 저장 꺼짐";
        var calls = report.Groups.Sum(g => g.Runs.Count);
        var tasks = report.Groups.Count(g => g.IsTask);
        var failed = report.Groups.Count(g => g.Failed);
        return $"최근 {calls}개 실행" + (tasks > 0 ? $" · 작업 {tasks}개" : "") + $" · 실패 {failed}개 · {shown}개 표시"
               + (report.More ? " · 이전 기록 생략" : "") + off;
    }

    /// <summary>The detail pane: the group, then each call (newest first) with its reason and steps, and decision notes in time order.</summary>
    public static IReadOnlyList<DetailLine> Detail(ActivityGroup group, DateTimeOffset now, TimeZoneInfo zone)
    {
        var lines = new List<DetailLine>
        {
            new(DetailKind.Heading, Title(group)),
            new(DetailKind.Field, "상태: " + ActivityLabels.Status(group.Status), group.Status),
            new(DetailKind.Field, "앱: " + Apps(group)),
            new(DetailKind.Field, "최근 실행: " + ActivityLabels.Time(group.LatestAt, now, zone)),
        };
        if (!string.IsNullOrWhiteSpace(group.Task?.Detail)) lines.Add(new(DetailKind.Field, "요청: " + group.Task.Detail));
        if (group.IsTask) lines.Add(new(DetailKind.Field, $"호출 {group.Runs.Count}개"));

        var notes = (group.Task?.Notes ?? []).OrderByDescending(n => n.At).ToList();
        var noteIndex = 0;
        foreach (var run in group.Runs.Take(MaxRunsShown))
        {
            // Notes written after this call started come before it (newest first).
            for (; noteIndex < notes.Count && notes[noteIndex].At >= run.StartedAt; noteIndex++)
                lines.Add(NoteLine(notes[noteIndex], now, zone));
            lines.AddRange(RunLines(run, group.Task, now, zone));
        }
        if (group.Runs.Count > MaxRunsShown) lines.Add(new(DetailKind.Field, $"이전 호출 {group.Runs.Count - MaxRunsShown}개 생략"));
        for (; noteIndex < notes.Count; noteIndex++) lines.Add(NoteLine(notes[noteIndex], now, zone));
        return lines;
    }

    static DetailLine NoteLine(ActivityNote note, DateTimeOffset now, TimeZoneInfo zone) =>
        new(DetailKind.Note, $"판단 · {ActivityLabels.Time(note.At, now, zone)} · {note.Text}");

    static IEnumerable<DetailLine> RunLines(ActivityRun run, ActivityTask? task, DateTimeOffset now, TimeZoneInfo zone)
    {
        yield return new(DetailKind.Run,
            $"{ActivityLabels.Command(run.Command)} · {ActivityLabels.App(run.Target)} · {ActivityLabels.Time(run.StartedAt, now, zone)}"
            + $" · {ActivityLabels.Duration(run.ElapsedMs)} · {ActivityLabels.Status(run.Status)}", run.Status);
        if (run.InvocationId is not null && task?.Reasons.TryGetValue(run.InvocationId, out var why) == true)
            yield return new(DetailKind.Reason, "이유: " + why);
        if (run.Error.Length > 0) yield return new(DetailKind.Field, "오류 코드: " + run.Error);
        foreach (var step in run.Steps.Take(MaxStepsShown))
            yield return new(DetailKind.Step,
                $"{ActivityLabels.Step(step)} · {ActivityLabels.Outcome(step.Outcome)}" + (step.Error.Length > 0 ? $" ({step.Error})" : ""),
                step.Outcome);
        if (run.Steps.Count > MaxStepsShown) yield return new(DetailKind.Step, $"단계 {run.Steps.Count - MaxStepsShown}개 더 있음");
        if (run.Damaged) yield return new(DetailKind.Warning, "기록 일부가 손상되어 읽지 못했어요.");
        if (run.Truncated) yield return new(DetailKind.Warning, "기록이 너무 길어 뒷부분은 저장되지 않았어요.");
    }
}
