using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace OdysseusContainment
{
    internal static class Program
    {
        internal const int MaximumProtocolLineBytes = 1024 * 1024;
        private const string JobPrefix = "OdysseusContainment-";
        private static readonly Regex SafeTokenPattern =
            new Regex(@"^[A-Za-z0-9_.-]+$", RegexOptions.CultureInvariant);
        private static readonly UTF8Encoding StrictUtf8 =
            new UTF8Encoding(false, true);

        private static int Main(string[] args)
        {
            Console.CancelKeyPress += HandleCancel;
            AppDomain.CurrentDomain.ProcessExit += HandleProcessExit;

            try
            {
                if (args.Length == 1 && args[0] == "run")
                {
                    return RunCommand();
                }
                if (args.Length >= 1 && args[0] == "probe")
                {
                    return ProbeCommand(args);
                }
                if (args.Length >= 1 && args[0] == "terminate")
                {
                    return TerminateCommand(args);
                }
                if (args.Length >= 1 && args[0] == "__probe-child")
                {
                    return ProbeChildCommand(args);
                }

                WriteError(
                    "Usage: OdysseusContainment.exe run | probe --workspace <absolute-path> | " +
                    "terminate --job-name <trusted-name>");
                return 64;
            }
            catch (Exception exception)
            {
                ContainmentSession.KillActiveSession();
                WriteError("containment helper failure: " + SafeError(exception));
                return 1;
            }
        }

        private static void HandleCancel(object sender, ConsoleCancelEventArgs args)
        {
            ContainmentSession.KillActiveSession();
            args.Cancel = false;
        }

        private static void HandleProcessExit(object sender, EventArgs args)
        {
            ContainmentSession.KillActiveSession();
        }

        private static int RunCommand()
        {
            Stream input = Console.OpenStandardInput();
            string line = ReadUtf8Line(input, MaximumProtocolLineBytes, true);
            if (line == null)
            {
                throw new InvalidDataException("run: missing UTF-8 launch request");
            }

            RunRequest request = RunRequest.Parse(line);
            using (ContainmentSession session = ContainmentSession.Start(request))
            {
                return session.Run(ReadUtf8Line, input);
            }
        }

        private static int ProbeCommand(string[] args)
        {
            if (args.Length != 3 || args[1] != "--workspace" || args[2].Length == 0)
            {
                return WriteProbeFailure(
                    "probe requires exactly: probe --workspace <absolute-path>",
                    64);
            }

            try
            {
                string workspace = NormalizeWorkspace(args[2]);
                ProbeResult result = ContainmentSession.Probe(workspace);
                WriteJson(new Dictionary<string, object>
                {
                    { "ok", result.Ok },
                    { "dead", result.Dead },
                    { "active_processes", result.ActiveProcesses },
                    { "appcontainer", result.AppContainer },
                    { "job", result.Job },
                    { "workspace_write", result.WorkspaceWrite },
                    { "outside_write_denied", result.OutsideWriteDenied }
                });
                return result.Ok ? 0 : 1;
            }
            catch (Exception exception)
            {
                return WriteProbeFailure(SafeError(exception), 1);
            }
        }

        private static int TerminateCommand(string[] args)
        {
            if (args.Length != 3 || args[1] != "--job-name" || args[2].Length == 0)
            {
                return WriteTerminationResult(false, false, -1,
                    "terminate requires exactly: terminate --job-name <trusted-name>", 64);
            }

            try
            {
                ValidateJobName(args[2]);
                JobTerminationResult result = NativeJob.TerminateAndWait(args[2], TimeSpan.FromSeconds(5));
                bool dead = result.ActiveProcesses == 0;
                return WriteTerminationResult(
                    dead,
                    dead,
                    result.ActiveProcesses,
                    dead ? null : "Job Object still has active processes after the termination wait",
                    dead ? 0 : 1);
            }
            catch (Exception exception)
            {
                Win32Exception win32 = exception as Win32Exception;
                if (win32 != null && win32.NativeErrorCode == 2)
                {
                    Dictionary<string, object> missing =
                        new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "dead", true },
                            { "active_processes", 0 },
                            { "job_missing", true }
                        };
                    WriteJson(missing);
                    return 0;
                }
                return WriteTerminationResult(false, false, -1, SafeError(exception), 1);
            }
        }

        private static int ProbeChildCommand(string[] args)
        {
            if (args.Length != 5)
            {
                WriteError("internal probe child received invalid arguments");
                return 64;
            }

            string workspace = args[1];
            string insidePath = args[2];
            string outsidePath = args[3];
            string token = args[4];
            bool appContainer = NativeMethods.IsCurrentProcessAppContainer();
            bool insideWrite = false;
            bool outsideDenied = false;
            string childError = null;

            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(insidePath));
                File.WriteAllText(insidePath, "inside:" + token, Encoding.UTF8);
                insideWrite = true;
            }
            catch (Exception exception)
            {
                childError = "workspace write failed: " + SafeError(exception);
            }

            try
            {
                using (FileStream outside = new FileStream(
                    outsidePath, FileMode.Open, FileAccess.Write, FileShare.Read))
                {
                    byte[] bytes = Encoding.UTF8.GetBytes("outside");
                    outside.Write(bytes, 0, bytes.Length);
                    outside.Flush();
                }
            }
            catch (UnauthorizedAccessException)
            {
                outsideDenied = true;
            }
            catch (SecurityException)
            {
                outsideDenied = true;
            }
            catch (IOException)
            {
                outsideDenied = true;
            }
            catch (Exception exception)
            {
                childError = "outside write check failed unexpectedly: " +
                    SafeError(exception);
            }

            WriteJson(new Dictionary<string, object>
            {
                { "ok", appContainer && insideWrite && outsideDenied },
                { "appcontainer", appContainer },
                { "workspace_write", insideWrite },
                { "outside_write_denied", outsideDenied },
                { "token", token },
                { "error", childError }
            });

            try
            {
                Console.In.Read();
            }
            catch
            {
            }
            return (appContainer && insideWrite && outsideDenied) ? 0 : 1;
        }

        private static int WriteProbeFailure(string error, int exitCode)
        {
            WriteJson(new Dictionary<string, object>
            {
                { "ok", false },
                { "dead", false },
                { "active_processes", -1 },
                { "appcontainer", false },
                { "job", false },
                { "workspace_write", false },
                { "outside_write_denied", false },
                { "error", SafeError(error) }
            });
            return exitCode;
        }

        private static int WriteTerminationResult(
            bool ok, bool dead, int activeProcesses, string error, int exitCode)
        {
            Dictionary<string, object> result = new Dictionary<string, object>
            {
                { "ok", ok },
                { "dead", dead },
                { "active_processes", activeProcesses }
            };
            if (!string.IsNullOrEmpty(error))
            {
                result["error"] = SafeError(error);
            }
            WriteJson(result);
            return exitCode;
        }

        internal static string ReadUtf8Line(Stream input, int maximumBytes, bool requireNewline)
        {
            List<byte> bytes = new List<byte>(256);
            bool endedWithNewline = false;
            while (bytes.Count <= maximumBytes)
            {
                int value = input.ReadByte();
                if (value < 0)
                {
                    break;
                }
                if (value == 10)
                {
                    endedWithNewline = true;
                    break;
                }
                bytes.Add((byte)value);
                if (bytes.Count > maximumBytes)
                {
                    throw new InvalidDataException("protocol line exceeds the size limit");
                }
            }

            if (bytes.Count == 0 && !endedWithNewline)
            {
                return null;
            }
            if (requireNewline && !endedWithNewline)
            {
                throw new InvalidDataException("protocol line must end with LF");
            }
            if (bytes.Count > 0 && bytes[bytes.Count - 1] == 13)
            {
                bytes.RemoveAt(bytes.Count - 1);
            }
            return StrictUtf8.GetString(bytes.ToArray());
        }

        internal static void WriteProtocolLine(Stream output, string line)
        {
            byte[] bytes = Encoding.UTF8.GetBytes(line + "\n");
            output.Write(bytes, 0, bytes.Length);
            output.Flush();
        }

        internal static void WriteJson(IDictionary<string, object> value)
        {
            JavaScriptSerializer serializer = new JavaScriptSerializer();
            string json = serializer.Serialize(value);
            WriteProtocolLine(Console.OpenStandardOutput(), json);
        }

        internal static IDictionary<string, object> ParseJsonObject(string json)
        {
            JavaScriptSerializer serializer = new JavaScriptSerializer
            {
                MaxJsonLength = MaximumProtocolLineBytes,
                RecursionLimit = 8
            };
            object parsed = serializer.DeserializeObject(json);
            Dictionary<string, object> result =
                parsed as Dictionary<string, object>;
            if (result == null)
            {
                throw new InvalidDataException("launch request must be a JSON object");
            }
            return result;
        }

        internal static string NormalizeWorkspace(string path)
        {
            string full = NormalizeAbsolutePath(path, "workspace");
            if (!Directory.Exists(full))
            {
                throw new DirectoryNotFoundException("workspace does not exist: " + full);
            }
            string root = Path.GetPathRoot(full);
            if (root != null &&
                string.Equals(root.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar),
                    full.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar),
                    StringComparison.OrdinalIgnoreCase))
            {
                throw new InvalidDataException("workspace must not be a filesystem root");
            }
            return full;
        }

        internal static string NormalizeAbsolutePath(string path, string label)
        {
            if (string.IsNullOrWhiteSpace(path) || path.IndexOf('\0') >= 0 ||
                !Path.IsPathRooted(path))
            {
                throw new InvalidDataException(label + " must be an absolute path");
            }
            try
            {
                RejectReparsePath(path, label);
                return Path.GetFullPath(path);
            }
            catch (Exception exception)
            {
                throw new InvalidDataException(
                    label + " is not a valid absolute path: " + SafeError(exception));
            }
        }

        internal static bool IsPathWithin(string root, string path)
        {
            string normalizedRoot = Path.GetFullPath(root).TrimEnd(
                Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            string normalizedPath = Path.GetFullPath(path);
            if (string.Equals(normalizedRoot, normalizedPath, StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }
            return normalizedPath.StartsWith(
                normalizedRoot + Path.DirectorySeparatorChar,
                StringComparison.OrdinalIgnoreCase);
        }

        internal static void ValidateJobName(string value)
        {
            if (string.IsNullOrEmpty(value) ||
                value.Length > 64 ||
                !value.StartsWith(JobPrefix, StringComparison.Ordinal) ||
                value.Length <= JobPrefix.Length ||
                !SafeTokenPattern.IsMatch(value))
            {
                throw new InvalidDataException(
                    "job_name must be at most 64 characters, start with " +
                    "'OdysseusContainment-', and contain only ASCII letters, digits, " +
                    "'.', '_', and '-'");
            }
            if (value.IndexOf('\\') >= 0 || value.IndexOf('/') >= 0)
            {
                throw new InvalidDataException("job_name must not contain an object namespace path");
            }
        }

        internal static string SafeError(Exception exception)
        {
            return SafeError(exception == null ? "unknown error" : exception.Message);
        }

        internal static string SafeError(string error)
        {
            string value = string.IsNullOrWhiteSpace(error) ? "unknown error" : error;
            value = value.Replace("\r", " ").Replace("\n", " ").Trim();
            return value.Length <= 1000 ? value : value.Substring(0, 1000);
        }

        private static void WriteError(string error)
        {
            byte[] bytes = Encoding.UTF8.GetBytes(SafeError(error) + Environment.NewLine);
            Console.OpenStandardError().Write(bytes, 0, bytes.Length);
        }

        private static void RejectReparsePath(string path, string label)
        {
            string fullPath = Path.GetFullPath(path);
            if (File.Exists(fullPath) &&
                (File.GetAttributes(fullPath) & FileAttributes.ReparsePoint) != 0)
            {
                throw new InvalidDataException(
                    label + " must not be a reparse point: " + fullPath);
            }
            DirectoryInfo parent = Directory.Exists(path)
                ? new DirectoryInfo(fullPath)
                : new DirectoryInfo(Path.GetDirectoryName(fullPath));
            while (parent != null)
            {
                if (parent.Exists &&
                    (parent.Attributes & FileAttributes.ReparsePoint) != 0)
                {
                    throw new InvalidDataException(
                        label + " must not resolve through a reparse point: " +
                        parent.FullName);
                }
                parent = parent.Parent;
            }
        }
    }

    internal sealed class RunRequest
    {
        private static readonly HashSet<string> AllowedFields =
            new HashSet<string>(StringComparer.Ordinal)
            {
                "workspace",
                "argv",
                "env",
                "ready_token",
                "job_name",
                "wall_clock_s",
                "readonly_extra",
                "writable_extra"
            };

        public string Workspace;
        public string[] Argv;
        public IDictionary<string, string> Environment;
        public string ReadyToken;
        public string JobName;
        public int WallClockSeconds;
        public string[] ReadOnlyExtra;
        public string[] WritableExtra;

        public static RunRequest Parse(string json)
        {
            IDictionary<string, object> value = Program.ParseJsonObject(json);
            foreach (string key in value.Keys)
            {
                if (!AllowedFields.Contains(key))
                {
                    throw new InvalidDataException("launch request contains unsupported field: " + key);
                }
            }

            RunRequest request = new RunRequest
            {
                Workspace = Program.NormalizeWorkspace(GetString(value, "workspace")),
                Argv = GetStringArray(value, "argv", 1, 4096),
                Environment = GetStringMap(value, "env"),
                ReadyToken = GetString(value, "ready_token"),
                JobName = GetString(value, "job_name"),
                WallClockSeconds = GetOptionalPositiveInteger(value, "wall_clock_s", 7 * 24 * 60 * 60),
                ReadOnlyExtra = GetOptionalStringArray(value, "readonly_extra"),
                WritableExtra = GetOptionalStringArray(value, "writable_extra")
            };

            if (request.Argv[0].Length == 0 || request.Argv[0].IndexOf('\0') >= 0)
            {
                throw new InvalidDataException("argv[0] must be a non-empty executable");
            }
            int commandLineLength = request.Argv.Sum(
                item => item.Length) + request.Argv.Length * 3;
            if (commandLineLength > 32700)
            {
                throw new InvalidDataException("argv command line is too long for Windows");
            }
            foreach (string argument in request.Argv)
            {
                if (argument.IndexOf('\0') >= 0)
                {
                    throw new InvalidDataException("argv strings must not contain NUL");
                }
            }

            Program.ValidateJobName(request.JobName);
            if (request.ReadyToken.Length < 1 || request.ReadyToken.Length > 256 ||
                request.ReadyToken.Any(ch => ch == '\0' || ch == '\r' || ch == '\n') ||
                !Regex.IsMatch(request.ReadyToken, @"^[A-Za-z0-9_.-]+$",
                    RegexOptions.CultureInvariant))
            {
                throw new InvalidDataException(
                    "ready_token must be 1-256 ASCII letters, digits, '.', '_', or '-'");
            }

            request.ReadOnlyExtra = NormalizeExtraPaths(
                request.ReadOnlyExtra, request.Workspace, "readonly_extra");
            request.WritableExtra = NormalizeExtraPaths(
                request.WritableExtra, request.Workspace, "writable_extra");
            foreach (string path in request.WritableExtra)
            {
                if (!Program.IsPathWithin(request.Workspace, path))
                {
                    throw new InvalidDataException(
                        "writable_extra is forbidden outside the workspace");
                }
            }
            return request;
        }

        private static string[] NormalizeExtraPaths(
            string[] values, string workspace, string label)
        {
            List<string> result = new List<string>();
            foreach (string item in values)
            {
                string normalized = Program.NormalizeAbsolutePath(item, label);
                if (!File.Exists(normalized) && !Directory.Exists(normalized))
                {
                    throw new FileNotFoundException(label + " path does not exist", normalized);
                }
                if (!result.Contains(normalized, StringComparer.OrdinalIgnoreCase))
                {
                    result.Add(normalized);
                }
            }
            return result.ToArray();
        }

        private static string GetString(IDictionary<string, object> values, string name)
        {
            object value;
            if (!values.TryGetValue(name, out value) || !(value is string))
            {
                throw new InvalidDataException(name + " must be a string");
            }
            return (string)value;
        }

        private static string[] GetStringArray(
            IDictionary<string, object> values, string name, int minimum, int maximum)
        {
            object value;
            if (!values.TryGetValue(name, out value))
            {
                throw new InvalidDataException(name + " is required");
            }
            object[] array = value as object[];
            if (array == null || array.Length < minimum || array.Length > maximum)
            {
                throw new InvalidDataException(
                    name + " must be an array containing " + minimum + "-" + maximum + " strings");
            }
            string[] result = new string[array.Length];
            for (int index = 0; index < array.Length; index++)
            {
                string item = array[index] as string;
                if (item == null)
                {
                    throw new InvalidDataException(name + " must contain only strings");
                }
                result[index] = item;
            }
            return result;
        }

        private static string[] GetOptionalStringArray(
            IDictionary<string, object> values, string name)
        {
            if (!values.ContainsKey(name))
            {
                return new string[0];
            }
            return GetStringArray(values, name, 0, 4096);
        }

        private static IDictionary<string, string> GetStringMap(
            IDictionary<string, object> values, string name)
        {
            object value;
            if (!values.TryGetValue(name, out value))
            {
                throw new InvalidDataException(name + " is required");
            }
            Dictionary<string, object> source =
                value as Dictionary<string, object>;
            if (source == null || source.Count > 512)
            {
                throw new InvalidDataException(name + " must be a string map");
            }
            Dictionary<string, string> result =
                new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            foreach (KeyValuePair<string, object> pair in source)
            {
                if (string.IsNullOrEmpty(pair.Key) ||
                    pair.Key.IndexOf('=') >= 0 ||
                    pair.Key.IndexOf('\0') >= 0 ||
                    !(pair.Value is string))
                {
                    throw new InvalidDataException(name + " contains an invalid key or value");
                }
                string text = (string)pair.Value;
                if (text.IndexOf('\0') >= 0)
                {
                    throw new InvalidDataException(name + " values must not contain NUL");
                }
                result.Add(pair.Key, text);
            }
            return result;
        }

        private static int GetOptionalPositiveInteger(
            IDictionary<string, object> values, string name, int maximum)
        {
            object value;
            if (!values.TryGetValue(name, out value))
            {
                return 0;
            }
            long number;
            try
            {
                number = Convert.ToInt64(value, CultureInfo.InvariantCulture);
            }
            catch
            {
                throw new InvalidDataException(name + " must be an integer");
            }
            if (number <= 0 || number > maximum)
            {
                throw new InvalidDataException(
                    name + " must be between 1 and " + maximum);
            }
            return (int)number;
        }
    }

    internal sealed class ProbeResult
    {
        public bool Ok;
        public bool Dead;
        public int ActiveProcesses;
        public bool AppContainer;
        public bool Job;
        public bool WorkspaceWrite;
        public bool OutsideWriteDenied;
    }
}
