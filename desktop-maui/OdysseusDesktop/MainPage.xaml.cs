using System.Diagnostics;
using OdysseusDesktop.Services;

#if WINDOWS
using Microsoft.Web.WebView2.Core;
#endif

namespace OdysseusDesktop;

public partial class MainPage : ContentPage
{
    private readonly OdysseusBackendService _backend;
    private readonly SemaphoreSlim _initLock = new(1, 1);

    private bool _webViewConfigured;
    private bool _webViewReady;
    private bool _startupBegan;
    private bool _navigatedToBackend;
    private string? _pendingUrl;

#if WINDOWS
    private Microsoft.UI.Xaml.Controls.WebView2? _nativeWebView2;
#endif

    public MainPage(OdysseusBackendService backend)
    {
        InitializeComponent();
        _backend = backend;
        _backend.StatusChanged += OnBackendStatusChanged;

        WorkspaceWebView.HandlerChanged += OnWebViewHandlerChanged;
        Loaded += OnPageLoaded;
    }

    private void OnBackendStatusChanged(string status)
    {
        MainThread.BeginInvokeOnMainThread(() =>
        {
            if (!ErrorPanel.IsVisible)
            {
                StatusLabel.Text = status;
            }
        });
    }

    private void OnPageLoaded(object? sender, EventArgs e)
    {
        if (_startupBegan)
        {
            return;
        }

        _startupBegan = true;
        _ = StartBackendAndNavigateAsync();
    }

    private async void OnRetryClicked(object? sender, EventArgs e)
    {
        ErrorPanel.IsVisible = false;
        LoadingSpinner.IsVisible = true;
        LoadingSpinner.IsRunning = true;
        StatusLabel.Text = "Retrying startup...";
        StatusLabel.TextColor = Color.FromArgb("#D6DAE6");
        _navigatedToBackend = false;
        await StartBackendAndNavigateAsync();
    }

    private async Task StartBackendAndNavigateAsync()
    {
        try
        {
            string url = await _backend.EnsureStartedAsync();
            _pendingUrl = url;
            TryNavigate();
        }
        catch (Exception ex)
        {
            MainThread.BeginInvokeOnMainThread(() =>
            {
                LoadingSpinner.IsRunning = false;
                LoadingSpinner.IsVisible = false;
                StatusLabel.Text = "Odysseus could not start.";
                StatusLabel.TextColor = Color.FromArgb("#E06C75");

                string details = ex.Message;
                string logTail = _backend.GetLogTail();
                if (!string.IsNullOrWhiteSpace(logTail) && !details.Contains(logTail, StringComparison.Ordinal))
                {
                    details += Environment.NewLine + Environment.NewLine + logTail;
                }

                ErrorLogEditor.Text = details;
                ErrorPanel.IsVisible = true;
            });
        }
    }

    private async void OnWebViewHandlerChanged(object? sender, EventArgs e)
    {
#if WINDOWS
        if (_webViewConfigured)
        {
            return;
        }

        if (WorkspaceWebView.Handler?.PlatformView is not Microsoft.UI.Xaml.Controls.WebView2 wv2)
        {
            return;
        }

        await _initLock.WaitAsync();
        try
        {
            if (_webViewConfigured)
            {
                return;
            }

            _webViewConfigured = true;
            _nativeWebView2 = wv2;
            wv2.DefaultBackgroundColor = global::Windows.UI.Color.FromArgb(255, 17, 19, 24);

            string userDataFolder = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "OdysseusDesktop",
                "WebView2");
            Directory.CreateDirectory(userDataFolder);

            var environment = await CoreWebView2Environment.CreateWithOptionsAsync(
                browserExecutableFolder: null,
                userDataFolder: userDataFolder,
                options: null);

            await wv2.EnsureCoreWebView2Async(environment);

            wv2.DefaultBackgroundColor = global::Windows.UI.Color.FromArgb(255, 17, 19, 24);
            wv2.CoreWebView2.Settings.IsStatusBarEnabled = false;
            wv2.CoreWebView2.Settings.AreDefaultContextMenusEnabled = true;
            wv2.CoreWebView2.Settings.AreDevToolsEnabled = true;

            wv2.CoreWebView2.NewWindowRequested += OnNewWindowRequested;
            wv2.CoreWebView2.PermissionRequested += OnPermissionRequested;
            wv2.CoreWebView2.NavigationCompleted += OnNavigationCompleted;

            _webViewReady = true;
            TryNavigate();
        }
        catch (Exception ex)
        {
            _webViewConfigured = false;
            MainThread.BeginInvokeOnMainThread(() =>
            {
                LoadingSpinner.IsRunning = false;
                LoadingSpinner.IsVisible = false;
                StatusLabel.Text = "Failed to initialize desktop WebView2 control.";
                StatusLabel.TextColor = Color.FromArgb("#E06C75");
                ErrorLogEditor.Text = ex.ToString();
                ErrorPanel.IsVisible = true;
            });
        }
        finally
        {
            _initLock.Release();
        }
#else
        await Task.CompletedTask;
#endif
    }

    private void TryNavigate()
    {
        if (!_webViewReady || string.IsNullOrEmpty(_pendingUrl) || _navigatedToBackend)
        {
            return;
        }

        _navigatedToBackend = true;
        string targetUrl = _pendingUrl;

        MainThread.BeginInvokeOnMainThread(() =>
        {
#if WINDOWS
            if (_nativeWebView2?.CoreWebView2 != null)
            {
                _nativeWebView2.CoreWebView2.Navigate(targetUrl);
            }
#else
            WorkspaceWebView.Source = targetUrl;
#endif
        });
    }

#if WINDOWS
    private void OnNewWindowRequested(CoreWebView2 sender, CoreWebView2NewWindowRequestedEventArgs args)
    {
        if (!Uri.TryCreate(args.Uri, UriKind.Absolute, out var uri))
        {
            return;
        }

        if (IsSameOrigin(uri, _backend.BaseUrl))
        {
            args.Handled = true;
            sender.Navigate(args.Uri);
            return;
        }

        if (uri.Scheme is "http" or "https")
        {
            args.Handled = true;
            try
            {
                Process.Start(new ProcessStartInfo(uri.AbsoluteUri) { UseShellExecute = true });
            }
            catch
            {
                // Ignore shell launch errors for external links.
            }
        }
    }

    private void OnPermissionRequested(CoreWebView2 sender, CoreWebView2PermissionRequestedEventArgs args)
    {
        if (!Uri.TryCreate(args.Uri, UriKind.Absolute, out var uri))
        {
            return;
        }

        if (IsSameOrigin(uri, _backend.BaseUrl) &&
            (args.PermissionKind == CoreWebView2PermissionKind.Microphone ||
             args.PermissionKind == CoreWebView2PermissionKind.ClipboardRead))
        {
            args.State = CoreWebView2PermissionState.Allow;
        }
    }

    private void OnNavigationCompleted(CoreWebView2 sender, CoreWebView2NavigationCompletedEventArgs args)
    {
        MainThread.BeginInvokeOnMainThread(() =>
        {
            if (args.IsSuccess)
            {
                LoadingOverlay.IsVisible = false;
                LoadingSpinner.IsRunning = false;
                WorkspaceWebView.IsVisible = true;
            }
        });
    }

    private static bool IsSameOrigin(Uri candidate, string? baseUrl)
    {
        if (string.IsNullOrEmpty(baseUrl) || !Uri.TryCreate(baseUrl, UriKind.Absolute, out var baseUri))
        {
            return false;
        }

        return string.Equals(candidate.Scheme, baseUri.Scheme, StringComparison.OrdinalIgnoreCase)
            && string.Equals(candidate.Host, baseUri.Host, StringComparison.OrdinalIgnoreCase)
            && candidate.Port == baseUri.Port;
    }
#endif
}
