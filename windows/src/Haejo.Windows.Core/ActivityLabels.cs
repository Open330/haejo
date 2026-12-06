namespace Haejo.Windows.Core;

/// <summary>Korean wording for activity codes, matching setup/ActivityCenter.swift.</summary>
public static class ActivityLabels
{
    static readonly Dictionary<string, string> Statuses = new()
    {
        ["completed"] = "완료",
        ["unverified"] = "실행함 · 결과 미확인",
        ["failed"] = "실패",
        ["incomplete"] = "완료 확인 없음",
        ["in_progress"] = "진행 중",
        ["abandoned"] = "중단",
        ["closed"] = "종료",
        ["records_only"] = "기록만 있음",
    };

    static readonly Dictionary<string, string> Commands = new()
    {
        ["first-run"] = "첫 작업", ["observe"] = "앱 관찰", ["run"] = "워크플로 실행", ["replay"] = "워크플로 재사용",
        ["do"] = "에이전트 작업", ["session"] = "연속 작업", ["batch"] = "반복 실행", ["doctor"] = "상태 확인",
        ["apps"] = "앱 목록 확인", ["launch"] = "앱 열기", ["capture"] = "화면 확인", ["drag"] = "드래그",
        ["web-upload"] = "파일 첨부", ["auth"] = "Vault 위임 로그인", ["windows"] = "창 목록 확인",
        ["open-url"] = "웹 페이지 열기", ["activate"] = "앱 앞으로 가져오기", ["type"] = "텍스트 입력", ["click"] = "클릭",
        ["press"] = "키 입력", ["read"] = "내용 읽기", ["flows"] = "워크플로 관리", ["show"] = "워크플로 보기",
        ["parallel"] = "병렬 실행", ["keep-awake"] = "절전 방지",
    };

    static readonly Dictionary<string, string> Operations = new()
    {
        ["observe"] = "앱 상태 확인", ["capture"] = "앱 화면 확인", ["ask"] = "모델에 판단 요청",
        ["credential_input"] = "위임된 로그인 필드 확인·입력", ["credential_submit"] = "위임된 로그인 제출",
        ["list_targets"] = "실행 중인 앱 확인", ["document_text"] = "문서 내용 확인", ["menu_state"] = "메뉴 상태 확인",
    };

    static readonly Dictionary<string, string> Actions = new()
    {
        ["set_value"] = "텍스트 입력", ["type_text"] = "텍스트 입력", ["menu"] = "메뉴 실행", ["click"] = "버튼 클릭",
        ["double_click"] = "두 번 클릭", ["drag"] = "드래그", ["scroll"] = "스크롤", ["press_key"] = "키 입력",
        ["prepare_window"] = "작업 창 선택", ["reopen_window"] = "창 다시 열기", ["upload"] = "파일 첨부",
        ["select_option"] = "항목 선택", ["read"] = "결과 확인",
    };

    static readonly Dictionary<string, string> Outcomes = new()
    {
        ["unconfirmed"] = "완료 확인 없음", ["responded"] = "응답 확인", ["failed"] = "실패", ["rechecked"] = "다시 확인",
    };

    static readonly Dictionary<string, string> Apps = new(StringComparer.OrdinalIgnoreCase)
    {
        ["notepad.exe"] = "메모장", ["calculatorapp.exe"] = "계산기", ["explorer.exe"] = "파일 탐색기",
        ["msedge.exe"] = "Edge", ["chrome.exe"] = "Chrome", ["firefox.exe"] = "Firefox",
        ["com.apple.TextEdit"] = "TextEdit", ["com.apple.finder"] = "Finder", ["com.apple.calculator"] = "계산기",
        ["com.apple.Safari"] = "Safari", ["com.google.Chrome"] = "Chrome",
    };

    public static string Status(string code) => Statuses.GetValueOrDefault(code, "알 수 없음");

    public static string Command(string command) => Commands.GetValueOrDefault(command, "Haejo 실행");

    public static string Step(ActivityStep step) => step.Operation != "act"
        ? Operations.GetValueOrDefault(step.Operation, "앱 정보 확인")
        : Actions.GetValueOrDefault(step.Action, "앱 동작 실행");

    public static string Outcome(string code) => Outcomes.GetValueOrDefault(code, "완료 확인 없음");

    public static string App(string target) =>
        target.Length == 0 ? "이 PC" : Apps.GetValueOrDefault(target, target);

    public static string TaskResult(string? result) => result switch
    {
        "done" => "완료", "failed" => "실패", "abandoned" => "중단", _ => "종료",
    };

    /// <summary>"0.12초", "3.4초", "2분 5초".</summary>
    public static string Duration(double milliseconds)
    {
        var seconds = Math.Max(0, milliseconds) / 1000;
        if (seconds < 1) return $"{seconds:0.00}초";
        if (seconds < 60) return $"{seconds:0.#}초";
        var whole = (long)Math.Round(seconds);
        return $"{whole / 60}분 {whole % 60}초";
    }

    /// <summary>"12월 6일 21:02", or "오늘 21:02" for today, in the viewer's time zone.</summary>
    public static string Time(DateTimeOffset at, DateTimeOffset now, TimeZoneInfo zone)
    {
        var local = TimeZoneInfo.ConvertTime(at, zone);
        var today = TimeZoneInfo.ConvertTime(now, zone).Date;
        var clock = local.ToString("HH:mm", System.Globalization.CultureInfo.InvariantCulture);
        if (local.Date == today) return $"오늘 {clock}";
        if (local.Date == today.AddDays(-1)) return $"어제 {clock}";
        return local.Year == today.Year ? $"{local.Month}월 {local.Day}일 {clock}" : $"{local.Year}년 {local.Month}월 {local.Day}일 {clock}";
    }
}
