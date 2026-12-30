using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Threading;
using Microsoft.Win32;

/// <summary>Identifies the app archive a given setup build installs. The hash pins the exact build.</summary>
internal sealed class PayloadInfo
{
    public string Url;
    public string FileName;
    public string Sha256;
    public long Size;
}

internal sealed class InstallTarget
{
    public string InstallDir;
    public string RegistryPath;
    public string ProgramsDir;
    public string DesktopDir;
    public bool DesktopShortcut;
    public string Version;
}

/// <summary>
/// Install logic without any UI. The app archive is deliberately not embedded in the setup exe:
/// Windows Defender scans an executable in full before it may start, which kept a 286 MB
/// self-extracting setup from showing its window for 20-30 seconds.
/// </summary>
internal static class SetupCore
{
    private const int BufferSize = 256 * 1024;
    private const int MaxStalledAttempts = 4;

    /// <summary>
    /// Returns an open, hash-verified stream over the app archive. An archive next to the setup exe
    /// is used when it matches (offline installs); otherwise it is downloaded, resuming if possible.
    /// The stream stays open so the verified bytes are the ones that get extracted.
    /// </summary>
    public static FileStream OpenVerifiedPayload(
        PayloadInfo payload, string besideDir, string cacheDir,
        Action<long> downloaded, Action verifying, CancellationToken cancel)
    {
        string beside = Path.Combine(besideDir, payload.FileName);
        if (File.Exists(beside) && new FileInfo(beside).Length == payload.Size)
        {
            FileStream local = new FileStream(beside, FileMode.Open, FileAccess.Read, FileShare.Read, BufferSize);
            try
            {
                verifying();
                if (HashMatches(local, payload.Sha256, cancel))
                {
                    return local;
                }
            }
            catch
            {
                local.Dispose();
                throw;
            }
            local.Dispose();
        }

        Directory.CreateDirectory(cacheDir);
        string partial = PartialPath(payload, cacheDir);
        FileStream file = new FileStream(partial, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None, BufferSize);
        try
        {
            if (file.Length > payload.Size)
            {
                file.SetLength(0);
            }
            EnsureFreeSpace(cacheDir, payload.Size - file.Length);

            // A leftover partial file may be damaged, so a mismatch gets one clean re-download.
            for (int pass = 0; pass < 2; pass++)
            {
                Download(payload, file, downloaded, cancel);
                verifying();
                if (HashMatches(file, payload.Sha256, cancel))
                {
                    return file;
                }
                file.SetLength(0);
            }
            throw new IOException("The download did not match the expected file, so nothing was installed. Please try again.");
        }
        catch
        {
            file.Dispose();
            throw;
        }
    }

    public static void DeleteCachedPayload(PayloadInfo payload, string cacheDir)
    {
        try
        {
            File.Delete(PartialPath(payload, cacheDir));
            Directory.Delete(cacheDir, false);
        }
        catch (IOException)
        {
        }
        catch (UnauthorizedAccessException)
        {
        }
    }

    private static string PartialPath(PayloadInfo payload, string cacheDir)
    {
        return Path.Combine(cacheDir, payload.FileName + ".part");
    }

    private static void Download(PayloadInfo payload, FileStream file, Action<long> downloaded, CancellationToken cancel)
    {
        int stalled = 0;
        while (file.Length < payload.Size)
        {
            long before = file.Length;
            Exception failure = null;
            try
            {
                DownloadRemaining(payload, file, downloaded, cancel);
            }
            catch (WebException ex)
            {
                failure = ex;
            }
            catch (IOException ex)
            {
                failure = ex;
            }
            cancel.ThrowIfCancellationRequested();

            if (file.Length >= payload.Size)
            {
                return;
            }
            WebException web = failure as WebException;
            HttpWebResponse response = web == null ? null : web.Response as HttpWebResponse;
            if (response != null && response.StatusCode == HttpStatusCode.NotFound)
            {
                throw new IOException("This setup version is no longer available. Please download the latest Odysseus-Setup.exe.");
            }

            stalled = file.Length > before ? 0 : stalled + 1;
            if (stalled >= MaxStalledAttempts)
            {
                throw new IOException(
                    "Odysseus could not be downloaded. Check your internet connection and try again; the download will resume."
                    + (failure == null ? "" : "\n(" + failure.Message + ")"));
            }
            cancel.WaitHandle.WaitOne(TimeSpan.FromSeconds(1 << stalled));
            cancel.ThrowIfCancellationRequested();
        }
    }

    private static void DownloadRemaining(PayloadInfo payload, FileStream file, Action<long> downloaded, CancellationToken cancel)
    {
        HttpWebRequest request = (HttpWebRequest)WebRequest.Create(payload.Url);
        request.UserAgent = "Odysseus-Setup";
        request.Timeout = 30000;
        request.ReadWriteTimeout = 30000;
        if (file.Length > 0)
        {
            request.AddRange(file.Length);
        }

        using (cancel.Register(request.Abort))
        using (HttpWebResponse response = (HttpWebResponse)request.GetResponse())
        using (Stream body = response.GetResponseStream())
        {
            if (response.StatusCode != HttpStatusCode.PartialContent)
            {
                file.SetLength(0);
            }
            file.Seek(0, SeekOrigin.End);

            byte[] buffer = new byte[BufferSize];
            int read;
            while ((read = body.Read(buffer, 0, buffer.Length)) > 0)
            {
                if (file.Length + read > payload.Size)
                {
                    file.SetLength(0);
                    throw new IOException("The server sent more data than expected.");
                }
                file.Write(buffer, 0, read);
                downloaded(file.Position);
            }
        }
    }

    private static bool HashMatches(FileStream file, string expected, CancellationToken cancel)
    {
        file.Flush();
        file.Position = 0;
        using (SHA256 sha = SHA256.Create())
        {
            byte[] buffer = new byte[BufferSize];
            int read;
            while ((read = file.Read(buffer, 0, buffer.Length)) > 0)
            {
                cancel.ThrowIfCancellationRequested();
                sha.TransformBlock(buffer, 0, read, null, 0);
            }
            sha.TransformFinalBlock(buffer, 0, 0);
            string actual = BitConverter.ToString(sha.Hash).Replace("-", "");
            return string.Equals(actual, expected, StringComparison.OrdinalIgnoreCase);
        }
    }

    public static void EnsureFreeSpace(string directory, long required)
    {
        string root = Path.GetPathRoot(Path.GetFullPath(directory));
        if (root.StartsWith(@"\\", StringComparison.Ordinal))
        {
            return; // DriveInfo does not support network shares.
        }
        long available = new DriveInfo(root).AvailableFreeSpace;
        if (available < required)
        {
            throw new IOException(string.Format(
                CultureInfo.CurrentCulture,
                "Not enough disk space on {0} Odysseus needs {1:n0} MB, but only {2:n0} MB is free.",
                root, required / 1048576.0, available / 1048576.0));
        }
    }

    /// <summary>Extracts the archive, creates shortcuts and registers the uninstaller.</summary>
    public static void Install(Stream payload, InstallTarget target, Action<double> extracted)
    {
        string targetDir = Path.GetFullPath(target.InstallDir).TrimEnd('\\', '/');
        string prefix = targetDir + "\\";
        long totalBytes = 0;

        payload.Position = 0;
        using (ZipArchive archive = new ZipArchive(payload, ZipArchiveMode.Read, true))
        {
            foreach (ZipArchiveEntry entry in archive.Entries)
            {
                totalBytes += entry.Length;
            }
            EnsureFreeSpace(targetDir, totalBytes);
            StopExistingProcesses(prefix);
            Directory.CreateDirectory(targetDir);

            byte[] buffer = new byte[BufferSize];
            long written = 0;
            foreach (ZipArchiveEntry entry in archive.Entries)
            {
                string destination = Path.GetFullPath(Path.Combine(prefix, entry.FullName.Replace('/', '\\')));
                if (!destination.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                {
                    throw new IOException("Blocked unsafe archive path: " + entry.FullName);
                }
                if (string.IsNullOrEmpty(entry.Name))
                {
                    Directory.CreateDirectory(destination);
                    continue;
                }

                Directory.CreateDirectory(Path.GetDirectoryName(destination));
                using (Stream input = entry.Open())
                using (FileStream output = File.Create(destination))
                {
                    int read;
                    while ((read = input.Read(buffer, 0, buffer.Length)) > 0)
                    {
                        output.Write(buffer, 0, read);
                        written += read;
                        extracted((double)written / totalBytes);
                    }
                }
                File.SetLastWriteTime(destination, entry.LastWriteTime.LocalDateTime);
            }
        }

        string exePath = Path.Combine(targetDir, "Odysseus.exe");
        string iconPath = Path.Combine(targetDir, "odysseus.ico");
        CreateShortcut(Path.Combine(target.ProgramsDir, "Odysseus.lnk"), exePath, targetDir, iconPath);
        if (target.DesktopShortcut)
        {
            CreateShortcut(Path.Combine(target.DesktopDir, "Odysseus.lnk"), exePath, targetDir, iconPath);
        }

        using (RegistryKey key = Registry.CurrentUser.CreateSubKey(target.RegistryPath))
        {
            key.SetValue("DisplayName", "Odysseus");
            key.SetValue("DisplayVersion", target.Version);
            key.SetValue("Publisher", "Odysseus");
            key.SetValue("InstallLocation", targetDir);
            key.SetValue("InstallDate", DateTime.Now.ToString("yyyyMMdd", CultureInfo.InvariantCulture));
            key.SetValue("EstimatedSize", (int)Math.Max(1L, totalBytes / 1024L), RegistryValueKind.DWord);
            key.SetValue("DisplayIcon", exePath);
            key.SetValue("UninstallString", "\"" + Path.Combine(targetDir, "Uninstall.exe") + "\"");
            key.SetValue("NoModify", 1, RegistryValueKind.DWord);
            key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        }
    }

    private static void StopExistingProcesses(string prefix)
    {
        foreach (string name in new string[] { "Odysseus", "OdysseusBackend" })
        {
            foreach (Process process in Process.GetProcessesByName(name))
            {
                try
                {
                    string path = process.MainModule.FileName;
                    if (path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                    {
                        process.Kill();
                        process.WaitForExit(3000);
                    }
                }
                catch
                {
                    // Already exited, or not ours to inspect.
                }
                finally
                {
                    process.Dispose();
                }
            }
        }
    }

    private static void CreateShortcut(string shortcutPath, string targetPath, string workingDir, string iconPath)
    {
        Type shellType = Type.GetTypeFromProgID("WScript.Shell");
        object shell = Activator.CreateInstance(shellType);
        object shortcut = null;
        try
        {
            shortcut = shellType.InvokeMember(
                "CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { shortcutPath });
            SetProperty(shortcut, "TargetPath", targetPath);
            SetProperty(shortcut, "WorkingDirectory", workingDir);
            SetProperty(shortcut, "Description", "Odysseus Desktop Workspace");
            if (File.Exists(iconPath))
            {
                SetProperty(shortcut, "IconLocation", iconPath + ",0");
            }
            shortcut.GetType().InvokeMember("Save", BindingFlags.InvokeMethod, null, shortcut, null);
        }
        finally
        {
            if (shortcut != null)
            {
                Marshal.ReleaseComObject(shortcut);
            }
            Marshal.ReleaseComObject(shell);
        }
    }

    private static void SetProperty(object target, string name, string value)
    {
        target.GetType().InvokeMember(name, BindingFlags.SetProperty, null, target, new object[] { value });
    }
}
