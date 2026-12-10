using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Threading;
using Haejo.Windows.Core;

namespace Haejo.Windows.App;

/// <summary>
/// One approval card. It never takes the foreground by itself: Haejo may be driving another app,
/// and a card that grabs focus would send the person's typing to it. It stays on top, flashes in
/// the taskbar, and is answered by a click (then Esc means 거절).
/// </summary>
public partial class ApprovalCard : Window
{
    readonly ApprovalCenter center;
    readonly ApprovalCenter.Request entry;
    readonly DateTime deadline;
    readonly DispatcherTimer watch = new() { Interval = TimeSpan.FromMilliseconds(250) };
    bool answered;

    public ApprovalCard(ApprovalCenter center, ApprovalCenter.Request entry, TimeSpan lifetime, IReadOnlyList<ApprovalChoice> choices)
    {
        InitializeComponent();
        this.center = center;
        this.entry = entry;
        deadline = DateTime.UtcNow + lifetime;
        Heading.Text = ApprovalCenter.Title(entry, ProcessName);
        Details.Text = ApprovalCenter.Summary(entry);
        foreach (var choice in choices)
        {
            var button = new Button
            {
                Content = ApprovalCenter.Label(choice), Padding = new Thickness(14, 6, 14, 6), Margin = new Thickness(8, 4, 0, 4),
                IsCancel = choice == ApprovalChoice.Deny,
            };
            AutomationProperties.SetName(button, ApprovalCenter.Label(choice));
            AutomationProperties.SetAutomationId(button, "choice-" + choice.ToString().ToLowerInvariant());
            button.Click += (_, _) => Answer(choice);
            Buttons.Children.Add(button);
        }
        watch.Tick += (_, _) => Tick();
        Loaded += (_, _) => { PlaceBottomRight(); Tick(); watch.Start(); Flash(); };
        Closed += (_, _) =>
        {
            watch.Stop();
            if (!answered) center.Abandon(entry);
        };
        // The window is not active until the person clicks it; then Esc refuses.
        PreviewKeyDown += (_, e) => { if (e.Key == Key.Escape) { Answer(ApprovalChoice.Deny); e.Handled = true; } };
    }

    static string? ProcessName(int pid)
    {
        try { using var process = System.Diagnostics.Process.GetProcessById(pid); return process.ProcessName; }
        catch (Exception e) when (e is ArgumentException or InvalidOperationException) { return null; }
    }

    void Answer(ApprovalChoice choice)
    {
        if (answered) return;
        answered = true;
        center.Decide(entry, choice);
        Close();
    }

    void Tick()
    {
        // A request that ended elsewhere (its caller left, or it expired) closes its card.
        if (!center.IsPending(entry)) { answered = true; Close(); return; }
        var left = deadline - DateTime.UtcNow;
        if (left <= TimeSpan.Zero) { Close(); return; }
        Remaining.Text = left.TotalMinutes >= 1 ? $"{(int)Math.Ceiling(left.TotalMinutes)}분 안에 답하지 않으면 거절됩니다."
                                                 : $"{(int)Math.Ceiling(left.TotalSeconds)}초 안에 답하지 않으면 거절됩니다.";
    }

    void PlaceBottomRight()
    {
        var area = SystemParameters.WorkArea;
        Left = area.Right - ActualWidth - 16;
        Top = area.Bottom - ActualHeight - 16;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct FLASHWINFO { public uint cbSize; public IntPtr hwnd; public uint dwFlags; public uint uCount; public uint dwTimeout; }

    [DllImport("user32.dll")]
    static extern bool FlashWindowEx(ref FLASHWINFO info);

    void Flash()
    {
        // FLASHW_TRAY | FLASHW_TIMERNOFG: flash the taskbar button until the card is clicked.
        var info = new FLASHWINFO { hwnd = new WindowInteropHelper(this).Handle, dwFlags = 0x2 | 0xC, uCount = uint.MaxValue };
        info.cbSize = (uint)Marshal.SizeOf(info);
        FlashWindowEx(ref info);
    }
}
