using System.Collections.Concurrent;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace Haejo.Windows.Core;

/// <summary>
/// Serves <see cref="ApprovalCenter"/> on <c>\\.\pipe\haejo-approval-&lt;user SID&gt;</c>, one JSON line
/// each way per connection (haejo/approval_pipe.py is the client). Only this user can open the pipe,
/// never over the network, and the first instance must be ours, so another process cannot sit on
/// the name and receive requests.
/// </summary>
[SupportedOSPlatform("windows")]
public sealed class ApprovalPipeServer : IDisposable
{
    public const int MaxLine = 1 << 20;
    readonly ApprovalCenter center;
    readonly CancellationTokenSource stop = new();
    readonly SecurityIdentifier user = WindowsIdentity.GetCurrent().User!;
    readonly ConcurrentDictionary<Task, byte> serving = new();
    Task? loop;

    public ApprovalPipeServer(ApprovalCenter center, string? name = null)
    {
        this.center = center;
        Name = name ?? "haejo-approval-" + user.Value;
    }

    /// <summary>The pipe name without the <c>\\.\pipe\</c> prefix.</summary>
    public string Name { get; }

    PipeSecurity Security()
    {
        var security = new PipeSecurity();
        security.SetOwner(user);
        security.SetAccessRuleProtection(isProtected: true, preserveInheritance: false);
        security.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.NetworkSid, null),
            PipeAccessRights.FullControl, AccessControlType.Deny));
        security.AddAccessRule(new PipeAccessRule(user, PipeAccessRights.ReadWrite | PipeAccessRights.CreateNewInstance
            | PipeAccessRights.Synchronize, AccessControlType.Allow));
        return security;
    }

    NamedPipeServerStream Create(bool first) => NamedPipeServerStreamAcl.Create(Name, PipeDirection.InOut,
        NamedPipeServerStream.MaxAllowedServerInstances, PipeTransmissionMode.Byte,
        PipeOptions.Asynchronous | (first ? PipeOptions.FirstPipeInstance : PipeOptions.None), 0, 0, Security());

    /// <summary>Starts listening. Throws IOException/UnauthorizedAccessException when the name is taken.</summary>
    public void Start()
    {
        if (loop is not null) return;
        var first = Create(first: true);
        loop = Task.Run(() => Accept(first));
    }

    async Task Accept(NamedPipeServerStream next)
    {
        while (!stop.IsCancellationRequested)
        {
            var pipe = next;
            try { await pipe.WaitForConnectionAsync(stop.Token).ConfigureAwait(false); }
            catch (Exception e) when (e is OperationCanceledException or ObjectDisposedException) { pipe.Dispose(); return; }
            catch (IOException) { pipe.Dispose(); next = Create(first: false); continue; }
            next = Create(first: false);
            var serve = Task.Run(() => Serve(pipe));
            serving[serve] = 0;
            _ = serve.ContinueWith(t => serving.TryRemove(t, out _), TaskScheduler.Default);
        }
        next.Dispose();
    }

    async Task Serve(NamedPipeServerStream pipe)
    {
        await using var _ = pipe;
        try
        {
            var line = await ReadLine(pipe).ConfigureAwait(false);
            if (line is null) return;
            JsonObject reply;
            try
            {
                reply = JsonNode.Parse(line) is JsonObject message
                    ? center.Handle(message, () => CallerLeft(pipe), () => stop.IsCancellationRequested)
                    : new JsonObject { ["status"] = "invalid" };
            }
            catch (JsonException) { reply = new JsonObject { ["status"] = "invalid" }; }
            var bytes = Encoding.UTF8.GetBytes(reply.ToJsonString() + "\n");
            // Not stop.Token: when the server stops, a plan that is still waiting answers
            // "pending" with its id, and that answer must reach the asker to be resumed.
            using var send = new CancellationTokenSource(TimeSpan.FromSeconds(2));
            await pipe.WriteAsync(bytes, send.Token).ConfigureAwait(false);
            await pipe.FlushAsync(send.Token).ConfigureAwait(false);
            pipe.WaitForPipeDrain();
        }
        // A caller that leaves before the answer must not take this app down.
        catch (Exception e) when (e is IOException or OperationCanceledException or ObjectDisposedException) { }
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    static extern bool PeekNamedPipe(Microsoft.Win32.SafeHandles.SafePipeHandle pipe, IntPtr buffer, uint size,
        IntPtr read, out uint available, IntPtr left);

    /// <summary>
    /// Whether the client closed its end. PipeStream.IsConnected only turns false after a read or
    /// write fails, and none happens while a card waits, so ask the pipe itself.
    /// </summary>
    static bool CallerLeft(NamedPipeServerStream pipe)
    {
        try { return !PeekNamedPipe(pipe.SafePipeHandle, IntPtr.Zero, 0, IntPtr.Zero, out _, IntPtr.Zero); }
        catch (Exception e) when (e is ObjectDisposedException or InvalidOperationException) { return true; }
    }

    async Task<byte[]?> ReadLine(NamedPipeServerStream pipe)
    {
        var data = new MemoryStream();
        var buffer = new byte[65536];
        while (true)
        {
            var n = await pipe.ReadAsync(buffer, stop.Token).ConfigureAwait(false);
            if (n <= 0) return null;
            var newline = Array.IndexOf(buffer, (byte)'\n', 0, n);
            data.Write(buffer, 0, newline >= 0 ? newline : n);
            if (data.Length > MaxLine) return null;
            if (newline >= 0) return data.ToArray();
        }
    }

    public void Dispose()
    {
        stop.Cancel();
        // Requests still waiting on a card end too (their callers see the pipe close), so every
        // instance is gone and turning approval back on can take the name again.
        try { Task.WaitAll([.. serving.Keys, loop ?? Task.CompletedTask], TimeSpan.FromSeconds(3)); } catch (AggregateException) { }
        stop.Dispose();
    }
}
