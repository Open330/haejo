using System.IO.Pipes;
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
            _ = Task.Run(() => Serve(pipe));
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
                    ? center.Handle(message, () => !pipe.IsConnected)
                    : new JsonObject { ["status"] = "invalid" };
            }
            catch (JsonException) { reply = new JsonObject { ["status"] = "invalid" }; }
            var bytes = Encoding.UTF8.GetBytes(reply.ToJsonString() + "\n");
            await pipe.WriteAsync(bytes, stop.Token).ConfigureAwait(false);
            await pipe.FlushAsync(stop.Token).ConfigureAwait(false);
            pipe.WaitForPipeDrain();
        }
        // A caller that leaves before the answer must not take this app down.
        catch (Exception e) when (e is IOException or OperationCanceledException or ObjectDisposedException) { }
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
        try { loop?.Wait(TimeSpan.FromSeconds(2)); } catch (AggregateException) { }
        stop.Dispose();
    }
}
