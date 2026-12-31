using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

internal static class MauiUninstall
{
    private const string RegistryPath = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Odysseus";

    [STAThread]
    private static void Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);

        string installDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
        using (RegistryKey key = Registry.CurrentUser.OpenSubKey(RegistryPath))
        {
            if (key != null)
            {
                string recorded = Convert.ToString(key.GetValue("InstallLocation", installDir));
                if (!string.IsNullOrEmpty(recorded))
                {
                    installDir = recorded.TrimEnd('\\', '/');
                }
            }
        }

        DialogResult confirm = MessageBox.Show(
            "Uninstall Odysseus from:\n" + installDir + "?",
            "Uninstall Odysseus",
            MessageBoxButtons.YesNo,
            MessageBoxIcon.Question);
        if (confirm != DialogResult.Yes)
        {
            return;
        }

        string userProfile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string[] artifactDirs = new string[]
        {
            Path.Combine(userProfile, ".odysseus"),
            Path.Combine(localAppData, "OdysseusDesktop"),
            Path.Combine(localAppData, "Odysseus"),
        };
        List<string> existing = new List<string>();
        foreach (string dir in artifactDirs)
        {
            if (Directory.Exists(dir))
            {
                existing.Add(dir);
            }
        }

        bool deleteData = true;
        if (existing.Count > 0)
        {
            DialogResult wipe = MessageBox.Show(
                "Delete ALL Odysseus data and leftovers?\n\n" +
                "This permanently removes your settings, sessions, downloaded models, " +
                "the managed llama.cpp runtime, and the desktop cache:\n\n" +
                String.Join("\n", existing.ToArray()) +
                "\n\nModel files you imported from other folders are kept.\n\n" +
                "Yes deletes everything. No keeps your data. Cancel stops the uninstall.",
                "Delete Odysseus Data",
                MessageBoxButtons.YesNoCancel,
                MessageBoxIcon.Warning,
                MessageBoxDefaultButton.Button1);
            if (wipe == DialogResult.Cancel)
            {
                return;
            }
            deleteData = wipe == DialogResult.Yes;
        }

        StopRunningProcesses(installDir);

        string startMenu = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.Programs),
            "Odysseus.lnk");
        string desktop = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
            "Odysseus.lnk");
        TryDeleteFile(startMenu);
        TryDeleteFile(desktop);

        try
        {
            Registry.CurrentUser.DeleteSubKeyTree(RegistryPath, false);
        }
        catch
        {
        }

        // The setup download cache is never user data, so it goes either way.
        TryDeleteDirectory(Path.Combine(Path.GetTempPath(), "Odysseus-Setup"));

        if (deleteData)
        {
            Cursor.Current = Cursors.WaitCursor;
            try
            {
                foreach (string dir in existing)
                {
                    if (!TryDeleteDirectory(dir))
                    {
                        // A file was still locked; retry from a detached process once handles close.
                        ScheduleDirectoryRemoval(dir);
                    }
                }
            }
            finally
            {
                Cursor.Current = Cursors.Default;
            }
        }

        ScheduleDirectoryRemoval(installDir);

        MessageBox.Show(
            deleteData
                ? "Odysseus has been uninstalled and all of its data was deleted."
                : "Odysseus has been uninstalled. Your data was kept.",
            "Uninstall Odysseus",
            MessageBoxButtons.OK,
            MessageBoxIcon.Information);
    }

    private static void StopRunningProcesses(string installDir)
    {
        string prefix = installDir.TrimEnd('\\', '/') + "\\";
        string[] names = new string[] { "Odysseus", "OdysseusBackend", "llama-server" };
        int selfId = Process.GetCurrentProcess().Id;

        foreach (string name in names)
        {
            Process[] procs;
            try
            {
                procs = Process.GetProcessesByName(name);
            }
            catch
            {
                continue;
            }

            foreach (Process p in procs)
            {
                try
                {
                    if (p.Id == selfId)
                    {
                        continue;
                    }
                    string procPath = p.MainModule != null ? p.MainModule.FileName : null;
                    bool inInstallDir = procPath != null && procPath.StartsWith(prefix, StringComparison.OrdinalIgnoreCase);
                    if (inInstallDir || string.Equals(name, "llama-server", StringComparison.OrdinalIgnoreCase))
                    {
                        p.Kill();
                        p.WaitForExit(3000);
                    }
                }
                catch
                {
                }
                finally
                {
                    p.Dispose();
                }
            }
        }

        Thread.Sleep(500);
    }

    private static void TryDeleteFile(string path)
    {
        try
        {
            if (File.Exists(path))
            {
                File.Delete(path);
            }
        }
        catch
        {
        }
    }

    private static bool TryDeleteDirectory(string path)
    {
        for (int attempt = 0; attempt < 5; attempt++)
        {
            try
            {
                if (!Directory.Exists(path))
                {
                    return true;
                }
                Directory.Delete(path, true);
                return !Directory.Exists(path);
            }
            catch
            {
                Thread.Sleep(400);
            }
        }
        return !Directory.Exists(path);
    }

    private static void ScheduleDirectoryRemoval(string installDir)
    {
        try
        {
            string full = Path.GetFullPath(installDir);
            string root = Path.GetPathRoot(full);
            if (string.IsNullOrEmpty(full) || string.Equals(full, root, StringComparison.OrdinalIgnoreCase))
            {
                return;
            }

            string args = "/c ping 127.0.0.1 -n 3 > nul & rmdir /s /q \"" + full + "\"";
            ProcessStartInfo psi = new ProcessStartInfo("cmd.exe", args);
            psi.CreateNoWindow = true;
            psi.UseShellExecute = false;
            psi.WindowStyle = ProcessWindowStyle.Hidden;
            Process.Start(psi);
        }
        catch
        {
        }
    }
}
