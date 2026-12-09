using System.Text.Json.Nodes;
using Haejo.Windows.Core;

namespace Haejo.Windows.Core.Tests;

public sealed class TempFolder : IDisposable
{
    public string Path { get; } = System.IO.Path.Combine(System.IO.Path.GetTempPath(), "haejo-win-tests-" + Guid.NewGuid().ToString("N"));
    public TempFolder() => Directory.CreateDirectory(Path);
    public string File(string name) => System.IO.Path.Combine(Path, name);
    public void Dispose() => Directory.Delete(Path, recursive: true);
}

public class PreferencesTests
{
    [Fact]
    public void MissingFileGivesDefaultsAndCreatesNothing()
    {
        using var folder = new TempFolder();
        Assert.Equal(new HaejoPreferences(true, 30), PreferencesFile.Load(folder.File("preferences.json")));
        Assert.Empty(Directory.EnumerateFileSystemEntries(folder.Path));
    }

    [Theory]
    [InlineData("""{"schema":1,"logging_enabled":false,"retention_days":7}""", false, 7)]
    [InlineData("""{"logging_enabled":false,"retention_days":90}""", false, 90)]
    [InlineData("""{"schema":1,"logging_enabled":0,"retention_days":30.0}""", true, 30)]
    [InlineData("""{"schema":1,"retention_days":3e1}""", true, 30)]
    [InlineData("""{"schema":1,"retention_days":14}""", true, 30)]
    [InlineData("""{"schema":1.0,"logging_enabled":false}""", true, 30)]
    [InlineData("""{"schema":null,"logging_enabled":false}""", true, 30)]
    [InlineData("""{"schema":2,"logging_enabled":false}""", true, 30)]
    [InlineData("""[1,2]""", true, 30)]
    [InlineData("""not json""", true, 30)]
    public void ReadsOnlyWhatPreferencesPyAccepts(string json, bool logging, int days)
    {
        using var folder = new TempFolder();
        File.WriteAllText(folder.File("preferences.json"), json);
        Assert.Equal(new HaejoPreferences(logging, days), PreferencesFile.Load(folder.File("preferences.json")));
    }

    [Fact]
    public void OversizedFileIsIgnored()
    {
        using var folder = new TempFolder();
        File.WriteAllText(folder.File("preferences.json"), """{"logging_enabled":false,"pad":""" + "\"" + new string('x', 16400) + "\"}");
        Assert.Equal(new HaejoPreferences(), PreferencesFile.Load(folder.File("preferences.json")));
    }

    [Fact]
    public void SaveKeepsOtherKeysAndLeavesNoTemporaryFile()
    {
        using var folder = new TempFolder();
        var path = folder.File("Haejo/preferences.json");
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        File.WriteAllText(path, """{"schema":1,"require_menu_approval":true,"helper_idle_minutes":5,"future":{"a":[1]}}""");
        Assert.True(PreferencesFile.Load(path).RequireMenuApproval);
        PreferencesFile.Save(path, PreferencesFile.Load(path) with { LoggingEnabled = false, RetentionDays = 90 });
        var saved = JsonNode.Parse(File.ReadAllText(path))!.AsObject();
        Assert.Equal(1, (int)saved["schema"]!);
        Assert.False((bool)saved["logging_enabled"]!);
        Assert.Equal(90, (int)saved["retention_days"]!);
        Assert.True((bool)saved["require_menu_approval"]!);
        Assert.Equal(5, (int)saved["helper_idle_minutes"]!);
        Assert.Equal(1, (int)saved["future"]!["a"]![0]!);
        Assert.Equal(["preferences.json"], Directory.EnumerateFiles(Path.GetDirectoryName(path)!).Select(Path.GetFileName));
        Assert.Equal(new HaejoPreferences(false, 90, true), PreferencesFile.Load(path));
        PreferencesFile.Save(path, new HaejoPreferences(false, 90, false));
        Assert.False((bool)JsonNode.Parse(File.ReadAllText(path))!["require_menu_approval"]!);
    }

    [Fact]
    public void OnlyAJsonTrueTurnsMenuApprovalOn()
    {
        using var folder = new TempFolder();
        var path = folder.File("preferences.json");
        foreach (var value in new[] { "1", "\"true\"", "null", "false", "{}" })
        {
            File.WriteAllText(path, "{\"require_menu_approval\":" + value + "}");
            Assert.False(PreferencesFile.Load(path).RequireMenuApproval);
        }
        File.WriteAllText(path, "{\"require_menu_approval\":true}");
        Assert.True(PreferencesFile.Load(path).RequireMenuApproval);
    }

    [Fact]
    public void SaveCreatesTheFolderAndRefusesAnUnknownRetention()
    {
        using var folder = new TempFolder();
        var path = folder.File("New/preferences.json");
        PreferencesFile.Save(path, new HaejoPreferences(true, 7));
        Assert.Equal(new HaejoPreferences(true, 7), PreferencesFile.Load(path));
        Assert.Throws<ArgumentOutOfRangeException>(() => PreferencesFile.Save(path, new HaejoPreferences(true, 14)));
        Assert.Equal(new HaejoPreferences(true, 7), PreferencesFile.Load(path));
    }

    [Fact]
    public void SaveReplacesADamagedFile()
    {
        using var folder = new TempFolder();
        var path = folder.File("preferences.json");
        File.WriteAllText(path, "{broken");
        PreferencesFile.Save(path, new HaejoPreferences(false, 30));
        Assert.Equal(new HaejoPreferences(false, 30), PreferencesFile.Load(path));
    }
}

public class RecordCleanupTests
{
    [Fact]
    public void DeletesOnlyReceipts()
    {
        using var folder = new TempFolder();
        string[] receipts = ["haejo-20261206T010203123456Z-" + new string('a', 32) + ".jsonl",
                             "tacto-20261101T010203123456Z-" + new string('b', 32) + ".jsonl",
                             "haejo-day-20261201.jsonl"];
        string[] kept = [".housekeeping", ".compact.lock", "notes.txt", "haejo-20261206T0102Z-short.jsonl", "haejo-day-2026120.jsonl"];
        foreach (var name in receipts.Concat(kept)) File.WriteAllText(folder.File(name), "x");
        Directory.CreateDirectory(folder.File("haejo-day-20261202.jsonl"));
        Assert.Equal((3, 0), RecordCleanup.DeleteAll(folder.Path));
        Assert.Equal(kept.Order(), Directory.EnumerateFiles(folder.Path).Select(Path.GetFileName).Order());
        Assert.True(Directory.Exists(folder.File("haejo-day-20261202.jsonl")));
    }

    [Fact]
    public void MissingFolderDeletesNothing()
    {
        using var folder = new TempFolder();
        Assert.Equal((0, 0), RecordCleanup.DeleteAll(folder.File("Logs")));
    }

    [Fact]
    public void PathsFollowLocalAppData()
    {
        var paths = HaejoPaths.ForCurrentUser(name => name == "LOCALAPPDATA" ? Path.Combine("C:", "Users", "p", "AppData", "Local") : null);
        Assert.EndsWith(Path.Combine("Local", "Haejo"), paths.ProductDirectory);
        Assert.Equal(Path.Combine(paths.ProductDirectory, "Logs"), paths.Logs);
        Assert.Equal(Path.Combine(paths.ProductDirectory, "preferences.json"), paths.Preferences);
    }
}

public class HaejoCliTests
{
    static Func<string, string?> Env(params (string Key, string Value)[] values) =>
        key => values.FirstOrDefault(v => v.Key == key).Value;

    [Fact]
    public void ExplicitExecutableMustBeAnExistingAbsolutePath()
    {
        var root = Path.GetFullPath(Path.GetTempPath());
        var exe = Path.Combine(root, "haejo.exe");
        Assert.Equal(exe, HaejoCli.Locate(Env(("HAEJO_EXECUTABLE", exe)), p => p == exe));
        Assert.Null(HaejoCli.Locate(Env(("HAEJO_EXECUTABLE", "haejo.exe"), ("PATH", root)), _ => true));
        Assert.Null(HaejoCli.Locate(Env(("HAEJO_EXECUTABLE", exe)), _ => false));
    }

    [Fact]
    public void PathSkipsRelativeFoldersThenFallsBackToUvTools()
    {
        var root = Path.GetFullPath(Path.GetTempPath());
        var onPath = Path.Combine(root, "bin", "haejo.exe");
        var relative = Path.Combine(".", "haejo.exe");
        // A relative PATH entry (the current folder) is never searched, even when it holds haejo.exe.
        Assert.Equal(onPath, HaejoCli.Locate(Env(("PATH", ".;\"" + Path.Combine(root, "bin") + "\"")), p => p == onPath || p == relative));
        var uv = Path.Combine(root, ".local", "bin", "haejo.exe");
        Assert.Equal(uv, HaejoCli.Locate(Env(("PATH", ""), ("USERPROFILE", root)), p => p == uv));
        Assert.Null(HaejoCli.Locate(Env(("PATH", root)), _ => false));
    }

    static string FakeHaejo(TempFolder folder, string output, int exit)
    {
        File.WriteAllText(folder.File("out.txt"), output);
        if (OperatingSystem.IsWindows())
        {
            var script = folder.File("haejo.cmd");
            File.WriteAllText(script, $"@echo off\r\ntype \"{folder.File("out.txt")}\"\r\nexit /b {exit}\r\n");
            return script;
        }
        var sh = folder.File("haejo");
        File.WriteAllText(sh, $"#!/bin/sh\n[ \"$1 $2\" = \"activity --json\" ] || exit 9\ncat '{folder.File("out.txt")}'\nexit {exit}\n");
        File.SetUnixFileMode(sh, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
        return sh;
    }

    [Fact]
    public async Task LoadsTheReportFromTheCommand()
    {
        using var folder = new TempFolder();
        var report = await new HaejoCli(FakeHaejo(folder, File.ReadAllText(ActivityReportTests.FixturePath()), 0)).LoadAsync(CancellationToken.None);
        Assert.Equal(3, report.Groups.Count);
    }

    [Theory]
    [InlineData("usage: haejo ...", 2, "업데이트")]
    [InlineData("{\"type\":\"activity_unavailable\"}", 1, "읽지 못했어요")]
    [InlineData("{\"type\":\"other\",\"schema\":1}", 0, "버전")]
    public async Task ExplainsFailures(string output, int exit, string expected)
    {
        using var folder = new TempFolder();
        var error = await Assert.ThrowsAsync<ActivityUnavailableException>(
            () => new HaejoCli(FakeHaejo(folder, output, exit)).LoadAsync(CancellationToken.None));
        Assert.Contains(expected, error.Message);
    }

    [Fact]
    public async Task MissingExecutableIsExplained()
    {
        using var folder = new TempFolder();
        var error = await Assert.ThrowsAsync<ActivityUnavailableException>(
            () => new HaejoCli(folder.File("nothing-here")).LoadAsync(CancellationToken.None));
        Assert.Contains("설치", error.Message);
    }
}
