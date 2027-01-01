using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using Microsoft.Win32.SafeHandles;

namespace OdysseusContainment
{
    internal sealed class NativeJob : IDisposable
    {
        private const uint JobObjectAssignProcess = 0x00000001;
        private const uint JobObjectSetAttributes = 0x00000002;
        private const uint JobObjectQuery = 0x00000004;
        private const uint JobObjectTerminate = 0x00000008;
        private const int JobObjectExtendedLimitInformation = 9;
        private const uint BreakawayOk = 0x00000800;
        private const uint SilentBreakawayOk = 0x00001000;
        private const uint KillOnJobClose = 0x00002000;
        private const int ErrorAlreadyExists = 183;
        private IntPtr _handle;
        private bool _disposed;
        private readonly object _sync = new object();

        private NativeJob(IntPtr handle)
        {
            _handle = handle;
            Configure();
        }

        public static NativeJob Create(string name)
        {
            Program.ValidateJobName(name);
            NativeMethods.SetLastError(0);
            IntPtr handle = NativeMethods.CreateJobObjectW(IntPtr.Zero, name);
            int error = Marshal.GetLastWin32Error();
            if (handle == IntPtr.Zero)
            {
                throw new Win32Exception(error, "CreateJobObject failed");
            }
            if (error == ErrorAlreadyExists)
            {
                NativeMethods.CloseHandle(handle);
                throw new InvalidOperationException(
                    "a named job object already exists for " + name);
            }

            try
            {
                return new NativeJob(handle);
            }
            catch
            {
                NativeMethods.CloseHandle(handle);
                throw;
            }
        }

        private void Configure()
        {
            NativeMethods.JobObjectExtendedLimitInformation information =
                new NativeMethods.JobObjectExtendedLimitInformation();
            information.Basic.LimitFlags = KillOnJobClose;
            uint size = (uint)Marshal.SizeOf(typeof(
                NativeMethods.JobObjectExtendedLimitInformation));
            if (!NativeMethods.SetInformationJobObject(
                _handle, JobObjectExtendedLimitInformation, ref information, size))
            {
                throw new Win32Exception(
                    Marshal.GetLastWin32Error(),
                    "SetInformationJobObject(KILL_ON_JOB_CLOSE) failed");
            }
            uint returned;
            NativeMethods.JobObjectExtendedLimitInformation configured;
            if (!NativeMethods.QueryInformationJobObjectExtended(
                _handle,
                JobObjectExtendedLimitInformation,
                out configured,
                size,
                out returned) ||
                (configured.Basic.LimitFlags & KillOnJobClose) == 0 ||
                (configured.Basic.LimitFlags &
                    (BreakawayOk | SilentBreakawayOk)) != 0)
            {
                throw new Win32Exception(
                    Marshal.GetLastWin32Error(),
                    "the Job Object is missing KILL_ON_JOB_CLOSE or permits breakaway");
            }
        }

        public void Assign(IntPtr processHandle)
        {
            if (!NativeMethods.AssignProcessToJobObject(_handle, processHandle))
            {
                throw new Win32Exception(
                    Marshal.GetLastWin32Error(), "AssignProcessToJobObject failed");
            }
            bool inJob = false;
            if (!NativeMethods.IsProcessInJob(
                processHandle, _handle, out inJob) || !inJob)
            {
                throw new InvalidOperationException(
                    "the suspended target was not assigned to the named Job Object");
            }
        }

        public int ActiveProcesses
        {
            get
            {
                NativeMethods.JobObjectBasicAccountingInformation information;
                uint returned;
                if (!NativeMethods.QueryInformationJobObject(
                    _handle,
                    NativeMethods.JobObjectBasicAccountingInformationType,
                    out information,
                    (uint)Marshal.SizeOf(
                        typeof(NativeMethods.JobObjectBasicAccountingInformation)),
                    out returned))
                {
                    throw new Win32Exception(
                        Marshal.GetLastWin32Error(),
                        "QueryInformationJobObject failed");
                }
                return checked((int)information.ActiveProcesses);
            }
        }

        public void Terminate(int exitCode)
        {
            lock (_sync)
            {
                if (_handle != IntPtr.Zero &&
                    !NativeMethods.TerminateJobObject(
                        _handle, unchecked((uint)exitCode)))
                {
                    throw new Win32Exception(
                        Marshal.GetLastWin32Error(), "TerminateJobObject failed");
                }
            }
        }

        public void KillBestEffort()
        {
            lock (_sync)
            {
                if (_handle != IntPtr.Zero)
                {
                    NativeMethods.TerminateJobObject(_handle, 1);
                }
            }
        }

        public int WaitForEmpty(TimeSpan timeout)
        {
            DateTime deadline = DateTime.UtcNow + timeout;
            int count;
            do
            {
                count = ActiveProcesses;
                if (count == 0)
                {
                    return 0;
                }
                if (DateTime.UtcNow >= deadline)
                {
                    return count;
                }
                Thread.Sleep(25);
            }
            while (true);
        }

        public static JobTerminationResult TerminateAndWait(
            string name, TimeSpan timeout)
        {
            Program.ValidateJobName(name);
            uint access = JobObjectQuery | JobObjectTerminate;
            IntPtr handle = NativeMethods.OpenJobObjectW(access, false, name);
            if (handle == IntPtr.Zero)
            {
                throw new Win32Exception(
                    Marshal.GetLastWin32Error(),
                    "the trusted named Job Object was not found or could not be opened");
            }

            try
            {
                if (!NativeMethods.TerminateJobObject(handle, 1))
                {
                    throw new Win32Exception(
                        Marshal.GetLastWin32Error(), "TerminateJobObject failed");
                }
                DateTime deadline = DateTime.UtcNow + timeout;
                int active;
                do
                {
                    active = QueryActiveProcesses(handle);
                    if (active == 0)
                    {
                        return new JobTerminationResult(0);
                    }
                    if (DateTime.UtcNow >= deadline)
                    {
                        return new JobTerminationResult(active);
                    }
                    Thread.Sleep(25);
                }
                while (true);
            }
            finally
            {
                NativeMethods.CloseHandle(handle);
            }
        }

        private static int QueryActiveProcesses(IntPtr handle)
        {
            NativeMethods.JobObjectBasicAccountingInformation information;
            uint returned;
            if (!NativeMethods.QueryInformationJobObject(
                handle,
                NativeMethods.JobObjectBasicAccountingInformationType,
                out information,
                (uint)Marshal.SizeOf(
                    typeof(NativeMethods.JobObjectBasicAccountingInformation)),
                out returned))
            {
                throw new Win32Exception(
                    Marshal.GetLastWin32Error(),
                    "QueryInformationJobObject failed while verifying termination");
            }
            return checked((int)information.ActiveProcesses);
        }

        public void Dispose()
        {
            if (_disposed)
            {
                return;
            }
            _disposed = true;
            lock (_sync)
            {
                if (_handle != IntPtr.Zero)
                {
                    NativeMethods.CloseHandle(_handle);
                    _handle = IntPtr.Zero;
                }
            }
        }
    }

    internal sealed class JobTerminationResult
    {
        public JobTerminationResult(int activeProcesses)
        {
            ActiveProcesses = activeProcesses;
        }

        public int ActiveProcesses;
    }

    internal sealed class AppContainerIdentity : IDisposable
    {
        private IntPtr _sid;

        private AppContainerIdentity(IntPtr sid)
        {
            _sid = sid;
        }

        public static AppContainerIdentity Derive(string name)
        {
            IntPtr sid;
            int result = NativeMethods.DeriveAppContainerSidFromAppContainerName(
                name, out sid);
            if (result < 0 || sid == IntPtr.Zero)
            {
                throw Marshal.GetExceptionForHR(result) ??
                    new Win32Exception(
                        Marshal.GetLastWin32Error(),
                        "DeriveAppContainerSidFromAppContainerName failed");
            }
            return new AppContainerIdentity(sid);
        }

        public IntPtr Sid
        {
            get { return _sid; }
        }

        public string SidString
        {
            get
            {
                IntPtr text = IntPtr.Zero;
                try
                {
                    if (!NativeMethods.ConvertSidToStringSidW(_sid, out text))
                    {
                        throw new Win32Exception(
                            Marshal.GetLastWin32Error(),
                            "ConvertSidToStringSidW failed");
                    }
                    return Marshal.PtrToStringUni(text);
                }
                finally
                {
                    if (text != IntPtr.Zero)
                    {
                        NativeMethods.LocalFree(text);
                    }
                }
            }
        }

        public void Dispose()
        {
            if (_sid != IntPtr.Zero)
            {
                NativeMethods.FreeSid(_sid);
                _sid = IntPtr.Zero;
            }
        }
    }

    internal sealed class NativeChildProcess : IDisposable
    {
        private readonly object _sync = new object();
        private IntPtr _processHandle;
        private IntPtr _threadHandle;
        private Stream _standardInput;
        private Stream _standardOutput;
        private Stream _standardError;
        private bool _disposed;

        public Stream StandardInput
        {
            get { return _standardInput; }
        }

        public Stream StandardOutput
        {
            get { return _standardOutput; }
        }

        public Stream StandardError
        {
            get { return _standardError; }
        }

        public IntPtr ProcessHandle
        {
            get { return _processHandle; }
        }

        private NativeChildProcess(
            IntPtr processHandle,
            IntPtr threadHandle,
            Stream standardInput,
            Stream standardOutput,
            Stream standardError)
        {
            _processHandle = processHandle;
            _threadHandle = threadHandle;
            _standardInput = standardInput;
            _standardOutput = standardOutput;
            _standardError = standardError;
        }

        public static NativeChildProcess Start(
            RunRequest request,
            AppContainerIdentity identity,
            IDictionary<string, string> environment,
            NativeJob job)
        {
            string[] argv = request.Argv;
            NativeMethods.PipeHandles stdin = new NativeMethods.PipeHandles();
            NativeMethods.PipeHandles stdout = new NativeMethods.PipeHandles();
            NativeMethods.PipeHandles stderr = new NativeMethods.PipeHandles();
            IntPtr commandLine = IntPtr.Zero;
            IntPtr attributeList = IntPtr.Zero;
            IntPtr handleList = IntPtr.Zero;
            IntPtr capabilitiesMemory = IntPtr.Zero;
            GCHandle environmentHandle = default(GCHandle);
            bool environmentPinned = false;
            UIntPtr attributeSize = UIntPtr.Zero;
            NativeMethods.ProcessInformation processInformation =
                new NativeMethods.ProcessInformation();
            bool processCreated = false;
            bool processTransferred = false;
            Stream targetInput = null;
            Stream targetOutput = null;
            Stream targetError = null;

            try
            {
                stdin = CreatePipe();
                stdout = CreatePipe();
                stderr = CreatePipe();
                SetInheritable(stdin.Read, true);
                SetInheritable(stdin.Write, false);
                SetInheritable(stdout.Read, false);
                SetInheritable(stdout.Write, true);
                SetInheritable(stderr.Read, false);
                SetInheritable(stderr.Write, true);

                IntPtr[] inheritedHandles =
                {
                    stdin.Read,
                    stdout.Write,
                    stderr.Write
                };
                handleList = Marshal.AllocHGlobal(
                    inheritedHandles.Length * IntPtr.Size);
                for (int index = 0; index < inheritedHandles.Length; index++)
                {
                    Marshal.WriteIntPtr(
                        handleList, index * IntPtr.Size, inheritedHandles[index]);
                }

                if (NativeMethods.InitializeProcThreadAttributeList(
                    IntPtr.Zero, 2, 0, ref attributeSize) ||
                    Marshal.GetLastWin32Error() != NativeMethods.ErrorInsufficientBuffer)
                {
                    throw new Win32Exception(
                        Marshal.GetLastWin32Error(),
                        "InitializeProcThreadAttributeList(size) failed");
                }
                attributeList = Marshal.AllocHGlobal(
                    checked((int)attributeSize.ToUInt64()));
                if (!NativeMethods.InitializeProcThreadAttributeList(
                    attributeList, 2, 0, ref attributeSize))
                {
                    throw new Win32Exception(
                        Marshal.GetLastWin32Error(),
                        "InitializeProcThreadAttributeList failed");
                }

                NativeMethods.SecurityCapabilities capabilities =
                    new NativeMethods.SecurityCapabilities
                    {
                        AppContainerSid = identity.Sid
                    };
                capabilitiesMemory = Marshal.AllocHGlobal(
                    Marshal.SizeOf(typeof(NativeMethods.SecurityCapabilities)));
                Marshal.StructureToPtr(capabilities, capabilitiesMemory, false);
                if (!NativeMethods.UpdateProcThreadAttribute(
                    attributeList,
                    0,
                    NativeMethods.ProcThreadAttributeSecurityCapabilities,
                    capabilitiesMemory,
                    (UIntPtr)Marshal.SizeOf(
                        typeof(NativeMethods.SecurityCapabilities)),
                    IntPtr.Zero,
                    IntPtr.Zero))
                {
                    throw new Win32Exception(
                        Marshal.GetLastWin32Error(),
                        "UpdateProcThreadAttribute(AppContainer) failed");
                }
                if (!NativeMethods.UpdateProcThreadAttribute(
                    attributeList,
                    0,
                    NativeMethods.ProcThreadAttributeHandleList,
                    handleList,
                    (UIntPtr)(inheritedHandles.Length * IntPtr.Size),
                    IntPtr.Zero,
                    IntPtr.Zero))
                {
                    throw new Win32Exception(
                        Marshal.GetLastWin32Error(),
                        "UpdateProcThreadAttribute(handle list) failed");
                }

                char[] environmentBlock = BuildEnvironmentBlock(environment);
                environmentHandle = GCHandle.Alloc(environmentBlock, GCHandleType.Pinned);
                environmentPinned = true;
                commandLine = Marshal.StringToHGlobalUni(BuildCommandLine(argv));

                NativeMethods.StartupInfo startup =
                    new NativeMethods.StartupInfo
                    {
                        cb = (uint)Marshal.SizeOf(
                            typeof(NativeMethods.StartupInfoEx)),
                        dwFlags = NativeMethods.StartfUseStdHandles,
                        hStdInput = stdin.Read,
                        hStdOutput = stdout.Write,
                        hStdError = stderr.Write
                    };
                NativeMethods.StartupInfoEx startupEx =
                    new NativeMethods.StartupInfoEx
                    {
                        StartupInfo = startup,
                        AttributeList = attributeList
                    };
                uint flags = NativeMethods.CreateUnicodeEnvironment |
                    NativeMethods.ExtendedStartupInfoPresent |
                    NativeMethods.CreateSuspended |
                    NativeMethods.CreateNoWindow;
                if (!NativeMethods.CreateProcessW(
                    null,
                    commandLine,
                    IntPtr.Zero,
                    IntPtr.Zero,
                    true,
                    flags,
                    environmentHandle.AddrOfPinnedObject(),
                    request.Workspace,
                    ref startupEx,
                    out processInformation))
                {
                    throw new Win32Exception(
                        Marshal.GetLastWin32Error(),
                        "CreateProcessW(AppContainer, suspended) failed");
                }
                processCreated = true;

                bool setupSucceeded = false;
                try
                {
                    if (!NativeMethods.IsProcessAppContainer(processInformation.hProcess))
                    {
                        throw new InvalidOperationException(
                            "the suspended target does not have an AppContainer token");
                    }
                    job.Assign(processInformation.hProcess);
                    setupSucceeded = true;
                }
                finally
                {
                    if (!setupSucceeded)
                    {
                        NativeMethods.TerminateProcess(processInformation.hProcess, 1);
                        NativeMethods.WaitForSingleObject(
                            processInformation.hProcess, NativeMethods.Infinite);
                    }
                }

                CloseHandle(ref stdin.Read);
                CloseHandle(ref stdout.Write);
                CloseHandle(ref stderr.Write);
                targetInput = OpenStream(stdin.Write, FileAccess.Write);
                stdin.Write = IntPtr.Zero;
                targetOutput = OpenStream(stdout.Read, FileAccess.Read);
                stdout.Read = IntPtr.Zero;
                targetError = OpenStream(stderr.Read, FileAccess.Read);
                stderr.Read = IntPtr.Zero;
                NativeChildProcess result = new NativeChildProcess(
                    processInformation.hProcess,
                    processInformation.hThread,
                    targetInput,
                    targetOutput,
                    targetError);
                processTransferred = true;
                return result;
            }
            catch
            {
                CloseHandle(ref stdin.Read);
                CloseHandle(ref stdin.Write);
                CloseHandle(ref stdout.Read);
                CloseHandle(ref stdout.Write);
                CloseHandle(ref stderr.Read);
                CloseHandle(ref stderr.Write);
                throw;
            }
            finally
            {
                if (!processTransferred)
                {
                    DisposeStream(targetInput);
                    DisposeStream(targetOutput);
                    DisposeStream(targetError);
                }
                if (processCreated && !processTransferred)
                {
                    NativeMethods.TerminateProcess(processInformation.hProcess, 1);
                    NativeMethods.WaitForSingleObject(
                        processInformation.hProcess, 1000);
                    CloseHandle(ref processInformation.hProcess);
                    CloseHandle(ref processInformation.hThread);
                }
                if (commandLine != IntPtr.Zero)
                {
                    Marshal.FreeHGlobal(commandLine);
                }
                if (environmentPinned)
                {
                    environmentHandle.Free();
                }
                if (attributeList != IntPtr.Zero)
                {
                    NativeMethods.DeleteProcThreadAttributeList(attributeList);
                    Marshal.FreeHGlobal(attributeList);
                }
                if (capabilitiesMemory != IntPtr.Zero)
                {
                    Marshal.FreeHGlobal(capabilitiesMemory);
                }
                if (handleList != IntPtr.Zero)
                {
                    Marshal.FreeHGlobal(handleList);
                }
            }
        }

        public void Resume()
        {
            if (NativeMethods.ResumeThread(_threadHandle) ==
                unchecked((uint)-1))
            {
                throw new Win32Exception(
                    Marshal.GetLastWin32Error(), "ResumeThread failed");
            }
        }

        public int ExitCode
        {
            get
            {
                uint exitCode;
                if (!NativeMethods.GetExitCodeProcess(_processHandle, out exitCode))
                {
                    throw new Win32Exception(
                        Marshal.GetLastWin32Error(), "GetExitCodeProcess failed");
                }
                return unchecked((int)exitCode);
            }
        }

        public bool Exited
        {
            get
            {
                uint result = NativeMethods.WaitForSingleObject(_processHandle, 0);
                if (result == NativeMethods.WaitObject0)
                {
                    return true;
                }
                if (result == NativeMethods.WaitFailed)
                {
                    throw new Win32Exception(
                        Marshal.GetLastWin32Error(), "WaitForSingleObject failed");
                }
                return false;
            }
        }

        private static NativeMethods.PipeHandles CreatePipe()
        {
            NativeMethods.SecurityAttributes security =
                new NativeMethods.SecurityAttributes
                {
                    Length = (uint)Marshal.SizeOf(
                        typeof(NativeMethods.SecurityAttributes)),
                    InheritHandle = false
                };
            IntPtr read;
            IntPtr write;
            if (!NativeMethods.CreatePipe(
                out read, out write, ref security, 64 * 1024))
            {
                throw new Win32Exception(
                    Marshal.GetLastWin32Error(), "CreatePipe failed");
            }
            return new NativeMethods.PipeHandles(read, write);
        }

        private static void SetInheritable(IntPtr handle, bool inherited)
        {
            if (!NativeMethods.SetHandleInformation(
                handle,
                NativeMethods.HandleFlagInherit,
                inherited ? NativeMethods.HandleFlagInherit : 0))
            {
                throw new Win32Exception(
                    Marshal.GetLastWin32Error(), "SetHandleInformation failed");
            }
        }

        private static Stream OpenStream(IntPtr handle, FileAccess access)
        {
            SafeFileHandle safeHandle = new SafeFileHandle(handle, true);
            return new FileStream(safeHandle, access, 64 * 1024, false);
        }

        internal static string BuildCommandLine(string[] argv)
        {
            return string.Join(" ", argv.Select(QuoteArgument).ToArray());
        }

        internal static string QuoteArgument(string value)
        {
            if (value.Length > 0 &&
                value.IndexOfAny(new[] { ' ', '\t', '\r', '\n', '"' }) < 0)
            {
                return value;
            }
            StringBuilder result = new StringBuilder(value.Length + 2);
            result.Append('"');
            int backslashes = 0;
            foreach (char character in value)
            {
                if (character == '\\')
                {
                    backslashes++;
                    continue;
                }
                if (character == '"')
                {
                    result.Append('\\', backslashes * 2 + 1);
                    result.Append('"');
                    backslashes = 0;
                    continue;
                }
                if (backslashes > 0)
                {
                    result.Append('\\', backslashes);
                    backslashes = 0;
                }
                result.Append(character);
            }
            if (backslashes > 0)
            {
                result.Append('\\', backslashes * 2);
            }
            result.Append('"');
            return result.ToString();
        }

        private static char[] BuildEnvironmentBlock(
            IDictionary<string, string> environment)
        {
            StringBuilder block = new StringBuilder();
            foreach (KeyValuePair<string, string> pair in environment
                .OrderBy(item => item.Key, StringComparer.OrdinalIgnoreCase))
            {
                block.Append(pair.Key);
                block.Append('=');
                block.Append(pair.Value);
                block.Append('\0');
            }
            block.Append('\0');
            return block.ToString().ToCharArray();
        }

        internal static void CloseHandle(ref IntPtr handle)
        {
            if (handle != IntPtr.Zero)
            {
                NativeMethods.CloseHandle(handle);
                handle = IntPtr.Zero;
            }
        }

        private static void DisposeStream(Stream stream)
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

        public void Dispose()
        {
            if (_disposed)
            {
                return;
            }
            _disposed = true;
            lock (_sync)
            {
                if (_standardInput != null)
                {
                    _standardInput.Dispose();
                    _standardInput = null;
                }
                if (_standardOutput != null)
                {
                    _standardOutput.Dispose();
                    _standardOutput = null;
                }
                if (_standardError != null)
                {
                    _standardError.Dispose();
                    _standardError = null;
                }
                CloseHandle(ref _threadHandle);
                CloseHandle(ref _processHandle);
            }
        }
    }

    internal static class NativeMethods
    {
        internal const int JobObjectBasicAccountingInformationType = 1;
        internal const uint ErrorInsufficientBuffer = 122;
        internal const uint Infinite = 0xffffffff;
        internal const uint WaitObject0 = 0;
        internal const uint WaitFailed = 0xffffffff;
        internal const uint CreateSuspended = 0x00000004;
        internal const uint CreateNewConsole = 0x00000010;
        internal const uint CreateNoWindow = 0x08000000;
        internal const uint CreateUnicodeEnvironment = 0x00000400;
        internal const uint ExtendedStartupInfoPresent = 0x00080000;
        internal const uint StartfUseStdHandles = 0x00000100;
        internal const uint HandleFlagInherit = 0x00000001;
        internal const int SeFileObject = 1;
        internal const uint DaclSecurityInformation = 0x00000004;
        internal const uint TreeSecInfoSet = 1;
        internal const int ProgressInvokeNever = 0;
        internal static readonly UIntPtr ProcThreadAttributeHandleList =
            new UIntPtr(0x00020002);
        internal static readonly UIntPtr ProcThreadAttributeSecurityCapabilities =
            new UIntPtr(0x00020009);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool CreateProcessW(
            string applicationName,
            IntPtr commandLine,
            IntPtr processAttributes,
            IntPtr threadAttributes,
            [MarshalAs(UnmanagedType.Bool)] bool inheritHandles,
            uint creationFlags,
            IntPtr environment,
            string currentDirectory,
            ref StartupInfoEx startupInfo,
            out ProcessInformation processInformation);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool CreatePipe(
            out IntPtr readPipe,
            out IntPtr writePipe,
            ref SecurityAttributes securityAttributes,
            uint size);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool SetHandleInformation(
            IntPtr handle, uint mask, uint flags);

        [DllImport("kernel32.dll", SetLastError = true)]
        internal static extern void SetLastError(uint error);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        internal static extern IntPtr CreateJobObjectW(
            IntPtr jobAttributes, string name);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        internal static extern IntPtr OpenJobObjectW(
            uint desiredAccess, [MarshalAs(UnmanagedType.Bool)] bool inheritHandle,
            string name);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool SetInformationJobObject(
            IntPtr job,
            int informationType,
            ref JobObjectExtendedLimitInformation information,
            uint size);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool QueryInformationJobObject(
            IntPtr job,
            int informationType,
            out JobObjectBasicAccountingInformation information,
            uint size,
            out uint returnedLength);

        [DllImport("kernel32.dll", EntryPoint = "QueryInformationJobObject",
            SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool QueryInformationJobObjectExtended(
            IntPtr job,
            int informationType,
            out JobObjectExtendedLimitInformation information,
            uint size,
            out uint returnedLength);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool AssignProcessToJobObject(
            IntPtr job, IntPtr process);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool IsProcessInJob(
            IntPtr process, IntPtr job, out bool result);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool TerminateJobObject(
            IntPtr job, uint exitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool TerminateProcess(
            IntPtr process, uint exitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        internal static extern uint ResumeThread(IntPtr thread);

        [DllImport("kernel32.dll", SetLastError = true)]
        internal static extern uint WaitForSingleObject(
            IntPtr handle, uint milliseconds);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool GetExitCodeProcess(
            IntPtr process, out uint exitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool CloseHandle(IntPtr handle);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool InitializeProcThreadAttributeList(
            IntPtr attributeList,
            uint attributeCount,
            uint flags,
            ref UIntPtr size);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool UpdateProcThreadAttribute(
            IntPtr attributeList,
            uint flags,
            UIntPtr attribute,
            IntPtr value,
            UIntPtr valueSize,
            IntPtr previousValue,
            IntPtr returnSize);

        [DllImport("kernel32.dll")]
        internal static extern void DeleteProcThreadAttributeList(
            IntPtr attributeList);

        [DllImport("userenv.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
        internal static extern int DeriveAppContainerSidFromAppContainerName(
            string appContainerName, out IntPtr appContainerSid);

        [DllImport("advapi32.dll", SetLastError = true)]
        internal static extern IntPtr FreeSid(IntPtr sid);

        [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true,
            ExactSpelling = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool ConvertSidToStringSidW(
            IntPtr sid, out IntPtr stringSid);

        [DllImport("kernel32.dll", SetLastError = true)]
        internal static extern IntPtr LocalFree(IntPtr memory);

        [DllImport("userenv.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
        internal static extern int CreateAppContainerProfile(
            string appContainerName,
            string displayName,
            string description,
            IntPtr capabilities,
            uint capabilityCount,
            out IntPtr appContainerSid);

        [DllImport("userenv.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
        internal static extern int DeleteAppContainerProfile(
            string appContainerName);

        [DllImport("advapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool GetSecurityDescriptorDacl(
            IntPtr securityDescriptor,
            [MarshalAs(UnmanagedType.Bool)] out bool daclPresent,
            out IntPtr dacl,
            [MarshalAs(UnmanagedType.Bool)] out bool daclDefaulted);

        [DllImport("advapi32.dll", CharSet = CharSet.Unicode,
            ExactSpelling = true, SetLastError = true)]
        internal static extern uint TreeSetNamedSecurityInfoW(
            string objectName,
            int objectType,
            uint securityInfo,
            IntPtr owner,
            IntPtr group,
            IntPtr dacl,
            IntPtr sacl,
            uint action,
            IntPtr progress,
            int invokeSetting,
            IntPtr args);

        [DllImport("advapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool OpenProcessToken(
            IntPtr process, uint desiredAccess, out IntPtr token);

        [DllImport("advapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool GetTokenInformation(
            IntPtr token,
            int informationClass,
            out uint tokenInformation,
            uint tokenInformationLength,
            out uint returnLength);

        internal static bool IsProcessAppContainer(IntPtr process)
        {
            IntPtr token = IntPtr.Zero;
            try
            {
                if (!OpenProcessToken(process, 0x0008, out token))
                {
                    throw new Win32Exception(
                        Marshal.GetLastWin32Error(),
                        "OpenProcessToken(TOKEN_QUERY) failed");
                }
                uint value;
                uint returned;
                if (!GetTokenInformation(
                    token, 29, out value, sizeof(uint), out returned))
                {
                    throw new Win32Exception(
                        Marshal.GetLastWin32Error(),
                        "GetTokenInformation(TokenIsAppContainer) failed");
                }
                return value != 0;
            }
            finally
            {
                if (token != IntPtr.Zero)
                {
                    CloseHandle(token);
                }
            }
        }

        internal static bool IsCurrentProcessAppContainer()
        {
            return IsProcessAppContainer(ProcessPseudoHandle());
        }

        private static IntPtr ProcessPseudoHandle()
        {
            return new IntPtr(-1);
        }

        [StructLayout(LayoutKind.Sequential)]
        internal struct SecurityAttributes
        {
            public uint Length;
            public IntPtr SecurityDescriptor;
            [MarshalAs(UnmanagedType.Bool)]
            public bool InheritHandle;
        }

        [StructLayout(LayoutKind.Sequential)]
        internal struct PipeHandles
        {
            public PipeHandles(IntPtr read, IntPtr write)
            {
                Read = read;
                Write = write;
            }

            public IntPtr Read;
            public IntPtr Write;
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        internal struct StartupInfo
        {
            public uint cb;
            public string lpReserved;
            public string lpDesktop;
            public string lpTitle;
            public uint dwX;
            public uint dwY;
            public uint dwXSize;
            public uint dwYSize;
            public uint dwXCountChars;
            public uint dwYCountChars;
            public uint dwFillAttribute;
            public uint dwFlags;
            public ushort wShowWindow;
            public ushort cbReserved2;
            public IntPtr lpReserved2;
            public IntPtr hStdInput;
            public IntPtr hStdOutput;
            public IntPtr hStdError;
        }

        [StructLayout(LayoutKind.Sequential)]
        internal struct StartupInfoEx
        {
            public StartupInfo StartupInfo;
            public IntPtr AttributeList;
        }

        [StructLayout(LayoutKind.Sequential)]
        internal struct ProcessInformation
        {
            public IntPtr hProcess;
            public IntPtr hThread;
            public uint dwProcessId;
            public uint dwThreadId;
        }

        [StructLayout(LayoutKind.Sequential)]
        internal struct SecurityCapabilities
        {
            public IntPtr AppContainerSid;
            public IntPtr Capabilities;
            public uint CapabilityCount;
            public uint Reserved;
        }

        [StructLayout(LayoutKind.Sequential)]
        internal struct IoCounters
        {
            public ulong ReadOperationCount;
            public ulong WriteOperationCount;
            public ulong OtherOperationCount;
            public ulong ReadTransferCount;
            public ulong WriteTransferCount;
            public ulong OtherTransferCount;
        }

        [StructLayout(LayoutKind.Sequential)]
        internal struct JobObjectBasicLimitInformation
        {
            public long PerProcessUserTimeLimit;
            public long PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize;
            public UIntPtr MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass;
            public uint SchedulingClass;
        }

        [StructLayout(LayoutKind.Sequential)]
        internal struct JobObjectExtendedLimitInformation
        {
            public JobObjectBasicLimitInformation Basic;
            public IoCounters IoInfo;
            public UIntPtr ProcessMemoryLimit;
            public UIntPtr JobMemoryLimit;
            public UIntPtr PeakProcessMemoryUsed;
            public UIntPtr PeakJobMemoryUsed;
        }

        [StructLayout(LayoutKind.Sequential)]
        internal struct JobObjectBasicAccountingInformation
        {
            public long TotalUserTime;
            public long TotalKernelTime;
            public long ThisPeriodTotalUserTime;
            public long ThisPeriodTotalKernelTime;
            public uint TotalPageFaultCount;
            public uint TotalProcesses;
            public uint ActiveProcesses;
            public uint TotalTerminatedProcesses;
        }
    }
}
