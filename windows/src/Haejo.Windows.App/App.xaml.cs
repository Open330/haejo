using System.Security.Principal;
using System.Windows;
using Haejo.Windows.Core;
using Forms = System.Windows.Forms;

namespace Haejo.Windows.App;

/// <summary>
/// One copy per user. While menu approval is on the app keeps running in the notification area
/// after its window closes, so a run started by an agent can still ask for approval.
/// </summary>
public partial class App : Application
{
    Mutex? single;
    EventWaitHandle? showSignal;
    Forms.NotifyIcon? tray;
    MainWindow? window;
    bool quitting;

    public ApprovalHost Approvals { get; private set; } = null!;

    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);
        var user = WindowsIdentity.GetCurrent().User!.Value;
        single = new Mutex(initiallyOwned: true, @"Local\Haejo.Windows.App." + user, out var first);
        showSignal = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\Haejo.Windows.App.Show." + user);
        if (!first)
        {
            // Bring the running copy forward instead of opening a second one.
            showSignal.Set();
            Shutdown();
            return;
        }
        var signal = showSignal;
        new Thread(() =>
        {
            try { while (signal.WaitOne()) Dispatcher.BeginInvoke(() => ShowMain(activate: true)); }
            catch (ObjectDisposedException) { }
        }) { IsBackground = true, Name = "show-signal" }.Start();

        Approvals = new ApprovalHost(HaejoPaths.ForCurrentUser(), Dispatcher);
        Approvals.Changed += UpdateTray;
        Approvals.Refresh();
        // Like the macOS app, a --background launch opens no window: it waits in the
        // notification area, or shows the window unfocused when there is no tray to wait in.
        var background = e.Args.Contains("--background");
        if (!background || !Approvals.Listening) ShowMain(activate: !background);
    }

    public void ShowMain(bool activate)
    {
        if (window is null)
        {
            window = new MainWindow { ShowActivated = activate };
            window.Closing += (_, args) =>
            {
                // Quitting from the tray closes for real, without the stay-in-tray notice.
                if (quitting || !Approvals.Listening) return;
                // Keep answering approval requests from the notification area.
                args.Cancel = true;
                window.Hide();
                tray?.ShowBalloonTip(4000, "Haejo", "승인 요청을 받기 위해 알림 영역에서 계속 실행됩니다.", Forms.ToolTipIcon.Info);
            };
            window.Closed += (_, _) => { window = null; if (!Approvals.Listening) Shutdown(); };
        }
        window.Show();
        if (window.WindowState == WindowState.Minimized) window.WindowState = WindowState.Normal;
        if (activate) window.Activate();
    }

    void UpdateTray()
    {
        if (Approvals.Listening && tray is null)
        {
            tray = new Forms.NotifyIcon
            {
                Icon = System.Drawing.SystemIcons.Shield,
                Text = "Haejo — 승인 요청 받는 중",
                Visible = true,
                ContextMenuStrip = new Forms.ContextMenuStrip(),
            };
            tray.ContextMenuStrip.Items.Add("Haejo 열기", null, (_, _) => ShowMain(activate: true));
            tray.ContextMenuStrip.Items.Add("끝내기", null, (_, _) => Quit());
            tray.MouseClick += (_, args) => { if (args.Button == Forms.MouseButtons.Left) ShowMain(activate: true); };
        }
        else if (!Approvals.Listening && tray is not null)
        {
            tray.Visible = false;
            tray.Dispose();
            tray = null;
            if (window is null || !window.IsVisible) Shutdown();
        }
    }

    void Quit()
    {
        quitting = true;
        window?.Close();
        Shutdown();
    }

    protected override void OnExit(ExitEventArgs e)
    {
        Approvals?.Dispose();
        if (tray is not null) { tray.Visible = false; tray.Dispose(); }
        showSignal?.Dispose();
        single?.Dispose();
        base.OnExit(e);
    }
}
