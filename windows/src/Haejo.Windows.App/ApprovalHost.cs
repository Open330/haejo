using System.IO;
using System.Windows;
using System.Windows.Threading;
using Haejo.Windows.Core;

namespace Haejo.Windows.App;

/// <summary>
/// Keeps the approval pipe up while <c>require_menu_approval</c> is on and shows its cards one at a
/// time, as the Mac menu app does. With the switch off nothing listens, and the CLI keeps its
/// <c>--yes</c>/terminal behaviour.
/// </summary>
public sealed class ApprovalHost : IDisposable
{
    readonly Dispatcher dispatcher;
    readonly HaejoPaths paths;
    readonly Queue<(ApprovalCenter.Request, TimeSpan, bool)> queue = new();
    ApprovalPipeServer? server;
    long? stoppedAt;
    bool showing;

    public ApprovalHost(HaejoPaths paths, Dispatcher dispatcher)
    {
        this.paths = paths;
        this.dispatcher = dispatcher;
        Center = new ApprovalCenter(paths.ProductDirectory)
        {
            Present = (entry, lifetime, broader) => dispatcher.BeginInvoke(() =>
            {
                queue.Enqueue((entry, lifetime, broader));
                ShowNext();
            }),
        };
    }

    public ApprovalCenter Center { get; }
    public bool Listening => server is not null;
    /// <summary>Why the pipe could not be opened (another copy holds it), or null.</summary>
    public string? Problem { get; private set; }
    public event Action? Changed;

    /// <summary>Follows the preference: listen when it is on, stop when it is off.</summary>
    public void Refresh()
    {
        var on = PreferencesFile.Load(paths.Preferences).RequireMenuApproval;
        if (on && server is null)
        {
            // Just after this app stopped its own server, an asker may take a moment to close its
            // end of the old pipe: only then retry briefly (the UI waits at most about a second).
            // Any other failure is another copy holding the name, reported at once.
            var retries = stoppedAt is long at && Environment.TickCount64 - at < 5000 ? 10 : 0;
            for (var attempt = 0; server is null; attempt++)
            {
                try
                {
                    var started = new ApprovalPipeServer(Center);
                    started.Start();
                    server = started;
                    Problem = null;
                }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException)
                {
                    if (attempt < retries) { Thread.Sleep(100); continue; }
                    Problem = "승인 연결을 열지 못했어요. 다른 Haejo 창이 이미 열려 있는지 확인해 주세요.";
                    break;
                }
            }
        }
        else if (!on && server is not null)
        {
            server.Dispose();
            server = null;
            Problem = null;
            stoppedAt = Environment.TickCount64;
        }
        Changed?.Invoke();
    }

    void ShowNext()
    {
        while (!showing && queue.Count > 0)
        {
            var (entry, lifetime, broader) = queue.Dequeue();
            if (!Center.IsPending(entry)) continue;
            showing = true;
            var card = new ApprovalCard(Center, entry, lifetime, Center.ChoicesFor(entry, broader));
            card.Closed += (_, _) => { showing = false; ShowNext(); };
            card.Show();
        }
    }

    public void Dispose()
    {
        server?.Dispose();
        server = null;
    }
}
