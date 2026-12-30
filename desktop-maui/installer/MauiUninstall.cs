using System;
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

        string userProfileData = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
            ".odysseus");
        if (Directory.Exists(userProfileData))
        {
            DialogResult removeData = MessageBox.Show(
                "Also delete your Odysseus data, settings, downloaded models, and managed runtime?\n\n" +
                userProfileData,
                "Remove Odysseus Data",
                MessageBoxButtons.YesNo,
                MessageBoxIcon.Warning,
                MessageBoxDefaultButton.Button2);
            if (removeData == DialogResult.Yes)
            {
                TryDeleteDirectory(userProfileData);
            }
        }

        string webViewData = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "OdysseusDesktop");
        if (Directory.Exists(webViewData))
        {
            DialogResult removeCache = MessageBox.Show(
                "Also delete the desktop WebView2 cache/profile?\n\n" +
                webViewData,
                "Remove Desktop Cache",
                MessageBoxButtons.YesNo,
                MessageBoxIcon.Question,
                MessageBoxDefaultButton.Button2);
            if (removeCache == DialogResult.Yes)
            {
                TryDeleteDirectory(webViewData);
            }
        }

        ScheduleDirectoryRemoval(installDir);

        MessageBox.Show(
            "Odysseus has been uninstalled.",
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

    private static void TryDeleteDirectory(string path)
    {
        try
        {
            if (Directory.Exists(path))
            {
                Directory.Delete(path, true);
            }
        }
        catch
        {
        }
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
