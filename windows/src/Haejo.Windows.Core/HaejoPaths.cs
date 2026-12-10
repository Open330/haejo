using System.Text.RegularExpressions;

namespace Haejo.Windows.Core;

/// <summary>Where the runtime keeps its files on Windows (haejo/preferences.py, access_log.py).</summary>
public sealed record HaejoPaths(string ProductDirectory)
{
    public string Logs => Path.Combine(ProductDirectory, "Logs");
    public string Tasks => Path.Combine(ProductDirectory, "Tasks");
    public string Preferences => Path.Combine(ProductDirectory, "preferences.json");

    /// <summary>%LOCALAPPDATA%\Haejo, falling back to the profile's AppData\Local.</summary>
    public static HaejoPaths ForCurrentUser(Func<string, string?>? environment = null)
    {
        environment ??= Environment.GetEnvironmentVariable;
        var local = environment("LOCALAPPDATA");
        if (string.IsNullOrEmpty(local))
            local = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "AppData", "Local");
        return new HaejoPaths(Path.Combine(local, "Haejo"));
    }
}

/// <summary>Deletes stored access receipts and nothing else, as the macOS settings page does.</summary>
public static partial class RecordCleanup
{
    // haejo/access_log.py _NAMES and _DAYS.
    [GeneratedRegex(@"^(?:haejo|tacto)-\d{8}T\d{12}Z-[0-9a-f]{32}\.jsonl$")]
    private static partial Regex RunName();

    [GeneratedRegex(@"^haejo-day-\d{8}\.jsonl$")]
    private static partial Regex DayName();

    public static bool IsRecord(string name) => RunName().IsMatch(name) || DayName().IsMatch(name);

    /// <summary>Deletes recognised receipt files (never links, folders or other files). Returns (deleted, failed).</summary>
    public static (int Deleted, int Failed) DeleteAll(string logs)
    {
        var folder = new DirectoryInfo(logs);
        if (!folder.Exists) return (0, 0);
        if (folder.LinkTarget is not null) throw new IOException("the Logs folder is a link");
        int deleted = 0, failed = 0;
        foreach (var file in folder.EnumerateFiles())
        {
            if (!IsRecord(file.Name) || file.LinkTarget is not null || file.Attributes.HasFlag(FileAttributes.ReparsePoint)) continue;
            try
            {
                file.Delete();
                deleted++;
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException)
            {
                failed++;
            }
        }
        return (deleted, failed);
    }
}
