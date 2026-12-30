using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Win32;

internal sealed class MauiSetup : Form
{
    private const string RegistryPath = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Odysseus";
    private const string AppDisplayName = "Odysseus";
    private const string AppVersion = "1.0.3";

    private readonly Label heading = new Label();
    private readonly Label explanation = new Label();
    private readonly TextBox location = new TextBox();
    private readonly Button browse = new Button();
    private readonly CheckBox desktopShortcut = new CheckBox();
    private readonly ProgressBar progressBar = new ProgressBar();
    private readonly Label progressLabel = new Label();
    private readonly CheckBox launchAfter = new CheckBox();
    private readonly Button back = new Button();
    private readonly Button next = new Button();
    private readonly Button cancel = new Button();

    private int step;
    private bool installing;
    private string installedExePath = string.Empty;

    [STAThread]
    private static void Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new MauiSetup());
    }

    private MauiSetup()
    {
        Text = "Odysseus Setup";
        ClientSize = new Size(580, 340);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.FromArgb(20, 22, 29);
        ForeColor = Color.FromArgb(230, 232, 239);

        try
        {
            Icon exeIcon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location);
            if (exeIcon != null)
            {
                Icon = exeIcon;
            }
        }
        catch
        {
        }

        heading.SetBounds(28, 22, 524, 34);
        heading.Font = new Font("Segoe UI", 16, FontStyle.Bold);
        heading.ForeColor = Color.FromArgb(224, 108, 117);

        explanation.SetBounds(28, 68, 524, 96);
        explanation.Font = new Font("Segoe UI", 9.5f, FontStyle.Regular);
        explanation.ForeColor = Color.FromArgb(214, 218, 230);

        location.SetBounds(28, 178, 412, 26);
        location.Font = new Font("Segoe UI", 9.5f, FontStyle.Regular);
        location.BackColor = Color.FromArgb(30, 33, 44);
        location.ForeColor = Color.FromArgb(230, 232, 239);

        browse.SetBounds(450, 176, 102, 28);
        browse.Text = "Browse...";
        browse.FlatStyle = FlatStyle.Flat;
        browse.BackColor = Color.FromArgb(38, 42, 56);
        browse.ForeColor = Color.FromArgb(230, 232, 239);
        browse.Click += delegate
        {
            using (FolderBrowserDialog dialog = new FolderBrowserDialog())
            {
                dialog.Description = "Choose the Odysseus installation folder";
                dialog.SelectedPath = location.Text;
                if (dialog.ShowDialog(this) == DialogResult.OK)
                {
                    location.Text = dialog.SelectedPath;
                }
            }
        };

        desktopShortcut.SetBounds(28, 218, 400, 26);
        desktopShortcut.Text = "Create a desktop shortcut";
        desktopShortcut.Font = new Font("Segoe UI", 9.5f, FontStyle.Regular);
        desktopShortcut.Checked = true;

        progressBar.SetBounds(28, 182, 524, 24);
        progressBar.Minimum = 0;
        progressBar.Maximum = 100;

        progressLabel.SetBounds(28, 214, 524, 24);
        progressLabel.Font = new Font("Segoe UI", 9f, FontStyle.Regular);
        progressLabel.ForeColor = Color.FromArgb(154, 161, 178);

        launchAfter.SetBounds(28, 210, 400, 26);
        launchAfter.Text = "Launch Odysseus";
        launchAfter.Font = new Font("Segoe UI", 9.5f, FontStyle.Regular);
        launchAfter.Checked = true;

        back.SetBounds(268, 286, 88, 32);
        back.Text = "Back";
        back.FlatStyle = FlatStyle.Flat;
        back.BackColor = Color.FromArgb(38, 42, 56);
        back.ForeColor = Color.FromArgb(230, 232, 239);
        back.Click += delegate
        {
            if (!installing && step > 0)
            {
                step--;
                DisplayStep();
            }
        };

        next.SetBounds(366, 286, 92, 32);
        next.FlatStyle = FlatStyle.Flat;
        next.BackColor = Color.FromArgb(224, 108, 117);
        next.ForeColor = Color.White;
        next.Font = new Font("Segoe UI", 9.5f, FontStyle.Bold);
        next.Click += OnNextClicked;

        cancel.SetBounds(468, 286, 84, 32);
        cancel.Text = "Cancel";
        cancel.FlatStyle = FlatStyle.Flat;
        cancel.BackColor = Color.FromArgb(38, 42, 56);
        cancel.ForeColor = Color.FromArgb(230, 232, 239);
        cancel.Click += delegate { if (!installing) Close(); };

        Controls.AddRange(new Control[]
        {
            heading, explanation, location, browse, desktopShortcut,
            progressBar, progressLabel, launchAfter, back, next, cancel
        });

        using (RegistryKey key = Registry.CurrentUser.OpenSubKey(RegistryPath))
        {
            string fallback = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Programs",
                "Odysseus");
            location.Text = key == null ? fallback : Convert.ToString(key.GetValue("InstallLocation", fallback));
        }

        DisplayStep();
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (installing)
        {
            e.Cancel = true;
            return;
        }
        base.OnFormClosing(e);
    }

    private void DisplayStep()
    {
        location.Visible = (step == 1);
        browse.Visible = (step == 1);
        desktopShortcut.Visible = (step == 1);
        progressBar.Visible = (step == 2);
        progressLabel.Visible = (step == 2);
        launchAfter.Visible = (step == 3);

        back.Enabled = (step == 1) && !installing;
        cancel.Visible = (step != 3);
        cancel.Enabled = !installing;
        next.Enabled = !installing;

        if (step == 0)
        {
            heading.Text = "Welcome to Odysseus";
            explanation.Text =
                "Install the native Windows desktop app for Odysseus. No Python or .NET runtime required.\n\n" +
                "The bundled backend starts automatically when you open Odysseus and stops cleanly when you close the window.\n\n" +
                "This installer is unsigned; Windows SmartScreen may show a prompt on first launch.";
            next.Text = "Next";
        }
        else if (step == 1)
        {
            heading.Text = "Choose install location";
            explanation.Text =
                "Odysseus will be installed for the current Windows user into the folder below. " +
                "A Start Menu shortcut will be created so you can launch or pin it to your taskbar.";
            next.Text = "Install";
        }
        else if (step == 2)
        {
            heading.Text = "Installing Odysseus...";
            explanation.Text = "Please wait while Odysseus files are extracted to your computer.";
            next.Text = "Install";
        }
        else
        {
            heading.Text = "Installation complete";
            explanation.Text =
                "Odysseus has been installed successfully!\n\n" +
                "You can find Odysseus in your Start Menu and right-click its icon to pin it to your taskbar.";
            next.Text = "Finish";
        }
    }

    private async void OnNextClicked(object sender, EventArgs e)
    {
        if (step == 0)
        {
            step = 1;
            DisplayStep();
            return;
        }

        if (step == 1)
        {
            string targetDir;
            try
            {
                targetDir = Path.GetFullPath(location.Text.Trim());
                if (string.IsNullOrEmpty(targetDir))
                {
                    throw new IOException("Please choose a valid installation folder.");
                }
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, ex.Message, "Odysseus Setup", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }

            bool makeDesktopShortcut = desktopShortcut.Checked;
            installing = true;
            step = 2;
            DisplayStep();

            try
            {
                await Task.Run(delegate { InstallPayload(targetDir, makeDesktopShortcut); });
                installedExePath = Path.Combine(targetDir, "Odysseus.exe");
                installing = false;
                step = 3;
                DisplayStep();
            }
            catch (Exception ex)
            {
                installing = false;
                step = 1;
                DisplayStep();
                MessageBox.Show(
                    this,
                    "Installation failed:\n\n" + ex.Message,
                    "Odysseus Setup",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error);
            }
            return;
        }

        if (step == 3)
        {
            if (launchAfter.Checked && !string.IsNullOrEmpty(installedExePath) && File.Exists(installedExePath))
            {
                try
                {
                    ProcessStartInfo psi = new ProcessStartInfo(installedExePath);
                    psi.WorkingDirectory = Path.GetDirectoryName(installedExePath);
                    psi.UseShellExecute = true;
                    Process.Start(psi);
                }
                catch
                {
                }
            }
            Close();
        }
    }

    private void ReportProgress(int percent, string message)
    {
        if (InvokeRequired)
        {
            BeginInvoke(new Action(delegate { ReportProgress(percent, message); }));
            return;
        }
        int clamped = Math.Max(0, Math.Min(100, percent));
        progressBar.Value = clamped;
        progressLabel.Text = message;
    }

    private void InstallPayload(string targetDir, bool makeDesktopShortcut)
    {
        ReportProgress(2, "Stopping any running Odysseus instances...");
        StopExistingProcesses(targetDir);

        Directory.CreateDirectory(targetDir);
        string fullTargetRoot = Path.GetFullPath(targetDir).TrimEnd('\\', '/') + "\\";
        string selfPath = Assembly.GetExecutingAssembly().Location;

        long totalBytes = 0;
        using (FileStream fs = new FileStream(selfPath, FileMode.Open, FileAccess.Read, FileShare.Read))
        using (ZipArchive archive = new ZipArchive(fs, ZipArchiveMode.Read))
        {
            int total = Math.Max(1, archive.Entries.Count);
            int index = 0;

            foreach (ZipArchiveEntry entry in archive.Entries)
            {
                index++;
                string relativeName = entry.FullName.Replace('/', '\\');
                string destinationPath = Path.GetFullPath(Path.Combine(targetDir, relativeName));

                if (!destinationPath.StartsWith(fullTargetRoot, StringComparison.OrdinalIgnoreCase))
                {
                    throw new IOException("Blocked unsafe archive path: " + entry.FullName);
                }

                if (string.IsNullOrEmpty(entry.Name))
                {
                    Directory.CreateDirectory(destinationPath);
                    continue;
                }

                string parentDir = Path.GetDirectoryName(destinationPath);
                if (!string.IsNullOrEmpty(parentDir))
                {
                    Directory.CreateDirectory(parentDir);
                }

                entry.ExtractToFile(destinationPath, true);
                totalBytes += entry.Length;

                if (index == total || index % 5 == 0)
                {
                    int pct = 5 + (int)((index * 85L) / total);
                    ReportProgress(pct, "Extracting " + entry.Name + " (" + index + "/" + total + ")...");
                }
            }
        }

        ReportProgress(93, "Creating shortcuts...");
        string exePath = Path.Combine(targetDir, "Odysseus.exe");
        string iconPath = Path.Combine(targetDir, "odysseus.ico");
        string uninstallPath = Path.Combine(targetDir, "Uninstall.exe");

        string startMenuPath = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.Programs),
            "Odysseus.lnk");
        CreateShortcut(startMenuPath, exePath, targetDir, iconPath, "Odysseus Desktop Workspace");

        if (makeDesktopShortcut)
        {
            string desktopPath = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
                "Odysseus.lnk");
            CreateShortcut(desktopPath, exePath, targetDir, iconPath, "Odysseus Desktop Workspace");
        }

        ReportProgress(97, "Registering application...");
        using (RegistryKey key = Registry.CurrentUser.CreateSubKey(RegistryPath))
        {
            key.SetValue("DisplayName", AppDisplayName);
            key.SetValue("DisplayVersion", AppVersion);
            key.SetValue("Publisher", "Odysseus");
            key.SetValue("InstallLocation", targetDir);
            key.SetValue("InstallDate", DateTime.Now.ToString("yyyyMMdd"));
            key.SetValue("EstimatedSize", (int)Math.Max(1L, totalBytes / 1024L), RegistryValueKind.DWord);
            key.SetValue("DisplayIcon", exePath);
            key.SetValue("UninstallString", "\"" + uninstallPath + "\"");
            key.SetValue("NoModify", 1, RegistryValueKind.DWord);
            key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        }

        ReportProgress(100, "Done!");
    }

    private static void StopExistingProcesses(string targetDir)
    {
        string prefix = Path.GetFullPath(targetDir).TrimEnd('\\', '/') + "\\";
        string[] names = new string[] { "Odysseus", "OdysseusBackend" };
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
                    string procPath = p.MainModule != null ? p.MainModule.FileName : null;
                    if (procPath != null && procPath.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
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
    }

    private static void CreateShortcut(string shortcutPath, string targetPath, string workingDir, string iconPath, string description)
    {
        Type shellType = Type.GetTypeFromProgID("WScript.Shell");
        object shell = Activator.CreateInstance(shellType);
        object shortcut = shellType.InvokeMember(
            "CreateShortcut",
            BindingFlags.InvokeMethod,
            null,
            shell,
            new object[] { shortcutPath });
        try
        {
            Type shortcutType = shortcut.GetType();
            shortcutType.InvokeMember("TargetPath", BindingFlags.SetProperty, null, shortcut, new object[] { targetPath });
            shortcutType.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, shortcut, new object[] { workingDir });
            shortcutType.InvokeMember("Description", BindingFlags.SetProperty, null, shortcut, new object[] { description });
            if (File.Exists(iconPath))
            {
                shortcutType.InvokeMember("IconLocation", BindingFlags.SetProperty, null, shortcut, new object[] { iconPath + ",0" });
            }
            shortcutType.InvokeMember("Save", BindingFlags.InvokeMethod, null, shortcut, null);
        }
        finally
        {
            Marshal.ReleaseComObject(shortcut);
            Marshal.ReleaseComObject(shell);
        }
    }
}
