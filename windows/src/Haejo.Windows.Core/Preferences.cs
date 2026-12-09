using System.Text.Json;
using System.Text.Json.Nodes;

namespace Haejo.Windows.Core;

/// <summary>
/// The settings the Windows app edits in preferences.json. The runtime only
/// reads this file (haejo/preferences.py); validation here matches it, and
/// keys this app does not edit are kept as they were.
/// </summary>
public sealed record HaejoPreferences(bool LoggingEnabled = true, int RetentionDays = 30, bool RequireMenuApproval = false)
{
    public static readonly int[] RetentionChoices = [7, 30, 90];
    public const int MaxBytes = 16384;
}

public static class PreferencesFile
{
    /// <summary>The file's object when it is one the runtime would accept, else empty.</summary>
    internal static JsonObject ReadObject(string path)
    {
        try
        {
            var info = new FileInfo(path);
            if (!info.Exists || info.LinkTarget is not null || info.Length > HaejoPreferences.MaxBytes) return [];
            if (JsonNode.Parse(File.ReadAllBytes(path)) is not JsonObject value) return [];
            // An absent schema means 1; `"schema": null` or 1.0 is refused, as in preferences.py.
            if (value.TryGetPropertyValue("schema", out var schema) && (schema is null || IntegerToken(schema) != 1)) return [];
            return value;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException or FormatException or InvalidOperationException)
        {
            return [];
        }
    }

    /// <summary>A JSON integer written without fraction or exponent, as Python's `type(v) is int` sees it.</summary>
    static int? IntegerToken(JsonNode node)
    {
        if (node.GetValueKind() != JsonValueKind.Number) return null;
        var text = node.ToJsonString();
        var digits = text.StartsWith('-') ? text[1..] : text;
        return digits.Length is > 0 and < 10 && digits.All(char.IsAsciiDigit) ? int.Parse(text, System.Globalization.CultureInfo.InvariantCulture) : null;
    }

    public static HaejoPreferences Load(string path)
    {
        var value = ReadObject(path);
        var logging = value["logging_enabled"] is JsonNode l && l.GetValueKind() is JsonValueKind.True or JsonValueKind.False
            ? l.GetValue<bool>() : true;
        var retention = 30;
        if (value["retention_days"] is JsonNode r && IntegerToken(r) is int days && HaejoPreferences.RetentionChoices.Contains(days))
            retention = days;
        // Like preferences.py: only a JSON true turns approval on.
        var approval = value["require_menu_approval"] is JsonNode a && a.GetValueKind() == JsonValueKind.True;
        return new HaejoPreferences(logging, retention, approval);
    }

    /// <summary>Writes the settings this app edits, keeping every other key, by atomic replace.</summary>
    public static void Save(string path, HaejoPreferences preferences)
    {
        if (!HaejoPreferences.RetentionChoices.Contains(preferences.RetentionDays))
            throw new ArgumentOutOfRangeException(nameof(preferences), "retention must be 7, 30 or 90 days");
        var directory = Path.GetDirectoryName(Path.GetFullPath(path))!;
        Directory.CreateDirectory(directory);
        if (new FileInfo(path).LinkTarget is not null || new DirectoryInfo(directory).LinkTarget is not null)
            throw new IOException("preferences path is a link");
        var value = ReadObject(path);
        value["schema"] = 1;
        value["logging_enabled"] = preferences.LoggingEnabled;
        value["retention_days"] = preferences.RetentionDays;
        value["require_menu_approval"] = preferences.RequireMenuApproval;
        var bytes = JsonSerializer.SerializeToUtf8Bytes(value);
        if (bytes.Length > HaejoPreferences.MaxBytes) throw new IOException("preferences would be too large");
        var temporary = Path.Combine(directory, ".haejo-" + Guid.NewGuid().ToString("N") + ".tmp");
        try
        {
            using (var stream = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                stream.Write(bytes);
                stream.Flush(flushToDisk: true);
            }
            File.Move(temporary, path, overwrite: true);
        }
        finally
        {
            if (File.Exists(temporary)) File.Delete(temporary);
        }
    }
}
