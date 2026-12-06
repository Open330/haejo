using Haejo.Windows.Core;

namespace Haejo.Windows.Core.Tests;

public class ActivityReportTests
{
    internal static string FixturePath([System.Runtime.CompilerServices.CallerFilePath] string here = "") =>
        Path.Combine(Path.GetDirectoryName(here)!, "..", "fixtures", "activity-report.json");

    internal static ActivityReport Fixture() => ActivityReport.Parse(File.ReadAllText(FixturePath()));

    [Fact]
    public void ParsesThePythonReport()
    {
        var report = Fixture();
        Assert.Equal(90, report.RetentionDays);
        Assert.True(report.LoggingEnabled);
        Assert.False(report.More);
        Assert.Equal(["completed", "failed", "incomplete"], report.Groups.Select(g => g.Status));

        var task = report.Groups[0];
        Assert.True(task.IsTask);
        Assert.Equal("메모장에 회의 메모 저장", task.Task!.Goal);
        Assert.Equal("저장된 Flow로 입력", task.Task.Reasons["bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"]);
        Assert.Equal(["replay", "observe"], task.Runs.Select(r => r.Command));
        Assert.Equal(new DateTimeOffset(2026, 12, 6, 1, 2, 0, TimeSpan.Zero), task.LatestAt);
        Assert.Equal(["rechecked", "responded"], task.Runs[0].Steps.Select(s => s.Outcome));
        Assert.Equal(1250, task.Runs[0].ElapsedMs);

        Assert.True(report.Groups[1].Failed);
        Assert.Equal("target_changed", report.Groups[1].Runs[0].Error);
        Assert.False(report.Groups[2].Complete);
        Assert.False(report.Groups[2].Runs[0].Damaged);   // only a cut last line
    }

    [Theory]
    [InlineData("""{"type":"task_list","schema":1}""")]
    [InlineData("""{"type":"activity","schema":2}""")]
    [InlineData("""{"type":"activity","schema":"1"}""")]
    [InlineData("null")]
    public void RefusesAnotherReport(string json) =>
        Assert.ThrowsAny<Exception>(() => ActivityReport.Parse(json));
}

public class ActivityViewTests
{
    static readonly TimeZoneInfo Seoul = TimeZoneInfo.CreateCustomTimeZone("KST", TimeSpan.FromHours(9), "KST", "KST");
    static readonly DateTimeOffset Now = new(2026, 12, 6, 12, 0, 0, TimeSpan.Zero);

    static ActivityRun Run(string command, string target = "notepad.exe", string status = "completed", int minute = 0) => new()
    {
        Command = command, Target = target, Status = status,
        StartedAt = new DateTimeOffset(2026, 12, 6, 1, minute, 0, TimeSpan.Zero),
    };

    [Fact]
    public void TitlesFallBackFromGoalToTaskIdToCommand()
    {
        Assert.Equal("메모장에 회의 메모 저장", ActivityView.Title(ActivityReportTests.Fixture().Groups[0]));
        Assert.Equal("작업 t-01234567", ActivityView.Title(new ActivityGroup { TaskId = "t-0123456789abcdef01234567", Runs = [Run("run")] }));
        Assert.Equal("워크플로 실행", ActivityView.Title(new ActivityGroup { Runs = [Run("run")] }));
        Assert.Equal("Haejo 실행", ActivityView.Title(new ActivityGroup { Runs = [Run("future-command")] }));
    }

    [Fact]
    public void AppsListsThreeOldestFirstThenCount()
    {
        var group = new ActivityGroup { Runs = [Run("a", "e.exe"), Run("a", "d.exe"), Run("a", "c.exe"), Run("a", "notepad.exe"), Run("a", "notepad.exe"), Run("a", "")] };
        Assert.Equal("이 PC, 메모장, c.exe 외 2", ActivityView.Apps(group));
    }

    [Fact]
    public void FilterAndSearchMatchTheMacWindow()
    {
        var report = ActivityReportTests.Fixture();
        Assert.Equal(3, ActivityView.Rows(report, ActivityFilter.All, "", Now, Seoul).Count);
        Assert.Equal(["워크플로 실행"], ActivityView.Rows(report, ActivityFilter.Failed, "", Now, Seoul).Select(r => r.Title));
        Assert.Equal(["앱 목록 확인"], ActivityView.Rows(report, ActivityFilter.Incomplete, "", Now, Seoul).Select(r => r.Title));
        Assert.Equal(2, ActivityView.Rows(report, ActivityFilter.All, " 메모장 ", Now, Seoul).Count);   // app name
        Assert.Single(ActivityView.Rows(report, ActivityFilter.All, "오늘 회의", Now, Seoul));        // task detail
        Assert.Single(ActivityView.Rows(report, ActivityFilter.All, "실패", Now, Seoul));             // status
        Assert.Equal(2, ActivityView.Rows(report, ActivityFilter.All, "NOTEPAD.EXE", Now, Seoul).Count);
        Assert.Empty(ActivityView.Rows(report, ActivityFilter.All, "계산기", Now, Seoul));
    }

    [Fact]
    public void RowCarriesAnAccessibleName()
    {
        var row = ActivityView.Rows(ActivityReportTests.Fixture(), ActivityFilter.All, "", Now, Seoul)[0];
        Assert.Equal("메모장에 회의 메모 저장, 완료, 메모장, 오늘 10:02", row.AccessibleName);
    }

    [Fact]
    public void SummaryCountsCallsTasksAndFailures()
    {
        var report = ActivityReportTests.Fixture();
        Assert.Equal("최근 4개 실행 · 작업 1개 · 실패 1개 · 2개 표시", ActivityView.Summary(report, 2));
        Assert.Equal("최근 4개 실행 · 작업 1개 · 실패 1개 · 3개 표시 · 이전 기록 생략 · 새 기록 저장 꺼짐",
            ActivityView.Summary(report with { More = true, LoggingEnabled = false }, 3));
        Assert.Equal("아직 실행 기록이 없어요.", ActivityView.Summary(report with { Groups = [] }, 0));
        Assert.Equal("새 기록 저장 꺼짐", ActivityView.Summary(report with { Groups = [], LoggingEnabled = false }, 0));
    }

    [Fact]
    public void DetailInterleavesNotesAndShowsReasonsStepsAndWarnings()
    {
        var lines = ActivityView.Detail(ActivityReportTests.Fixture().Groups[0], Now, Seoul).Select(l => l.Text).ToList();
        Assert.Equal([
            "메모장에 회의 메모 저장",
            "상태: 완료",
            "앱: 메모장",
            "최근 실행: 오늘 10:02",
            "요청: 오늘 회의 내용을 메모장에 적고 저장",
            "호출 2개",
            "워크플로 재사용 · 메모장 · 오늘 10:02 · 1.3초 · 완료",
            "이유: 저장된 Flow로 입력",
            "앱 상태 확인 · 다시 확인 (observation_unavailable)",
            "텍스트 입력 · 응답 확인",
            "판단 · 오늘 10:01 · 창이 하나뿐이라 그대로 진행",
            "앱 관찰 · 메모장 · 오늘 10:01 · 0.06초 · 완료",
            "앱 상태 확인 · 응답 확인",
        ], lines);

        var cut = ActivityView.Detail(ActivityReportTests.Fixture().Groups[2], Now, Seoul).Select(l => l.Text).ToList();
        Assert.Contains("실행 중인 앱 확인 · 완료 확인 없음", cut);
        Assert.DoesNotContain(cut, l => l.StartsWith("호출"));
    }

    [Fact]
    public void DetailCapsStepsAndCalls()
    {
        var steps = Enumerable.Range(0, 9).Select(_ => new ActivityStep { Operation = "act", Action = "click", Outcome = "responded" }).ToList();
        var runs = Enumerable.Range(0, 32).Select(i => Run("run") with { Steps = steps, Damaged = i == 0, Truncated = i == 0 }).ToList();
        var lines = ActivityView.Detail(new ActivityGroup { TaskId = "t-0123456789abcdef01234567", Runs = runs, Status = "in_progress" }, Now, Seoul);
        Assert.Equal(30, lines.Count(l => l.Kind == DetailKind.Run));
        Assert.Equal(30, lines.Count(l => l.Text == "단계 3개 더 있음"));
        Assert.Contains(lines, l => l.Text == "이전 호출 2개 생략");
        Assert.Contains(lines, l => l.Kind == DetailKind.Warning && l.Text.Contains("손상"));
        Assert.Contains(lines, l => l.Kind == DetailKind.Warning && l.Text.Contains("너무 길어"));
    }
}

public class ActivityLabelsTests
{
    [Theory]
    [InlineData("completed", "완료")]
    [InlineData("unverified", "실행함 · 결과 미확인")]
    [InlineData("records_only", "기록만 있음")]
    [InlineData("something_new", "알 수 없음")]
    public void Statuses(string code, string text) => Assert.Equal(text, ActivityLabels.Status(code));

    [Fact]
    public void StepNamesFollowOperationThenAction()
    {
        Assert.Equal("앱 상태 확인", ActivityLabels.Step(new ActivityStep { Operation = "observe" }));
        Assert.Equal("앱 정보 확인", ActivityLabels.Step(new ActivityStep { Operation = "probe" }));
        Assert.Equal("항목 선택", ActivityLabels.Step(new ActivityStep { Operation = "act", Action = "select_option" }));
        Assert.Equal("앱 동작 실행", ActivityLabels.Step(new ActivityStep { Operation = "act", Action = "vroid_drag" }));
    }

    [Theory]
    [InlineData(0, "0.00초")]
    [InlineData(61, "0.06초")]
    [InlineData(1250, "1.3초")]
    [InlineData(59_000, "59초")]
    [InlineData(125_400, "2분 5초")]
    [InlineData(-5, "0.00초")]
    public void Durations(double ms, string text) => Assert.Equal(text, ActivityLabels.Duration(ms));

    [Fact]
    public void TimesAreRelativeToTheViewersDay()
    {
        var zone = TimeZoneInfo.CreateCustomTimeZone("KST", TimeSpan.FromHours(9), "KST", "KST");
        var now = new DateTimeOffset(2026, 12, 6, 12, 0, 0, TimeSpan.Zero);   // 21:00 in Seoul
        Assert.Equal("오늘 00:30", ActivityLabels.Time(new DateTimeOffset(2026, 12, 5, 15, 30, 0, TimeSpan.Zero), now, zone));
        Assert.Equal("어제 23:59", ActivityLabels.Time(new DateTimeOffset(2026, 12, 5, 14, 59, 0, TimeSpan.Zero), now, zone));
        Assert.Equal("12월 1일 09:00", ActivityLabels.Time(new DateTimeOffset(2026, 12, 1, 0, 0, 0, TimeSpan.Zero), now, zone));
        Assert.Equal("2025년 3월 2일 09:00", ActivityLabels.Time(new DateTimeOffset(2025, 3, 2, 0, 0, 0, TimeSpan.Zero), now, zone));
    }

    [Fact]
    public void AppNames()
    {
        Assert.Equal("메모장", ActivityLabels.App("Notepad.exe"));
        Assert.Equal("이 PC", ActivityLabels.App(""));
        Assert.Equal("someapp.exe", ActivityLabels.App("someapp.exe"));
    }
}
