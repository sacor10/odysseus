using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Windows.Forms;
using Microsoft.Win32;

internal sealed class Setup : Form
{
    private const string RegistryPath = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Odysseus";
    private const long FreeSpaceBufferBytes = 32L * 1024L * 1024L;
    private readonly Label heading = new Label();
    private readonly Label explanation = new Label();
    private readonly TextBox location = new TextBox();
    private readonly Button browse = new Button();
    private readonly CheckBox desktop = new CheckBox();
    private readonly CheckBox launch = new CheckBox();
    private readonly Button back = new Button();
    private readonly Button next = new Button();
    private readonly Button cancel = new Button();
    private int step;

    [STAThread]
    private static void Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new Setup());
    }

    private Setup()
    {
        Text = "Odysseus Setup";
        ClientSize = new Size(600, 350);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        heading.SetBounds(25, 20, 550, 32);
        heading.Font = new Font(Font.FontFamily, 15, FontStyle.Bold);
        explanation.SetBounds(25, 65, 545, 110);
        location.SetBounds(25, 185, 420, 26);
        browse.SetBounds(455, 183, 115, 28);
        browse.Text = "Browse...";
        browse.Click += delegate {
            using (var dialog = new FolderBrowserDialog())
            {
                dialog.Description = "Choose the Odysseus installation folder";
                dialog.SelectedPath = location.Text;
                if (dialog.ShowDialog(this) == DialogResult.OK) location.Text = dialog.SelectedPath;
            }
        };
        desktop.SetBounds(25, 225, 450, 25);
        desktop.Text = "Create a desktop shortcut";
        launch.SetBounds(25, 225, 450, 25);
        launch.Text = "Launch Odysseus";
        launch.Checked = true;
        back.SetBounds(285, 290, 90, 32);
        back.Text = "Back";
        back.Click += delegate { if (step > 0) { step--; DisplayStep(); } };
        next.SetBounds(385, 290, 90, 32);
        next.Click += Next;
        cancel.SetBounds(485, 290, 90, 32);
        cancel.Text = "Cancel";
        cancel.Click += delegate { Close(); };
        Controls.AddRange(new Control[] { heading, explanation, location, browse, desktop, launch, back, next, cancel });
        using (RegistryKey key = Registry.CurrentUser.OpenSubKey(RegistryPath))
            location.Text = key == null ? DefaultLocation() : Convert.ToString(key.GetValue("InstallLocation", DefaultLocation()));
        DisplayStep();
    }

    private static string DefaultLocation()
    {
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "Odysseus");
    }

    internal static string NormalizeDir(string path)
    {
        string full = Path.GetFullPath(path);
        string root = Path.GetPathRoot(full);
        if (!String.IsNullOrEmpty(root) && String.Equals(full, root, StringComparison.OrdinalIgnoreCase))
            return full;
        return full.TrimEnd('\\', '/');
    }

    internal static void EnsureFreeSpace(string dir, long requiredBytes)
    {
        string root = Path.GetPathRoot(NormalizeDir(dir));
        if (String.IsNullOrEmpty(root))
            throw new IOException("Cannot determine target drive for: " + dir);
        DriveInfo drive = new DriveInfo(root);
        if (drive.AvailableFreeSpace < requiredBytes)
            throw new IOException("There is not enough free disk space on " + root + " to install Odysseus.");
    }

    private static long EmbeddedResourceSize(string name)
    {
        using (Stream input = Assembly.GetExecutingAssembly().GetManifestResourceStream(name))
        {
            if (input == null) throw new IOException("Installer payload is missing: " + name);
            return input.Length;
        }
    }

    private void DisplayStep()
    {
        bool configure = step == 1;
        location.Visible = configure;
        browse.Visible = configure;
        desktop.Visible = configure;
        launch.Visible = step == 2;
        back.Enabled = configure;
        cancel.Visible = step != 2;
        if (step == 0)
        {
            heading.Text = "Welcome to Odysseus";
            explanation.Text = "Install Odysseus for this Windows user. No model or Odysseus account is required to install. " +
                "On first launch, you will choose a model and approve any downloads.\n\n" +
                "This development installer is unsigned. Review the included licenses before using the software.";
            next.Text = "Next";
        }
        else if (configure)
        {
            heading.Text = "Choose installation options";
            explanation.Text = "Select the installation folder. Reinstalling to the same folder repairs the program without deleting your data or models. " +
                "Close Odysseus before continuing.";
            next.Text = "Install";
        }
        else
        {
            heading.Text = "Installation complete";
            explanation.Text = "Open Odysseus to select and verify a model. You can pin the installed Odysseus.exe or its Start menu shortcut to the taskbar.";
            next.Text = "Finish";
        }
    }

    private void Next(object sender, EventArgs args)
    {
        if (step == 0) { step = 1; DisplayStep(); return; }
        if (step == 2)
        {
            if (launch.Checked)
            {
                try { Process.Start(Path.Combine(location.Text, "Odysseus.exe")); }
                catch (Exception ex) { MessageBox.Show(this, ex.Message, "Could not start Odysseus", MessageBoxButtons.OK, MessageBoxIcon.Error); return; }
            }
            Close();
            return;
        }
        try
        {
            string dir = NormalizeDir(location.Text);
            string programsDir = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
            string desktopDir = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
            next.Enabled = false;
            back.Enabled = false;
            cancel.Enabled = false;
            explanation.Text = "Installing Odysseus. This can take a moment...";
            Refresh();
            bool installed = InstallCore(
                dir,
                RegistryPath,
                programsDir,
                desktopDir,
                desktop.Checked,
                delegate(string app) {
                    return MessageBox.Show(this, "Replace the existing file?\n\n" + app, "Confirm replacement",
                        MessageBoxButtons.YesNo, MessageBoxIcon.Warning) == DialogResult.Yes;
                });
            if (!installed)
            {
                DisplayStep();
                return;
            }
            location.Text = dir;
            step = 2;
            DisplayStep();
        }
        catch (Exception ex)
        {
            MessageBox.Show(this, "Installation could not finish:\n\n" + ex.Message,
                "Odysseus Setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
            DisplayStep();
        }
        finally { next.Enabled = true; cancel.Enabled = true; }
    }

    internal static bool InstallCore(
        string dir,
        string registryPath,
        string programsDir,
        string desktopDir,
        bool createDesktopShortcut,
        Func<string, bool> confirmReplace)
    {
        string normalizedDir = NormalizeDir(dir);
        string existing = null;
        using (RegistryKey key = Registry.CurrentUser.OpenSubKey(registryPath))
        {
            if (key != null)
            {
                string rawExisting = Convert.ToString(key.GetValue("InstallLocation"));
                if (!String.IsNullOrWhiteSpace(rawExisting))
                    existing = NormalizeDir(rawExisting);
            }
        }
        string app = Path.Combine(normalizedDir, "Odysseus.exe");
        bool isRepair = !String.IsNullOrEmpty(existing) &&
            String.Equals(existing, normalizedDir, StringComparison.OrdinalIgnoreCase);
        if (File.Exists(app) && !isRepair && (confirmReplace == null || !confirmReplace(app)))
            return false;
        if (!String.IsNullOrEmpty(existing) && !isRepair)
            throw new IOException("Odysseus is already installed in " + existing + ". Repair that installation or uninstall it before choosing another folder.");
        if (File.Exists(Path.Combine(normalizedDir, "Uninstall.exe")) && !isRepair)
            throw new IOException("The installation folder contains an existing Uninstall.exe. Choose a different folder.");
        CheckShortcut(Path.Combine(programsDir, "Odysseus.lnk"), app);
        if (createDesktopShortcut)
            CheckShortcut(Path.Combine(desktopDir, "Odysseus.lnk"), app);
        long requiredBytes = EmbeddedResourceSize("OdysseusPayload") +
            EmbeddedResourceSize("OdysseusUninstaller") + FreeSpaceBufferBytes;
        EnsureFreeSpace(normalizedDir, requiredBytes);

        Directory.CreateDirectory(normalizedDir);
        string uninstall = Path.Combine(normalizedDir, "Uninstall.exe");
        WriteResource("OdysseusPayload", app);
        WriteResource("OdysseusUninstaller", uninstall);
        CreateShortcut(Path.Combine(programsDir, "Odysseus.lnk"), app);
        if (createDesktopShortcut)
            CreateShortcut(Path.Combine(desktopDir, "Odysseus.lnk"), app);
        using (RegistryKey key = Registry.CurrentUser.CreateSubKey(registryPath))
        {
            key.SetValue("DisplayName", "Odysseus");
            key.SetValue("Publisher", "Odysseus");
            key.SetValue("InstallLocation", normalizedDir);
            key.SetValue("DisplayIcon", app);
            key.SetValue("UninstallString", "\"" + uninstall + "\"");
            key.SetValue("NoModify", 1, RegistryValueKind.DWord);
            key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        }
        return true;
    }

    private static void WriteResource(string name, string target)
    {
        string temp = target + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            using (Stream input = Assembly.GetExecutingAssembly().GetManifestResourceStream(name))
            {
                if (input == null) throw new IOException("Installer payload is missing: " + name);
                using (FileStream output = new FileStream(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                    input.CopyTo(output);
            }
            if (File.Exists(target)) File.Replace(temp, target, null);
            else File.Move(temp, target);
        }
        finally { if (File.Exists(temp)) File.Delete(temp); }
    }

    private static void CreateShortcut(string path, string executable)
    {
        Type type = Type.GetTypeFromProgID("WScript.Shell");
        dynamic shell = Activator.CreateInstance(type);
        dynamic shortcut = shell.CreateShortcut(path);
        shortcut.TargetPath = executable;
        shortcut.WorkingDirectory = Path.GetDirectoryName(executable);
        shortcut.IconLocation = executable + ",0";
        shortcut.Save();
    }

    private static void CheckShortcut(string path, string executable)
    {
        if (!File.Exists(path)) return;
        Type type = Type.GetTypeFromProgID("WScript.Shell");
        dynamic shell = Activator.CreateInstance(type);
        dynamic shortcut = shell.CreateShortcut(path);
        string target = shortcut.TargetPath;
        if (String.IsNullOrWhiteSpace(target))
            throw new IOException("An unrelated shortcut already exists: " + path);
        string targetFull;
        try { targetFull = Path.GetFullPath(target); }
        catch (Exception) { throw new IOException("An unrelated shortcut already exists: " + path); }
        if (!String.Equals(targetFull, Path.GetFullPath(executable), StringComparison.OrdinalIgnoreCase))
            throw new IOException("An unrelated shortcut already exists: " + path);
    }
}
