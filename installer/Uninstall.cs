using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;
using Microsoft.Win32;

internal static class Uninstall
{
    private const string RegistryPath = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Odysseus";

    [STAThread]
    private static void Main()
    {
        Application.EnableVisualStyles();
        string installDir = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
        string executable = Path.Combine(installDir, "Odysseus.exe");
        DialogResult dataChoice = MessageBox.Show(
            "Uninstall Odysseus?\n\nDelete your personal data and logs? " +
            "Choose No to keep them, or Cancel to stop.", "Uninstall Odysseus",
            MessageBoxButtons.YesNoCancel, MessageBoxIcon.Question);
        if (dataChoice == DialogResult.Cancel) return;

        DialogResult modelChoice = MessageBox.Show(
            "Delete downloaded models and the managed runtime? " +
            "Choose No to keep them, or Cancel to stop.\n\n" +
            "Imported model files outside the managed folders will be kept.",
            "Uninstall Odysseus", MessageBoxButtons.YesNoCancel, MessageBoxIcon.Question);
        if (modelChoice == DialogResult.Cancel) return;

        string home = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".odysseus");
        string localData = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Odysseus");
        string logs = Path.Combine(localData, "logs");
        bool deleteData = dataChoice == DialogResult.Yes;
        bool deleteModels = modelChoice == DialogResult.Yes;
        List<string> deletionPaths = GetDeletionPaths(home, logs, deleteData, deleteModels);
        if (deletionPaths.Count > 0 && MessageBox.Show(
            "Permanently delete these folders?\n\n" + String.Join("\n", deletionPaths.ToArray()) +
            "\n\nModel files outside these folders will not be deleted.",
            "Confirm data deletion", MessageBoxButtons.YesNo, MessageBoxIcon.Warning) != DialogResult.Yes) return;

        try
        {
            string programsDir = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
            string desktopDir = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
            UninstallCore(installDir, executable, home, localData, RegistryPath,
                programsDir, desktopDir, deleteData, deleteModels);
            ScheduleSelfRemoval(installDir);
            MessageBox.Show("Odysseus was uninstalled.", "Uninstall Odysseus", MessageBoxButtons.OK, MessageBoxIcon.Information);
        }
        catch (Exception ex)
        {
            MessageBox.Show("Uninstall could not finish. Close Odysseus and try again.\n\n" + ex.Message,
                "Uninstall Odysseus", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }

    internal static void UninstallCore(
        string installDir,
        string executable,
        string home,
        string localData,
        string registryPath,
        string programsDir,
        string desktopDir,
        bool deleteData,
        bool deleteModels)
    {
        string normalizedInstallDir = NormalizeDir(installDir);
        string logs = Path.Combine(localData, "logs");
        List<string> deletionPaths = GetDeletionPaths(home, logs, deleteData, deleteModels);
        foreach (string path in deletionPaths)
            EnsureNoLinks(path, path == logs ? localData : home);
        if (File.Exists(executable)) File.Delete(executable);
        foreach (string path in deletionPaths)
            if (Directory.Exists(path)) Directory.Delete(path, true);
        RemoveShortcut(Path.Combine(programsDir, "Odysseus.lnk"), executable);
        RemoveShortcut(Path.Combine(desktopDir, "Odysseus.lnk"), executable);
        using (RegistryKey key = Registry.CurrentUser.OpenSubKey(registryPath))
        {
            string registered = key == null ? null : Convert.ToString(key.GetValue("InstallLocation"));
            if (!String.IsNullOrWhiteSpace(registered) &&
                String.Equals(NormalizeDir(registered), normalizedInstallDir, StringComparison.OrdinalIgnoreCase))
                Registry.CurrentUser.DeleteSubKeyTree(registryPath, false);
        }
    }

    private static string NormalizeDir(string path)
    {
        string full = Path.GetFullPath(path);
        string root = Path.GetPathRoot(full);
        if (!String.IsNullOrEmpty(root) && String.Equals(full, root, StringComparison.OrdinalIgnoreCase))
            return full;
        return full.TrimEnd('\\', '/');
    }

    internal static List<string> GetDeletionPaths(string home, string logs, bool deleteData, bool deleteModels)
    {
        var paths = new List<string>();
        if (deleteData)
        {
            paths.Add(Path.Combine(home, "data"));
            paths.Add(logs);
        }
        if (deleteModels)
        {
            paths.Add(Path.Combine(home, "models"));
            paths.Add(Path.Combine(home, "runtime"));
        }
        return paths;
    }

    private static void EnsureNoLinks(string path, string home)
    {
        if (!Directory.Exists(path)) return;
        if (Directory.Exists(home) && (File.GetAttributes(home) & FileAttributes.ReparsePoint) != 0)
            throw new IOException("The Odysseus data folder is a link. Remove it manually if desired.");
        var pending = new Stack<string>();
        pending.Push(path);
        while (pending.Count > 0)
        {
            string item = pending.Pop();
            FileAttributes attributes = File.GetAttributes(item);
            if ((attributes & FileAttributes.ReparsePoint) != 0)
                throw new IOException("Data contains a link; remove data manually instead: " + item);
            if ((attributes & FileAttributes.Directory) != 0)
                foreach (string child in Directory.EnumerateFileSystemEntries(item)) pending.Push(child);
        }
    }

    private static void RemoveShortcut(string path, string executable)
    {
        if (!File.Exists(path)) return;
        Type type = Type.GetTypeFromProgID("WScript.Shell");
        dynamic shell = Activator.CreateInstance(type);
        dynamic shortcut = shell.CreateShortcut(path);
        string target = shortcut.TargetPath;
        if (String.IsNullOrWhiteSpace(target)) return;
        string targetFull;
        try { targetFull = Path.GetFullPath(target); }
        catch (Exception) { return; }
        if (String.Equals(targetFull, Path.GetFullPath(executable), StringComparison.OrdinalIgnoreCase))
            File.Delete(path);
    }

    private static void ScheduleSelfRemoval(string installDir)
    {
        string exe = Assembly.GetExecutingAssembly().Location;
        string script = "Start-Sleep -Seconds 2; Remove-Item -LiteralPath '" + exe.Replace("'", "''") +
            "' -Force; Remove-Item -LiteralPath '" + installDir.Replace("'", "''") +
            "' -ErrorAction SilentlyContinue";
        string encoded = Convert.ToBase64String(Encoding.Unicode.GetBytes(script));
        Process.Start(new ProcessStartInfo {
            FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), @"WindowsPowerShell\v1.0\powershell.exe"),
            Arguments = "-NoProfile -NonInteractive -WindowStyle Hidden -EncodedCommand " + encoded,
            UseShellExecute = false, CreateNoWindow = true,
        });
    }
}
