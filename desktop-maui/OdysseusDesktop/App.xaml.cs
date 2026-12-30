using OdysseusDesktop.Services;

namespace OdysseusDesktop;

public partial class App : Application
{
    private readonly MainPage _mainPage;
    private readonly OdysseusBackendService _backend;

    public App(MainPage mainPage, OdysseusBackendService backend)
    {
        InitializeComponent();
        _mainPage = mainPage;
        _backend = backend;

        AppDomain.CurrentDomain.ProcessExit += (_, _) => _backend.Stop();
    }

    protected override Window CreateWindow(IActivationState? activationState)
    {
        var window = new Window(_mainPage)
        {
            Title = "Odysseus",
            Width = 1440,
            Height = 920,
            MinimumWidth = 900,
            MinimumHeight = 640
        };

        window.Destroying += (_, _) => _backend.Stop();

#if WINDOWS
        window.HandlerChanged += (_, _) => ConfigureWindowsAppWindow(window);
#endif

        return window;
    }

#if WINDOWS
    private static void ConfigureWindowsAppWindow(Window window)
    {
        if (window.Handler?.PlatformView is not Microsoft.UI.Xaml.Window nativeWindow)
        {
            return;
        }

        IntPtr hwnd = WinRT.Interop.WindowNative.GetWindowHandle(nativeWindow);
        var windowId = Microsoft.UI.Win32Interop.GetWindowIdFromWindow(hwnd);
        var appWindow = Microsoft.UI.Windowing.AppWindow.GetFromWindowId(windowId);
        if (appWindow == null)
        {
            return;
        }

        string iconPath = Path.Combine(AppContext.BaseDirectory, "odysseus.ico");
        if (File.Exists(iconPath))
        {
            appWindow.SetIcon(iconPath);
        }

        var displayArea = Microsoft.UI.Windowing.DisplayArea.GetFromWindowId(
            windowId,
            Microsoft.UI.Windowing.DisplayAreaFallback.Primary);
        if (displayArea != null)
        {
            var workArea = displayArea.WorkArea;
            int width = Math.Min(appWindow.Size.Width, workArea.Width);
            int height = Math.Min(appWindow.Size.Height, workArea.Height);
            int x = workArea.X + (workArea.Width - width) / 2;
            int y = workArea.Y + (workArea.Height - height) / 2;
            appWindow.MoveAndResize(new global::Windows.Graphics.RectInt32(x, y, width, height));
        }

        if (Microsoft.UI.Windowing.AppWindowTitleBar.IsCustomizationSupported())
        {
            var titleBar = appWindow.TitleBar;
            var darkBg = global::Windows.UI.Color.FromArgb(255, 20, 22, 29);
            var darkHover = global::Windows.UI.Color.FromArgb(255, 36, 40, 52);
            var darkPressed = global::Windows.UI.Color.FromArgb(255, 50, 56, 72);
            var lightFg = global::Windows.UI.Color.FromArgb(255, 230, 232, 239);
            var mutedFg = global::Windows.UI.Color.FromArgb(255, 140, 148, 166);

            titleBar.BackgroundColor = darkBg;
            titleBar.InactiveBackgroundColor = darkBg;
            titleBar.ForegroundColor = lightFg;
            titleBar.InactiveForegroundColor = mutedFg;

            titleBar.ButtonBackgroundColor = darkBg;
            titleBar.ButtonInactiveBackgroundColor = darkBg;
            titleBar.ButtonForegroundColor = lightFg;
            titleBar.ButtonInactiveForegroundColor = mutedFg;
            titleBar.ButtonHoverBackgroundColor = darkHover;
            titleBar.ButtonHoverForegroundColor = lightFg;
            titleBar.ButtonPressedBackgroundColor = darkPressed;
            titleBar.ButtonPressedForegroundColor = lightFg;
        }
    }
#endif
}
