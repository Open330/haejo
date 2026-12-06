using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Threading;
using Haejo.Windows.Core;

namespace Haejo.Windows.App;

public partial class MainWindow : Window
{
    public static readonly RoutedCommand RefreshCommand = new();
    public static readonly RoutedCommand FindCommand = new();

    readonly HaejoPaths paths = HaejoPaths.ForCurrentUser();
    readonly DispatcherTimer debounce = new() { Interval = TimeSpan.FromMilliseconds(700) };
    FileSystemWatcher? watcher;
    bool changedWhileInactive;

    public MainWindow()
    {
        InitializeComponent();
        // --background: open without taking the foreground from what the person is doing.
        ShowActivated = !Environment.GetCommandLineArgs().Skip(1).Contains("--background");
        var executable = HaejoCli.Locate();
        Activity.Configure(executable is null ? null : new HaejoCli(executable));
        Settings.Configure(paths, executable, onRecordsChanged: () => Activity.RequestRefresh());
        debounce.Tick += (_, _) =>
        {
            debounce.Stop();
            Activity.RequestRefresh();
        };
        Loaded += (_, _) => Activity.RequestRefresh();
        // Like the Mac window: refresh while it is in use, catch up when it is used again.
        Activated += (_, _) =>
        {
            EnsureWatcher();
            if (changedWhileInactive || watcher is null) Activity.RequestRefresh();
            changedWhileInactive = false;
        };
        Closed += (_, _) => watcher?.Dispose();
    }

    /// <summary>Watches %LOCALAPPDATA%\Haejo once it exists; reading never creates it.</summary>
    void EnsureWatcher()
    {
        if (watcher is not null || !Directory.Exists(paths.ProductDirectory)) return;
        try
        {
            watcher = new FileSystemWatcher(paths.ProductDirectory)
            {
                IncludeSubdirectories = true,
                NotifyFilter = NotifyFilters.FileName | NotifyFilters.LastWrite | NotifyFilters.Size,
            };
            FileSystemEventHandler changed = (_, e) => Dispatcher.BeginInvoke(() => OnRecordsChanged(e.FullPath));
            watcher.Created += changed;
            watcher.Changed += changed;
            watcher.Deleted += changed;
            watcher.Renamed += (_, e) => Dispatcher.BeginInvoke(() => OnRecordsChanged(e.FullPath));
            watcher.EnableRaisingEvents = true;
        }
        catch (Exception e) when (e is IOException or ArgumentException or UnauthorizedAccessException)
        {
            watcher = null;
        }
    }

    void OnRecordsChanged(string path)
    {
        if (!path.StartsWith(paths.Logs, StringComparison.OrdinalIgnoreCase) &&
            !path.StartsWith(paths.Tasks, StringComparison.OrdinalIgnoreCase)) return;
        if (!IsActive || Activity.Visibility != Visibility.Visible)
        {
            changedWhileInactive = true;
            return;
        }
        debounce.Stop();
        debounce.Start();
    }

    void OnNavigate(object sender, SelectionChangedEventArgs e)
    {
        if (Activity is null || Settings is null) return;
        var settings = Navigation.SelectedItem == SettingsTab;
        Activity.Visibility = settings ? Visibility.Collapsed : Visibility.Visible;
        Settings.Visibility = settings ? Visibility.Visible : Visibility.Collapsed;
        if (settings) Settings.Reload();
        else if (changedWhileInactive) { changedWhileInactive = false; Activity.RequestRefresh(); }
    }

    void OnRefreshCommand(object sender, ExecutedRoutedEventArgs e) => Activity.RequestRefresh();

    void OnFindCommand(object sender, ExecutedRoutedEventArgs e)
    {
        Navigation.SelectedItem = ActivityTab;
        Activity.FocusSearch();
    }
}
