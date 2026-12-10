using System.Diagnostics;
using System.Text;

namespace Haejo.Windows.Core;

public interface IActivitySource
{
    Task<ActivityReport> LoadAsync(CancellationToken cancellation);
}

/// <summary>Why the history could not be read, in words for the window.</summary>
public sealed class ActivityUnavailableException(string message, Exception? inner = null) : Exception(message, inner);

/// <summary>Finds the installed `haejo` command and asks it for the activity report.</summary>
public sealed class HaejoCli(string executable) : IActivitySource
{
    public string Executable { get; } = executable;
    public static readonly TimeSpan Timeout = TimeSpan.FromSeconds(30);

    /// <summary>
    /// HAEJO_EXECUTABLE when it names an existing absolute file; else `haejo.exe`
    /// on PATH (never the current directory); else the uv tool folder
    /// %USERPROFILE%\.local\bin. Null when none exists.
    /// </summary>
    public static string? Locate(Func<string, string?>? environment = null, Func<string, bool>? exists = null, bool windows = true)
    {
        environment ??= Environment.GetEnvironmentVariable;
        exists ??= File.Exists;
        var name = windows ? "haejo.exe" : "haejo";
        var explicitPath = environment("HAEJO_EXECUTABLE");
        if (!string.IsNullOrEmpty(explicitPath))
            return Path.IsPathFullyQualified(explicitPath) && exists(explicitPath) ? explicitPath : null;
        var separator = windows ? ';' : ':';
        foreach (var folder in (environment("PATH") ?? "").Split(separator, StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries))
        {
            var unquoted = folder.Trim('"');
            if (!Path.IsPathFullyQualified(unquoted)) continue;
            var candidate = Path.Combine(unquoted, name);
            if (exists(candidate)) return candidate;
        }
        var profile = environment("USERPROFILE") ?? environment("HOME");
        if (!string.IsNullOrEmpty(profile))
        {
            var candidate = Path.Combine(profile, ".local", "bin", name);
            if (exists(candidate)) return candidate;
        }
        return null;
    }

    public async Task<ActivityReport> LoadAsync(CancellationToken cancellation)
    {
        var (exit, output) = await RunAsync(["activity", "--json"], cancellation).ConfigureAwait(false);
        if (exit != 0)
            // Releases before `activity` existed print their usage and exit 2.
            throw new ActivityUnavailableException(exit == 2
                ? "설치된 Haejo가 실행 기록 보기를 지원하지 않아요. Haejo를 업데이트해 주세요."
                : "실행 기록을 읽지 못했어요. 잠시 후 새로고침해 주세요.");
        try
        {
            return ActivityReport.Parse(output);
        }
        catch (Exception e) when (e is FormatException or System.Text.Json.JsonException)
        {
            throw new ActivityUnavailableException("실행 기록 형식을 읽지 못했어요. Haejo와 이 앱의 버전을 맞춰 주세요.", e);
        }
    }

    async Task<(int Exit, string Output)> RunAsync(IEnumerable<string> arguments, CancellationToken cancellation)
    {
        var start = new ProcessStartInfo(Executable)
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            RedirectStandardInput = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
        };
        foreach (var argument in arguments) start.ArgumentList.Add(argument);
        start.Environment["PYTHONIOENCODING"] = "utf-8";
        using var process = new Process { StartInfo = start };
        try
        {
            process.Start();
        }
        catch (Exception e) when (e is System.ComponentModel.Win32Exception or InvalidOperationException)
        {
            throw new ActivityUnavailableException("Haejo를 실행하지 못했어요. 설치 상태를 확인해 주세요.", e);
        }
        process.StandardInput.Close();   // silence is not consent: nothing here ever answers a prompt
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
        timeout.CancelAfter(Timeout);
        var output = process.StandardOutput.ReadToEndAsync(timeout.Token);
        var error = process.StandardError.ReadToEndAsync(timeout.Token);
        try
        {
            await process.WaitForExitAsync(timeout.Token).ConfigureAwait(false);
            var stdout = await output.ConfigureAwait(false);
            var stderr = await error.ConfigureAwait(false);
            return (process.ExitCode, process.ExitCode == 0 ? stdout : stdout + stderr);
        }
        catch (OperationCanceledException)
        {
            // Kill throws more than InvalidOperationException (part of the tree may refuse to end);
            // none of that may escape as anything but "activity unavailable".
            try { process.Kill(entireProcessTree: true); }
            catch (Exception e) when (e is InvalidOperationException or System.ComponentModel.Win32Exception
                or AggregateException or NotSupportedException) { }
            if (cancellation.IsCancellationRequested) throw;
            throw new ActivityUnavailableException("실행 기록을 읽는 데 너무 오래 걸려요. 잠시 후 새로고침해 주세요.");
        }
    }
}
