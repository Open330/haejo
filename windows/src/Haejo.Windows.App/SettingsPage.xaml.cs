using System.Diagnostics;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using Haejo.Windows.Core;

namespace Haejo.Windows.App;

public partial class SettingsPage : UserControl
{
    HaejoPaths? paths;
    Action? recordsChanged;
    ApprovalHost? approvals;
    bool loading;

    public SettingsPage() => InitializeComponent();

    public void Configure(HaejoPaths haejoPaths, string? executable, Action onRecordsChanged, ApprovalHost? approvals)
    {
        paths = haejoPaths;
        recordsChanged = onRecordsChanged;
        this.approvals = approvals;
        if (approvals is not null) approvals.Changed += () => Dispatcher.BeginInvoke(ShowApprovalState);
        Executable.Text = executable is null ? "haejo.exe를 찾지 못했어요." : "사용 중: " + executable;
        Folder.Text = "데이터 폴더: " + haejoPaths.ProductDirectory;
        Reload();
    }

    /// <summary>Shows the file's current values (another app may have changed them).</summary>
    public void Reload()
    {
        if (paths is null) return;
        loading = true;
        var preferences = PreferencesFile.Load(paths.Preferences);
        Logging.IsChecked = preferences.LoggingEnabled;
        Retention.SelectedItem = Retention.Items.Cast<ComboBoxItem>().First(i => (string)i.Tag == preferences.RetentionDays.ToString());
        MenuApproval.IsChecked = preferences.RequireMenuApproval;
        loading = false;
        ShowApprovalState();
    }

    void OnSettingChanged(object sender, RoutedEventArgs e)
    {
        if (loading || paths is null || Retention.SelectedItem is not ComboBoxItem item) return;
        var preferences = new HaejoPreferences(Logging.IsChecked == true, int.Parse((string)item.Tag), MenuApproval.IsChecked == true);
        try
        {
            PreferencesFile.Save(paths.Preferences, preferences);
            Status.Text = "저장했어요.";
            approvals?.Refresh();
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            Status.Text = "설정을 저장하지 못했어요. 폴더 권한을 확인해 주세요.";
            Reload();
        }
    }

    void ShowApprovalState()
    {
        if (approvals is null) { ApprovalState.Text = ""; return; }
        ApprovalState.Text = approvals.Problem
            ?? (approvals.Listening ? "승인 요청을 받는 중이에요." : MenuApproval.IsChecked == true ? "" : "꺼져 있어요. 확인이 필요한 단계는 명령의 기존 방식(--yes 또는 터미널 확인)을 따릅니다.");
        // Windows cards offer only once/deny until the target's signer is resolved,
        // so the clear button shows only when an always grant actually exists.
        ClearAlways.Visibility = approvals.Center.LoadAlways().Count > 0 ? Visibility.Visible : Visibility.Collapsed;
    }

    void OnClearAlways(object sender, RoutedEventArgs e)
    {
        if (approvals is null) return;
        try
        {
            approvals.Center.ClearAlways();
            Status.Text = "‘항상 허용’을 모두 지웠어요. 다음 요청부터 다시 묻습니다.";
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            Status.Text = "‘항상 허용’을 지우지 못했어요.";
        }
        ShowApprovalState();
    }

    void OnOpenFolder(object sender, RoutedEventArgs e)
    {
        if (paths is null) return;
        if (!Directory.Exists(paths.Logs))
        {
            Status.Text = "아직 기록 폴더가 없어요. Haejo를 한 번 실행하면 만들어집니다.";
            return;
        }
        Process.Start(new ProcessStartInfo("explorer.exe") { ArgumentList = { paths.Logs }, UseShellExecute = false });
    }

    void OnDeleteRecords(object sender, RoutedEventArgs e)
    {
        if (paths is null) return;
        var answer = MessageBox.Show(Window.GetWindow(this)!,
            "이 PC의 실행 기록이 삭제됩니다. 작업과 저장된 워크플로는 유지됩니다.",
            "저장된 실행 기록을 모두 삭제할까요?", MessageBoxButton.OKCancel, MessageBoxImage.Warning, MessageBoxResult.Cancel);
        if (answer != MessageBoxResult.OK) return;
        try
        {
            var (deleted, failed) = RecordCleanup.DeleteAll(paths.Logs);
            Status.Text = failed == 0 ? $"저장된 기록 {deleted}개를 삭제했어요." : $"기록 {deleted}개를 삭제했고 {failed}개는 삭제하지 못했어요.";
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            Status.Text = "기록을 삭제하지 못했어요.";
        }
        recordsChanged?.Invoke();
    }
}
