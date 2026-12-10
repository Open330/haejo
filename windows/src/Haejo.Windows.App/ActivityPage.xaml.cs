using System.Windows;
using System.Windows.Controls;
using Haejo.Windows.Core;

namespace Haejo.Windows.App;

public partial class ActivityPage : UserControl
{
    IActivitySource? source;
    ActivityReport? report;
    string? selectedKey;
    bool loading, again;

    public ActivityPage() => InitializeComponent();

    public void Configure(IActivitySource? activitySource) => source = activitySource;

    public void FocusSearch()
    {
        Search.Focus();
        Search.SelectAll();
    }

    /// <summary>Reads the history again; a request during a read runs once after it.</summary>
    public async void RequestRefresh()
    {
        if (loading)
        {
            again = true;
            return;
        }
        if (source is null)
        {
            ShowProblem("Haejo 명령을 찾지 못했어요. `uv tool install --editable .`로 설치했는지 확인하거나, HAEJO_EXECUTABLE에 haejo.exe 경로를 지정해 주세요.");
            Summary.Text = "";
            return;
        }
        loading = true;
        RefreshButton.IsEnabled = false;
        try
        {
            do
            {
                again = false;
                try
                {
                    report = await source.LoadAsync(CancellationToken.None);
                    ShowProblem(null);
                }
                catch (ActivityUnavailableException e)
                {
                    ShowProblem(e.Message);
                }
                catch (Exception e) when (e is System.IO.IOException or InvalidOperationException or System.ComponentModel.Win32Exception)
                {
                    // Never let a refresh (async void) take the app, and its approval pipe, down.
                    ShowProblem("실행 기록을 읽지 못했어요. 잠시 후 새로고침해 주세요.");
                }
                Apply();
            } while (again);
        }
        finally
        {
            loading = false;
            RefreshButton.IsEnabled = true;
        }
    }

    void ShowProblem(string? message)
    {
        Problem.Visibility = message is null ? Visibility.Collapsed : Visibility.Visible;
        ProblemText.Text = message ?? "";
    }

    void OnRefreshClick(object sender, RoutedEventArgs e) => RequestRefresh();

    void OnQueryChanged(object sender, RoutedEventArgs e)
    {
        if (SearchHint is null) return;
        SearchHint.Visibility = Search.Text.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
        Apply();
    }

    ActivityFilter CurrentFilter => Filter.SelectedIndex switch
    {
        1 => ActivityFilter.Failed,
        2 => ActivityFilter.Incomplete,
        _ => ActivityFilter.All,
    };

    void Apply()
    {
        if (report is null || Rows is null) return;
        var rows = ActivityView.Rows(report, CurrentFilter, Search.Text, DateTimeOffset.Now, TimeZoneInfo.Local);
        var keep = selectedKey;
        Rows.ItemsSource = rows;
        Summary.Text = ActivityView.Summary(report, rows.Count);
        var row = rows.FirstOrDefault(r => r.Key == keep) ?? rows.FirstOrDefault();
        Rows.SelectedItem = row;
        if (row is null) ShowDetail(null);
    }

    void OnRowSelected(object sender, SelectionChangedEventArgs e)
    {
        if (Rows.SelectedItem is ActivityRow row)
        {
            selectedKey = row.Key;
            ShowDetail(row.Group);
        }
    }

    void ShowDetail(ActivityGroup? group)
    {
        Detail.ItemsSource = group is null ? null : ActivityView.Detail(group, DateTimeOffset.Now, TimeZoneInfo.Local);
        EmptyDetail.Visibility = group is null ? Visibility.Visible : Visibility.Collapsed;
        EmptyDetail.Text = report is { Groups.Count: 0 } ? "아직 실행 기록이 없어요." : "왼쪽에서 기록을 선택하세요.";
    }
}
