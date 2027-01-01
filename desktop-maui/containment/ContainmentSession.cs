using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Threading;

namespace OdysseusContainment
{
    internal sealed class ContainmentSession : IDisposable
    {
        private const int ExitCodeKilled = 1;
        private const int ForegroundPollMilliseconds = 25;
        private static readonly object ActiveSync = new object();
        private static ContainmentSession _activeSession;

        private readonly RunRequest _request;
        private readonly string _isolationRoot;
        private readonly AppContainerIdentity _identity;
        private readonly AppContainerProfile _profile;
        private readonly SecurityCapabilityGrant _securityGrant;
        private readonly NativeJob _job;
        private readonly NativeChildProcess _child;
        private bool _resumed;
        private bool _disposed;
        private readonly object _disposeSync = new object();

        private ContainmentSession(
            RunRequest request,
            string isolationRoot,
            AppContainerProfile profile,
            AppContainerIdentity identity,
            SecurityCapabilityGrant securityGrant,
            NativeJob job,
            NativeChildProcess child)
        {
            _request = request;
            _isolationRoot = isolationRoot;
            _profile = profile;
            _identity = identity;
            _securityGrant = securityGrant;
            _job = job;
            _child = child;
        }

        public static ContainmentSession Start(RunRequest request)
        {
            lock (ActiveSync)
            {
                if (_activeSession != null)
                {
                    throw new InvalidOperationException(
                        "only one containment session may be active in this helper");
                }
            }

            string isolationRoot = CreateIsolationRoot(request);
            IDictionary<string, string> environment =
                BuildEnvironment(request, isolationRoot);
            AppContainerProfile profile = null;
            AppContainerIdentity identity = null;
            SecurityCapabilityGrant securityGrant = null;
            NativeJob job = null;
            NativeChildProcess child = null;
            bool completed = false;
            try
            {
                profile = AppContainerProfile.Create(request.JobName);
                identity = AppContainerIdentity.Derive(profile.Name);
                securityGrant = SecurityCapabilityGrant.Create(
                    request, identity);
                job = NativeJob.Create(request.JobName);
                child = NativeChildProcess.Start(
                    request, identity, environment, job);
                if (job.ActiveProcesses < 1)
                {
                    throw new InvalidOperationException(
                        "the target was not active in the Job Object after assignment");
                }

                ContainmentSession session = new ContainmentSession(
                    request,
                    isolationRoot,
                    profile,
                    identity,
                    securityGrant,
                    job,
                    child);
                profile = null;
                identity = null;
                securityGrant = null;
                job = null;
                child = null;
                lock (ActiveSync)
                {
                    _activeSession = session;
                }
                completed = true;
                return session;
            }
            finally
            {
                if (!completed)
                {
                    KillBestEffort(job, child);
                    DisposeBestEffort(child);
                    DisposeBestEffort(job);
                    DisposeBestEffort(securityGrant);
                    DisposeBestEffort(identity);
                    DisposeBestEffort(profile);
                    DeleteIsolationRoot(isolationRoot);
                }
            }
        }

        public int Run(Func<Stream, int, bool, string> readUtf8Line, Stream input)
        {
            Program.WriteProtocolLine(
                Console.OpenStandardOutput(),
                "ODY_READY " + _request.ReadyToken);
            string acknowledgment = readUtf8Line(input, 1024, true);
            if (acknowledgment != "ODY_ACK " + _request.ReadyToken)
            {
                _job.Terminate(ExitCodeKilled);
                throw new InvalidDataException(
                    "run: missing or incorrect ODY_ACK for the trusted launch token");
            }

            _child.Resume();
            _resumed = true;
            return ForwardAndWait();
        }

        public static ProbeResult Probe(string workspace)
        {
            string token = "p" + Guid.NewGuid().ToString("N");
            string jobName = "OdysseusContainment-Probe-" + Guid.NewGuid().ToString("N");
            string probeRoot = Path.Combine(workspace,
                ".odysseus-containment-probe-" + Guid.NewGuid().ToString("N"));
            string outsidePath = null;
            try
            {
                Directory.CreateDirectory(probeRoot);
                outsidePath = CreateOutsideProbeFile(workspace);
                string insidePath = Path.Combine(probeRoot, "inside.txt");
                File.WriteAllText(insidePath, "outside-control", Encoding.UTF8);
                string executable = Process.GetCurrentProcess().MainModule.FileName;
                string[] probeArguments =
                {
                    executable,
                    "__probe-child",
                    workspace,
                    insidePath,
                    outsidePath,
                    token
                };
                RunRequest request = new RunRequest
                {
                    Workspace = workspace,
                    Argv = probeArguments,
                    Environment = BuildProbeEnvironment(),
                    ReadyToken = token,
                    JobName = jobName,
                    WallClockSeconds = 10,
                    ReadOnlyExtra = new[] { executable },
                    WritableExtra = new string[0]
                };

                using (ContainmentSession session = Start(request))
                {
                    if (session._job.ActiveProcesses != 1)
                    {
                        throw new InvalidOperationException(
                            "probe Job Object did not contain exactly one suspended process");
                    }
                    session._child.Resume();
                    session._resumed = true;
                    string childLine = Program.ReadUtf8Line(
                        session._child.StandardOutput, Program.MaximumProtocolLineBytes, false);
                    if (childLine == null)
                    {
                        throw new InvalidDataException(
                            "the AppContainer probe child did not return a JSON receipt");
                    }
                    IDictionary<string, object> receipt =
                        Program.ParseJsonObject(childLine);
                    string receiptToken = receipt["token"] as string;
                    bool appContainer = GetBoolean(receipt, "appcontainer");
                    bool workspaceWrite = GetBoolean(receipt, "workspace_write");
                    bool outsideDenied = GetBoolean(receipt, "outside_write_denied");
                    if (receiptToken != token || !(bool)receipt["ok"])
                    {
                        string error = receipt["error"] as string;
                        throw new InvalidOperationException(
                            "functional AppContainer probe failed: " +
                            (string.IsNullOrEmpty(error) ? "receipt rejected" : error));
                    }
                    JobTerminationResult termination =
                        NativeJob.TerminateAndWait(jobName, TimeSpan.FromSeconds(5));
                    if (termination.ActiveProcesses != 0)
                    {
                        throw new InvalidOperationException(
                            "probe Job Object retained active processes");
                    }
                    session._job.Terminate(ExitCodeKilled);
                    session.WaitForProcessExit(TimeSpan.FromSeconds(2));
                    int active = session._job.WaitForEmpty(TimeSpan.FromSeconds(2));
                    bool success = appContainer &&
                        workspaceWrite &&
                        outsideDenied &&
                        active == 0;
                    return new ProbeResult
                    {
                        Ok = success,
                        Dead = active == 0,
                        ActiveProcesses = active,
                        AppContainer = appContainer,
                        Job = active == 0,
                        WorkspaceWrite = workspaceWrite,
                        OutsideWriteDenied = outsideDenied
                    };
                }
            }
            finally
            {
                DeleteFileBestEffort(outsidePath);
                DeleteIsolationRoot(probeRoot);
            }
        }

        public static void KillActiveSession()
        {
            ContainmentSession session;
            lock (ActiveSync)
            {
                session = _activeSession;
            }
            if (session != null)
            {
                session.KillBestEffort();
            }
        }

        private int ForwardAndWait()
        {
            Stream helperInput = Console.OpenStandardInput();
            Stream helperOutput = Console.OpenStandardOutput();
            Stream helperError = Console.OpenStandardError();
            Exception forwardError = null;
            Thread inputThread = StartForwardThread(
                "containment-stdin",
                delegate
                {
                    try
                    {
                        CopyStream(helperInput, _child.StandardInput);
                    }
                    catch (IOException)
                    {
                    }
                    catch (ObjectDisposedException)
                    {
                    }
                    finally
                    {
                        CloseBestEffort(_child.StandardInput);
                    }
                });
            Thread outputThread = StartForwardThread(
                "containment-stdout",
                delegate
                {
                    try
                    {
                        CopyStream(_child.StandardOutput, helperOutput);
                    }
                    catch (Exception exception)
                    {
                        forwardError = exception;
                    }
                });
            Thread errorThread = StartForwardThread(
                "containment-stderr",
                delegate
                {
                    try
                    {
                        CopyStream(_child.StandardError, helperError);
                    }
                    catch (Exception exception)
                    {
                        forwardError = exception;
                    }
                });

            int exitCode;
            DateTime deadline = _request.WallClockSeconds > 0
                ? DateTime.UtcNow.AddSeconds(_request.WallClockSeconds)
                : DateTime.MaxValue;
            bool timedOut = false;
            while (true)
            {
                if (_child.Exited)
                {
                    exitCode = _child.ExitCode;
                    if (_job.ActiveProcesses > 0)
                    {
                        _job.Terminate(exitCode);
                    }
                    if (_job.WaitForEmpty(TimeSpan.FromSeconds(5)) != 0)
                    {
                        throw new IOException(
                            "the Job Object retained active processes after the leader exited");
                    }
                    break;
                }
                if (DateTime.UtcNow >= deadline)
                {
                    timedOut = true;
                    _job.Terminate(ExitCodeKilled);
                    WaitForProcessExit(TimeSpan.FromSeconds(5));
                    _job.WaitForEmpty(TimeSpan.FromSeconds(2));
                    exitCode = ExitCodeKilled;
                    break;
                }
                Thread.Sleep(ForegroundPollMilliseconds);
            }

            CloseBestEffort(_child.StandardInput);
            JoinBestEffort(outputThread, TimeSpan.FromSeconds(2));
            JoinBestEffort(errorThread, TimeSpan.FromSeconds(2));
            JoinBestEffort(inputThread, TimeSpan.FromMilliseconds(100));
            if (forwardError != null)
            {
                throw new IOException(
                    "target output forwarding failed: " +
                    Program.SafeError(forwardError));
            }
            if (timedOut)
            {
                byte[] timeout =
                    Encoding.UTF8.GetBytes(
                        "ODY_TIMEOUT " + _request.ReadyToken + Environment.NewLine +
                        "containment helper terminated the job: wall-clock limit exceeded" +
                        Environment.NewLine);
                helperError.Write(timeout, 0, timeout.Length);
                helperError.Flush();
            }
            return exitCode;
        }

        private static Thread StartForwardThread(string name, ThreadStart action)
        {
            Thread thread = new Thread(action)
            {
                Name = name,
                IsBackground = true
            };
            thread.Start();
            return thread;
        }

        private static void CopyStream(Stream source, Stream destination)
        {
            byte[] buffer = new byte[64 * 1024];
            while (true)
            {
                int count = source.Read(buffer, 0, buffer.Length);
                if (count == 0)
                {
                    break;
                }
                destination.Write(buffer, 0, count);
                destination.Flush();
            }
        }

        private static IDictionary<string, string> BuildProbeEnvironment()
        {
            IDictionary<string, string> result =
                new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            foreach (string key in new[]
            {
                "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT",
                "PROGRAMFILES", "PROGRAMFILES(X86)", "ALLUSERSPROFILE",
                "PROGRAMDATA"
            })
            {
                string value = Environment.GetEnvironmentVariable(key);
                if (!string.IsNullOrEmpty(value))
                {
                    result[key] = value;
                }
            }
            return result;
        }

        private static IDictionary<string, string> BuildEnvironment(
            RunRequest request, string isolationRoot)
        {
            Dictionary<string, string> result =
                new Dictionary<string, string>(request.Environment,
                    StringComparer.OrdinalIgnoreCase);
            string home = Path.Combine(isolationRoot, "home");
            string temp = Path.Combine(isolationRoot, "temp");
            string cache = Path.Combine(isolationRoot, "cache");
            string config = Path.Combine(isolationRoot, "config");
            string data = Path.Combine(isolationRoot, "data");
            string runtime = Path.Combine(isolationRoot, "runtime");
            foreach (string path in new[] { home, temp, cache, config, data, runtime })
            {
                Directory.CreateDirectory(path);
            }

            SetEnvironment(result, "HOME", home);
            SetEnvironment(result, "USERPROFILE", home);
            SetEnvironment(result, "HOMEDRIVE", Path.GetPathRoot(home).TrimEnd('\\'));
            string homeRoot = Path.GetPathRoot(home);
            SetEnvironment(
                result,
                "HOMEPATH",
                homeRoot == null ? home : home.Substring(homeRoot.Length - 1));
            SetEnvironment(result, "TEMP", temp);
            SetEnvironment(result, "TMP", temp);
            SetEnvironment(result, "TMPDIR", temp);
            SetEnvironment(result, "LOCALAPPDATA", Path.Combine(data, "local"));
            SetEnvironment(result, "APPDATA", Path.Combine(data, "roaming"));
            SetEnvironment(result, "XDG_CACHE_HOME", cache);
            SetEnvironment(result, "XDG_CONFIG_HOME", config);
            SetEnvironment(result, "XDG_DATA_HOME", data);
            SetEnvironment(result, "XDG_RUNTIME_DIR", runtime);
            Directory.CreateDirectory(Path.Combine(data, "local"));
            Directory.CreateDirectory(Path.Combine(data, "roaming"));

            if (!result.ContainsKey("SYSTEMROOT"))
            {
                result["SYSTEMROOT"] = Environment.GetEnvironmentVariable("SYSTEMROOT") ??
                    Path.GetPathRoot(Environment.SystemDirectory);
            }
            if (!result.ContainsKey("WINDIR"))
            {
                result["WINDIR"] = Environment.GetEnvironmentVariable("WINDIR") ??
                    Path.GetPathRoot(Environment.SystemDirectory).TrimEnd('\\') + "\\Windows";
            }
            return result;
        }

        private static void SetEnvironment(
            IDictionary<string, string> environment, string key, string value)
        {
            if (environment.ContainsKey(key))
            {
                environment[key] = value;
            }
            else
            {
                environment.Add(key, value);
            }
        }

        private static string CreateIsolationRoot(RunRequest request)
        {
            string root = Path.Combine(
                request.Workspace,
                ".odysseus-containment",
                request.JobName);
            if (Directory.Exists(root))
            {
                throw new IOException(
                    "isolated HOME/TEMP path already exists for this trusted job name");
            }
            Directory.CreateDirectory(root);
            return root;
        }

        private static string CreateOutsideProbeFile(string workspace)
        {
            List<string> candidates = new List<string>
            {
                Path.GetTempPath(),
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                Directory.GetParent(workspace) == null
                    ? null
                    : Directory.GetParent(workspace).FullName
            };
            foreach (string directory in candidates)
            {
                if (string.IsNullOrEmpty(directory) ||
                    !Directory.Exists(directory) ||
                    Program.IsPathWithin(workspace, directory))
                {
                    continue;
                }
                string path = Path.Combine(
                    directory,
                    "OdysseusContainmentProbe-" + Guid.NewGuid().ToString("N") + ".txt");
                try
                {
                    File.WriteAllText(path, "outside-control", Encoding.UTF8);
                    return path;
                }
                catch (UnauthorizedAccessException)
                {
                }
                catch (IOException)
                {
                }
            }
            throw new IOException(
                "probe could not create a parent-writable control file outside the workspace");
        }

        private static bool GetBoolean(IDictionary<string, object> receipt, string key)
        {
            object value;
            if (!receipt.TryGetValue(key, out value) || !(value is bool))
            {
                throw new InvalidDataException(
                    "probe child returned a malformed '" + key + "' field");
            }
            return (bool)value;
        }

        private static void KillBestEffort(NativeJob job, NativeChildProcess child)
        {
            if (job != null)
            {
                try
                {
                    job.Terminate(ExitCodeKilled);
                    job.WaitForEmpty(TimeSpan.FromSeconds(2));
                }
                catch
                {
                    job.KillBestEffort();
                }
            }
            else if (child != null)
            {
                NativeMethods.TerminateProcess(child.ProcessHandle, ExitCodeKilled);
            }
        }

        private void KillBestEffort()
        {
            try
            {
                _job.Terminate(ExitCodeKilled);
            }
            catch
            {
                _job.KillBestEffort();
            }
        }

        private void WaitForProcessExit(TimeSpan timeout)
        {
            DateTime deadline = DateTime.UtcNow + timeout;
            while (!_child.Exited && DateTime.UtcNow < deadline)
            {
                Thread.Sleep(ForegroundPollMilliseconds);
            }
        }

        private static void DisposeBestEffort(IDisposable disposable)
        {
            if (disposable == null)
            {
                return;
            }
            try
            {
                disposable.Dispose();
            }
            catch
            {
            }
        }

        private static void JoinBestEffort(Thread thread, TimeSpan timeout)
        {
            if (thread != null && thread.IsAlive)
            {
                thread.Join(timeout);
            }
        }

        private static void CloseBestEffort(Stream stream)
        {
            if (stream == null)
            {
                return;
            }
            try
            {
                stream.Dispose();
            }
            catch
            {
            }
        }

        private static void DeleteFileBestEffort(string path)
        {
            if (string.IsNullOrEmpty(path))
            {
                return;
            }
            try
            {
                File.Delete(path);
            }
            catch
            {
            }
        }

        private static void DeleteIsolationRoot(string path)
        {
            if (string.IsNullOrEmpty(path))
            {
                return;
            }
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

        public void Dispose()
        {
            lock (_disposeSync)
            {
                if (_disposed)
                {
                    return;
                }
                _disposed = true;
            }

            if (_resumed || _job.ActiveProcesses == 0)
            {
                try
                {
                    if (_job.ActiveProcesses > 0)
                    {
                        _job.Terminate(ExitCodeKilled);
                    }
                }
                catch
                {
                    _job.KillBestEffort();
                }
            }
            else
            {
                _job.KillBestEffort();
            }
            try
            {
                _job.WaitForEmpty(TimeSpan.FromSeconds(2));
            }
            catch
            {
            }
            _child.Dispose();
            _job.Dispose();
            _securityGrant.Dispose();
            _identity.Dispose();
            _profile.Dispose();
            DeleteIsolationRoot(_isolationRoot);
            string parent = Path.GetDirectoryName(_isolationRoot);
            if (!string.IsNullOrEmpty(parent))
            {
                try
                {
                    Directory.Delete(parent, false);
                }
                catch
                {
                }
            }
            lock (ActiveSync)
            {
                if (ReferenceEquals(_activeSession, this))
                {
                    _activeSession = null;
                }
            }
        }
    }

    internal sealed class AppContainerProfile : IDisposable
    {
        private readonly string _name;
        private bool _disposed;
        private bool _created;

        private AppContainerProfile(string name, bool created)
        {
            _name = name;
            _created = created;
        }

        public string Name
        {
            get { return _name; }
        }

        public static AppContainerProfile Create(string name)
        {
            IntPtr sid;
            int result = NativeMethods.CreateAppContainerProfile(
                name,
                "Odysseus trusted containment",
                "Ephemeral low-privilege execution boundary",
                IntPtr.Zero,
                0,
                out sid);
            if (result < 0)
            {
                throw Marshal.GetExceptionForHR(result) ??
                    new Win32Exception(
                        Marshal.GetLastWin32Error(),
                        "CreateAppContainerProfile failed");
            }
            if (sid != IntPtr.Zero)
            {
                NativeMethods.FreeSid(sid);
            }
            return new AppContainerProfile(name, true);
        }

        public void Dispose()
        {
            if (_disposed)
            {
                return;
            }
            _disposed = true;
            if (_created)
            {
                NativeMethods.DeleteAppContainerProfile(_name);
                _created = false;
            }
        }
    }

    internal sealed class SecurityCapabilityGrant : IDisposable
    {
        private readonly SecurityIdentifier _sid;
        private readonly HashSet<string> _cleanupPaths =
            new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        private bool _disposed;

        private SecurityCapabilityGrant(SecurityIdentifier sid)
        {
            _sid = sid;
        }

        public static SecurityCapabilityGrant Create(
            RunRequest request,
            AppContainerIdentity identity)
        {
            string sidString = identity.SidString;
            SecurityIdentifier sid = new SecurityIdentifier(sidString);
            SecurityCapabilityGrant grant =
                new SecurityCapabilityGrant(sid);
            try
            {
                grant.GrantPath(
                    request.Workspace, FileSystemRights.FullControl);
                foreach (string path in request.ReadOnlyExtra)
                {
                    if (!Program.IsPathWithin(request.Workspace, path))
                    {
                        grant.GrantPath(
                            path, FileSystemRights.ReadAndExecute);
                    }
                }
                return grant;
            }
            catch
            {
                grant.Dispose();
                throw;
            }
        }

        private void GrantPath(string path, FileSystemRights rights)
        {
            if (!File.Exists(path) && !Directory.Exists(path))
            {
                throw new FileNotFoundException(
                    "containment access path does not exist", path);
            }
            if (_cleanupPaths.Contains(path))
            {
                return;
            }
            _cleanupPaths.Add(path);
            try
            {
                FileSystemSecurity security;
                bool directory =
                    (File.GetAttributes(path) & FileAttributes.Directory) != 0;
                if (directory)
                {
                    security = Directory.GetAccessControl(path);
                }
                else
                {
                    security = File.GetAccessControl(path);
                }
                InheritanceFlags inheritance = directory
                    ? InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit
                    : InheritanceFlags.None;
                FileSystemAccessRule rule = new FileSystemAccessRule(
                    _sid,
                    rights,
                    inheritance,
                    PropagationFlags.None,
                    AccessControlType.Allow);
                bool modified;
                security.ModifyAccessRule(
                    AccessControlModification.Add, rule, out modified);
                if (directory)
                {
                    SetDirectoryTreeDacl(path, security);
                }
                else
                {
                    File.SetAccessControl(path, (FileSecurity)security);
                }
            }
            catch (Exception exception)
            {
                throw new InvalidOperationException(
                    "could not grant the AppContainer SID on '" + path + "': " +
                    Program.SafeError(exception),
                    exception);
            }
        }

        public void Dispose()
        {
            if (_disposed)
            {
                return;
            }
            _disposed = true;
            foreach (string path in _cleanupPaths)
            {
                try
                {
                    FileSystemSecurity security;
                    bool directory =
                        (File.GetAttributes(path) & FileAttributes.Directory) != 0;
                    if (directory)
                    {
                        security = Directory.GetAccessControl(path);
                    }
                    else
                    {
                        security = File.GetAccessControl(path);
                    }
                    FileSystemAccessRule marker = new FileSystemAccessRule(
                        _sid,
                        FileSystemRights.FullControl,
                        InheritanceFlags.None,
                        PropagationFlags.None,
                        AccessControlType.Allow);
                    security.RemoveAccessRuleAll(marker);
                    if (directory)
                    {
                        Directory.SetAccessControl(
                            path, (DirectorySecurity)security);
                        SetDirectoryTreeDacl(path, security);
                    }
                    else
                    {
                        File.SetAccessControl(path, (FileSecurity)security);
                    }
                }
                catch
                {
                }
            }
        }

        private static void SetDirectoryTreeDacl(
            string path, FileSystemSecurity security)
        {
            RejectReparseTree(path);
            byte[] descriptor = security.GetSecurityDescriptorBinaryForm();
            GCHandle descriptorHandle =
                GCHandle.Alloc(descriptor, GCHandleType.Pinned);
            try
            {
                IntPtr dacl;
                bool present;
                bool defaulted;
                if (!NativeMethods.GetSecurityDescriptorDacl(
                    descriptorHandle.AddrOfPinnedObject(),
                    out present,
                    out dacl,
                    out defaulted))
                {
                    throw new Win32Exception(
                        Marshal.GetLastWin32Error(),
                        "GetSecurityDescriptorDacl failed for " + path);
                }
                if (!present || dacl == IntPtr.Zero)
                {
                    throw new InvalidOperationException(
                        "the containment path has no DACL: " + path);
                }
                uint error = NativeMethods.TreeSetNamedSecurityInfoW(
                    path,
                    NativeMethods.SeFileObject,
                    NativeMethods.DaclSecurityInformation,
                    IntPtr.Zero,
                    IntPtr.Zero,
                    dacl,
                    IntPtr.Zero,
                    NativeMethods.TreeSecInfoSet,
                    IntPtr.Zero,
                    NativeMethods.ProgressInvokeNever,
                    IntPtr.Zero);
                if (error != 0)
                {
                    throw new Win32Exception(
                        unchecked((int)error),
                        "TreeSetNamedSecurityInfo failed for " + path);
                }
            }
            finally
            {
                descriptorHandle.Free();
            }
        }

        private static void RejectReparseTree(string root)
        {
            Stack<string> pending = new Stack<string>();
            pending.Push(root);
            while (pending.Count > 0)
            {
                string directory = pending.Pop();
                foreach (string entry in Directory.EnumerateFileSystemEntries(directory))
                {
                    FileAttributes attributes = File.GetAttributes(entry);
                    if ((attributes & FileAttributes.ReparsePoint) != 0)
                    {
                        throw new InvalidOperationException(
                            "containment access tree contains a reparse point: " + entry);
                    }
                    if ((attributes & FileAttributes.Directory) != 0)
                    {
                        pending.Push(entry);
                    }
                }
            }
        }
    }
}
