using System.Collections.Concurrent;
using System.Diagnostics;
using System.Net;
using System.Net.Sockets;

namespace OdysseusDesktop.Services;

public sealed class OdysseusBackendService : IDisposable
{
    private const int DefaultPort = 7000;
    private const int MaxLogLines = 80;
    private static readonly TimeSpan StartupTimeout = TimeSpan.FromSeconds(180);

    private readonly object _sync = new();
    private readonly ConcurrentQueue<string> _logLines = new();
    private readonly HttpClient _httpClient;

    private Process? _process;
    private JobObject? _jobObject;
    private int _port;
    private string? _baseUrl;
    private bool _disposed;

    public event Action<string>? StatusChanged;

    public string? BaseUrl => _baseUrl;

    public OdysseusBackendService()
    {
        var handler = new HttpClientHandler
        {
            UseProxy = false,
            AllowAutoRedirect = true
        };
        _httpClient = new HttpClient(handler)
        {
            Timeout = TimeSpan.FromSeconds(3)
        };
    }

    public async Task<string> EnsureStartedAsync(CancellationToken cancellationToken = default)
    {
        lock (_sync)
        {
            if (_process is { HasExited: false } && !string.IsNullOrEmpty(_baseUrl))
            {
                return _baseUrl;
            }
        }

        ClearLogs();
        int port = PickPort(DefaultPort);
        string url = $"http://127.0.0.1:{port}";

        ProcessStartInfo startInfo;
        string bundledBackend = Path.Combine(AppContext.BaseDirectory, "OdysseusBackend.exe");
        if (File.Exists(bundledBackend))
        {
            startInfo = new ProcessStartInfo
            {
                FileName = bundledBackend,
                WorkingDirectory = AppContext.BaseDirectory,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true
            };
        }
        else
        {
            string repoDir = ResolveRepoDirectory()
                ?? throw new DirectoryNotFoundException(
                    "Could not locate the bundled OdysseusBackend.exe or an Odysseus source directory " +
                    "(expected launcher.py and venv\\Scripts\\python.exe). " +
                    "Set ODYSSEUS_REPO_DIR or keep the clone at C:\\source\\odysseus.");

            string pythonExe = Path.Combine(repoDir, "venv", "Scripts", "python.exe");
            string launcherPath = Path.Combine(repoDir, "launcher.py");

            startInfo = new ProcessStartInfo
            {
                FileName = pythonExe,
                Arguments = $"\"{launcherPath}\"",
                WorkingDirectory = repoDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true
            };
            startInfo.Environment["ODYSSEUS_SOURCE_DESKTOP"] = "1";
        }

        startInfo.Environment["APP_BIND"] = "127.0.0.1";
        startInfo.Environment["APP_PORT"] = port.ToString();
        startInfo.Environment["ODYSSEUS_HEADLESS"] = "1";
        startInfo.Environment["PYTHONUNBUFFERED"] = "1";

        RaiseStatus($"Starting Odysseus backend on {url}...");

        // First launch of the 180 MB onefile backend can take several seconds
        // while Windows scans and unpacks it. Keep that off the UI thread so
        // the desktop window stays responsive.
        Process proc = await Task.Run(() => StartBackendProcess(startInfo, url, port), cancellationToken)
            .ConfigureAwait(false);

        RaiseStatus("Waiting for Odysseus and local model server...");

        var deadline = DateTime.UtcNow + StartupTimeout;
        while (DateTime.UtcNow < deadline)
        {
            cancellationToken.ThrowIfCancellationRequested();

            if (proc.HasExited)
            {
                int exitCode = proc.ExitCode;
                string detail = GetLogTail();
                Stop();
                throw new InvalidOperationException(
                    $"Odysseus backend exited early (code {exitCode})." +
                    (string.IsNullOrWhiteSpace(detail) ? "" : $"\n\n{detail}"));
            }

            try
            {
                using var response = await _httpClient.GetAsync(url + "/", cancellationToken).ConfigureAwait(false);
                var mediaType = response.Content.Headers.ContentType?.MediaType;
                if (response.IsSuccessStatusCode &&
                    mediaType != null &&
                    mediaType.Contains("text/html", StringComparison.OrdinalIgnoreCase))
                {
                    RaiseStatus("Opening Odysseus workspace...");
                    return url;
                }
            }
            catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
            {
                throw;
            }
            catch
            {
                // Still starting up (e.g., loading local GGUF model onto GPU).
            }

            await Task.Delay(500, cancellationToken).ConfigureAwait(false);
        }

        string tail = GetLogTail();
        Stop();
        throw new TimeoutException(
            $"Odysseus did not become ready at {url} within {StartupTimeout.TotalSeconds:0} seconds." +
            (string.IsNullOrWhiteSpace(tail) ? "" : $"\n\n{tail}"));
    }

    private Process StartBackendProcess(ProcessStartInfo startInfo, string url, int port)
    {
        Process? proc = null;
        JobObject? job = null;
        try
        {
            job = new JobObject();
            proc = new Process { StartInfo = startInfo, EnableRaisingEvents = true };
            proc.OutputDataReceived += (_, e) => RecordLogLine(e.Data);
            proc.ErrorDataReceived += (_, e) => RecordLogLine(e.Data);

            if (!proc.Start())
            {
                throw new InvalidOperationException("Failed to start the Odysseus backend process.");
            }

            job.TryAssignProcess(proc);
            proc.BeginOutputReadLine();
            proc.BeginErrorReadLine();

            lock (_sync)
            {
                _jobObject?.Dispose();
                _jobObject = job;
                _process = proc;
                _port = port;
                _baseUrl = url;
            }

            return proc;
        }
        catch
        {
            proc?.Dispose();
            job?.Dispose();
            throw;
        }
    }

    public string GetLogTail()
    {
        return string.Join(Environment.NewLine, _logLines.ToArray());
    }

    public void Stop()
    {
        Process? proc;
        JobObject? job;
        lock (_sync)
        {
            proc = _process;
            job = _jobObject;
            _process = null;
            _jobObject = null;
            _baseUrl = null;
        }

        try
        {
            if (proc is { HasExited: false })
            {
                proc.Kill(entireProcessTree: true);
                proc.WaitForExit(3000);
            }
        }
        catch
        {
            // Ignore shutdown races.
        }
        finally
        {
            proc?.Dispose();
            job?.Dispose();
        }
    }

    public void Dispose()
    {
        if (_disposed)
        {
            return;
        }

        _disposed = true;
        Stop();
        _httpClient.Dispose();
    }

    private void ClearLogs()
    {
        while (_logLines.TryDequeue(out _))
        {
        }
    }

    private void RecordLogLine(string? line)
    {
        if (string.IsNullOrWhiteSpace(line))
        {
            return;
        }

        _logLines.Enqueue(line);
        while (_logLines.Count > MaxLogLines)
        {
            _logLines.TryDequeue(out _);
        }

        if (line.Contains("Uvicorn running", StringComparison.OrdinalIgnoreCase))
        {
            RaiseStatus("Odysseus server is ready. Loading UI...");
        }
        else if (line.Contains("llama", StringComparison.OrdinalIgnoreCase))
        {
            RaiseStatus("Loading local model server...");
        }
    }

    private void RaiseStatus(string message)
    {
        StatusChanged?.Invoke(message);
    }

    private static int PickPort(int preferred)
    {
        if (IsPortFree(preferred))
        {
            return preferred;
        }

        using var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        int ephemeral = ((IPEndPoint)listener.LocalEndpoint).Port;
        listener.Stop();
        return ephemeral;
    }

    private static bool IsPortFree(int port)
    {
        try
        {
            using var listener = new TcpListener(IPAddress.Loopback, port);
            listener.Start();
            listener.Stop();
            return true;
        }
        catch (SocketException)
        {
            return false;
        }
    }

    private static string? ResolveRepoDirectory()
    {
        var envDir = Environment.GetEnvironmentVariable("ODYSSEUS_REPO_DIR");
        if (IsValidRepo(envDir))
        {
            return Path.GetFullPath(envDir!);
        }

        var current = new DirectoryInfo(AppContext.BaseDirectory);
        while (current != null)
        {
            if (IsValidRepo(current.FullName))
            {
                return current.FullName;
            }
            current = current.Parent;
        }

        const string defaultRepo = @"C:\source\odysseus";
        if (IsValidRepo(defaultRepo))
        {
            return defaultRepo;
        }

        return null;
    }

    private static bool IsValidRepo(string? dir)
    {
        if (string.IsNullOrWhiteSpace(dir))
        {
            return false;
        }

        return File.Exists(Path.Combine(dir, "launcher.py"))
            && File.Exists(Path.Combine(dir, "venv", "Scripts", "python.exe"));
    }
}
