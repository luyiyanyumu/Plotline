// Build with the Windows .NET Framework compiler; keep this source C# 5 compatible.
// The WebView2 SDK assemblies and loader are embedded in the one-file launcher.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace CodeAgent.DesktopLauncher
{
    internal static class ProductBrand
    {
#if PLOTLINE_RUST
        internal const string Name = "Plotline Rust";
        internal static string RustHome { get; private set; }

        internal static void SetRustHome()
        {
            string user = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            string configured = Environment.GetEnvironmentVariable("CODE_AGENT_RUST_HOME");
            if (!String.IsNullOrEmpty(configured))
            {
                string prefix = Path.GetPathRoot(configured);
                if (String.IsNullOrEmpty(prefix) || prefix.Length < 2 || prefix.EndsWith(":", StringComparison.Ordinal))
                    throw new InvalidOperationException("Rust 数据目录必须是绝对路径。");
            }
            string resolved = Path.GetFullPath(String.IsNullOrEmpty(configured) ? Path.Combine(user, ".code-agent-rust-desktop") : configured);
            string home = resolved.TrimEnd(Path.DirectorySeparatorChar);
            if (String.Equals(home, Path.GetPathRoot(resolved).TrimEnd(Path.DirectorySeparatorChar), StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("请为 Rust 数据选择独立的子目录。");
            string[] otherHomes = {
                Path.Combine(user, ".code-agent"), Path.Combine(user, ".code-agent-rust"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Code-agent", "data"),
                Environment.GetEnvironmentVariable("CODE_AGENT_HOME")
            };
            foreach (string other in otherHomes)
                if (!String.IsNullOrEmpty(other) && String.Equals(home, Path.GetFullPath(other).TrimEnd(Path.DirectorySeparatorChar), StringComparison.OrdinalIgnoreCase))
                    throw new InvalidOperationException("请为 Rust 桌面版选择独立的数据目录。");
            RustHome = home;
            Environment.SetEnvironmentVariable("CODE_AGENT_HOME", home);
            Environment.SetEnvironmentVariable("CODE_AGENT_SKIP_MIGRATION", "1");
        }
#else
        internal const string Name = "Plotline";
#endif
    }

    internal static class Bootstrap
    {
        [STAThread]
        private static int Main(string[] args)
        {
            // The Swift SDK includes long paths. Configure the CLR before
            // profile resolution or WinForms first caches the legacy limits.
            AppContext.SetSwitch("Switch.System.IO.UseLegacyPathHandling", false);
            AppContext.SetSwitch("Switch.System.IO.BlockLongPaths", false);
            AppDomain.CurrentDomain.AssemblyResolve += ResolveEmbeddedAssembly;
            try
            {
#if PLOTLINE_RUST
                ProductBrand.SetRustHome();
                string identity = ProductBrand.Name + "|" + ProductBrand.RustHome;
#else
                string root = Path.GetFullPath(Argument(args, "--root", AppDomain.CurrentDomain.BaseDirectory)).TrimEnd(Path.DirectorySeparatorChar);
                string identity = root;
#endif
                string diagnosticsFile = Argument(args, "--diagnostics-file", null);
                string diagnosticExit = Argument(args, "--diagnostics-exit-after-ms", null);
                int diagnosticExitMs = 0;
                if (diagnosticExit != null && (String.IsNullOrEmpty(diagnosticsFile) || !Int32.TryParse(diagnosticExit, out diagnosticExitMs)
                    || diagnosticExitMs < 1000 || diagnosticExitMs > 120000))
                    throw new ArgumentException("自动退出诊断仅可在提供诊断文件时使用，时间须为 1000 到 120000 毫秒。");
                string key = Hash(Encoding.UTF8.GetBytes(identity.ToLowerInvariant())).Substring(0, 32);
                bool created;
                using (Mutex mutex = new Mutex(false, "Local\\CodeAgentDesktopLauncher-" + key))
                using (EventWaitHandle activate = new EventWaitHandle(false, EventResetMode.AutoReset, "Local\\CodeAgentDesktopLauncherActivate-" + key, out created))
                {
                    bool owns = false;
                    try { owns = mutex.WaitOne(0); }
                    catch (AbandonedMutexException) { owns = true; }
                    if (!owns) { activate.Set(); return 0; }
#if PLOTLINE_RUST_INSTALLED
                    Mutex directoryLock = null;
#endif
                    try
                    {
                        NativeApplication.ConfigureForms();
#if PLOTLINE_RUST
#if PLOTLINE_RUST_INSTALLED
                        string root = Path.GetFullPath(AppDomain.CurrentDomain.BaseDirectory).TrimEnd(Path.DirectorySeparatorChar);
                        if (String.Equals(root, ProductBrand.RustHome, StringComparison.OrdinalIgnoreCase) ||
                            ProductBrand.RustHome.StartsWith(root + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase) ||
                            root.StartsWith(ProductBrand.RustHome + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                            throw new InvalidOperationException("请为 Rust 桌面版的程序和个人数据选择独立目录。");
                        directoryLock = AcquireInstallDirectory(root);
#else
                        string root;
                        try { root = RustPayload.Open(); }
                        catch (OperationCanceledException) { return 0; }
#endif
                        string engine = Path.Combine(root, "rust-agent", "plotline-engine.exe");
                        if (!File.Exists(engine)) throw new InvalidOperationException("Rust 执行内核缺失。");
                        Environment.SetEnvironmentVariable("CODE_AGENT_RUST_HARNESS", engine);
#endif
                        if (!File.Exists(Path.Combine(root, "bin", "code-agent-desktop-service.mjs")))
                            throw new InvalidOperationException("未找到 " + ProductBrand.Name + " 程序文件。请重新安装应用后重试。");
                        string cache = ExtractNativeLoader();
                        return NativeApplication.Run(root, key, cache, activate,
                            diagnosticsFile, Argument(args, "--diagnostics-port", null), diagnosticExitMs);
                    }
                    finally
                    {
#if PLOTLINE_RUST_INSTALLED
                        if (directoryLock != null) { directoryLock.ReleaseMutex(); directoryLock.Dispose(); }
#endif
                        mutex.ReleaseMutex();
                    }
                }
            }
            catch (Exception error)
            {
                MessageBox.Show(ProductBrand.Name + " 未能打开：\r\n" + error.Message, ProductBrand.Name, MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
        }

#if PLOTLINE_RUST_INSTALLED
        // Two profiles can target the same installed program. Protect its files
        // for the full process lifetime as well as enforcing the one-window-per-profile rule.
        private static Mutex AcquireInstallDirectory(string root)
        {
            string key = Hash(Encoding.UTF8.GetBytes(root.ToLowerInvariant())).Substring(0, 32);
            Mutex gate = new Mutex(false, "Local\\CodeAgentDesktopLauncher-" + key);
            try
            {
                try { if (gate.WaitOne(0)) return gate; }
                catch (AbandonedMutexException) { return gate; }
                throw new InvalidOperationException("此安装目录正在使用或更新，请稍后再打开工作台。");
            }
            catch { gate.Dispose(); throw; }
        }
#endif

        private static string Argument(string[] args, string name, string fallback)
        {
            for (int index = 0; index < args.Length; index++)
                if (args[index] == name)
                {
                    if (index + 1 >= args.Length || args[index + 1].StartsWith("--", StringComparison.Ordinal))
                        throw new ArgumentException(name + " 缺少参数。");
                    return args[index + 1];
                }
            return fallback;
        }

        private static Assembly ResolveEmbeddedAssembly(object sender, ResolveEventArgs args)
        {
            string name = new AssemblyName(args.Name).Name;
            string resource = name == "Microsoft.Web.WebView2.Core" ? "CodeAgent.WebView2.Core.dll"
                : name == "Microsoft.Web.WebView2.WinForms" ? "CodeAgent.WebView2.WinForms.dll" : null;
            if (resource == null) return null;
            return Assembly.Load(Resource(resource));
        }

        internal static byte[] Resource(string name)
        {
            using (Stream source = Assembly.GetExecutingAssembly().GetManifestResourceStream(name))
            {
                if (source == null) throw new InvalidOperationException(ProductBrand.Name + " 缺少内置组件：" + name);
                using (MemoryStream destination = new MemoryStream()) { source.CopyTo(destination); return destination.ToArray(); }
            }
        }

        internal static string Hash(byte[] bytes)
        {
            using (SHA256 hash = SHA256.Create()) return BitConverter.ToString(hash.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant();
        }

        private static string ExtractNativeLoader()
        {
            byte[] bytes = Resource("CodeAgent.WebView2Loader.dll");
            string digest = Hash(bytes);
#if PLOTLINE_RUST
            string directory = Path.Combine(ProductBrand.RustHome, "desktop", "WebView2Loader", digest);
#else
            string directory = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Code-agent", "Launcher", "WebView2", digest);
#endif
            Directory.CreateDirectory(directory);
            string path = Path.Combine(directory, "WebView2Loader.dll");
            if (File.Exists(path))
            {
                if (Hash(File.ReadAllBytes(path)) != digest)
                    throw new InvalidOperationException("本地运行组件校验失败，请删除后重新打开：" + directory);
            }
            else
            {
                string temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
                File.WriteAllBytes(temporary, bytes);
                try { File.Move(temporary, path); }
                catch (IOException)
                {
                    if (!File.Exists(path) || Hash(File.ReadAllBytes(path)) != digest) throw;
                }
                finally { if (File.Exists(temporary)) File.Delete(temporary); }
            }
            return directory;
        }
    }

    internal static class NativeApplication
    {
        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        internal static void ConfigureForms()
        {
            try { SetProcessDPIAware(); } catch (EntryPointNotFoundException) { }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
        }

        // A separate non-inlined method prevents the CLR from resolving SDK types
        // before Bootstrap has installed the embedded assembly resolver.
        [MethodImpl(MethodImplOptions.NoInlining)]
        internal static int Run(string root, string key, string loaderDirectory, EventWaitHandle activate, string diagnosticsFile, string diagnosticsPort, int diagnosticsExitMs)
        {
            CoreWebView2Environment.SetLoaderDllFolderPath(loaderDirectory);
            LauncherWindow window = new LauncherWindow(root, key, activate, diagnosticsFile, diagnosticsPort, diagnosticsExitMs);
            Application.Run(window);
            // The window is already closed. Give the background logger a
            // short bounded chance to persist the final lifecycle event.
            window.FlushLifecycleLog();
            return 0;
        }
    }

    internal sealed class LauncherWindow : Form
    {
        private readonly string root;
        private readonly string key;
        private readonly string runtimeDirectory;
        private readonly string diagnosticsFile;
        private readonly string diagnosticsPort;
        private readonly int diagnosticsExitMs;
        private readonly string bundledNode;
        private readonly string bundledWebView;
        private readonly EventWaitHandle activate;
        private readonly StartupSurface startup;
        private readonly Label failureText;
        private readonly FlowLayoutPanel failureActions;
        private readonly Panel placeholder;
        private readonly System.Windows.Forms.Timer activationTimer;
        private readonly NativeLifecycleLog lifecycle;
        private readonly System.Threading.Timer heartbeatMonitor;
        private long lastUiHeartbeat;
        private int heartbeatStalled;
        private volatile string lifecyclePhase = "opening";
        private volatile string lastNativeCommand = "none";
        private volatile string lastNativeMenu = "idle";
        private readonly Dictionary<string, long> nativeEventLastLog = new Dictionary<string, long>();
        private bool menubarFocusQueued;
        private int menubarFocusGeneration;
        private System.Windows.Forms.Timer diagnosticsExitTimer;
        private readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 4 * 1024 * 1024 };
        private readonly List<Uri> serviceOrigins = new List<Uri>();
        private readonly List<WorkspaceWindow> workspaces = new List<WorkspaceWindow>();
        private Process controller;
        private NativeProcessLifetime controllerLifetime;
        private DateTime controllerCreated;
        private string handshakePath;
        private string nonce;
        private Uri controllerUrl;
        private Uri workspaceUrl;
        private WebView2 webView;
        private CoreWebView2Environment environment;
        private bool initializing;
        private bool closing;
        private bool permitClose;
        private bool workbenchReady;
        private bool integratedFrame;
        private bool nativeDragRegions;
        private bool clientChromeReady;
        private bool convertingRestoredClientBounds;
        private int nativeSizeState;
        private TaskCompletionSource<bool> closeReply;
        private string closeRequestId;
        private bool closePending;
        private readonly StatusStrip closeStatus;
        private readonly ToolStripStatusLabel closeStatusText;
        private readonly ToolStripButton cancelClose;
        private CancellationTokenSource closeCancellation;
        private TaskCompletionSource<bool> closeFinished;
        private bool exitStarted;
        private bool? closeStartedEnabled;
        internal Func<string, Task<string>> CloseScriptOverride = null;
        internal Action<string> CloseRequestOverride = null;
        internal Func<Task<Dictionary<string, object>>> CloseExitOverride = null;
        internal Func<string, string, bool> CloseDecisionOverride = null;
        internal int CloseExitTimeoutMilliseconds = 90000;
        internal Action<string> DesktopEventOverride = null;
        internal Func<bool> MenubarForegroundOverride = null;

        [DllImport("user32.dll")]
        private static extern bool SetForegroundWindow(IntPtr handle);
        [DllImport("user32.dll")]
        private static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")]
        private static extern IntPtr GetMenu(IntPtr handle);
        [DllImport("user32.dll")]
        private static extern uint InSendMessageEx(IntPtr reserved);
        [DllImport("user32.dll")]
        private static extern bool GetLastInputInfo(ref NativeLastInput information);
        [DllImport("user32.dll")]
        private static extern bool IsWindowEnabled(IntPtr handle);
        [DllImport("user32.dll")]
        private static extern bool IsZoomed(IntPtr handle);
        [DllImport("user32.dll")]
        private static extern uint GetDpiForWindow(IntPtr handle);
        [DllImport("user32.dll")]
        private static extern bool ReleaseCapture();
        [DllImport("user32.dll")]
        private static extern IntPtr SendMessage(IntPtr handle, int message, IntPtr wParam, IntPtr lParam);
        [DllImport("user32.dll")]
        private static extern bool SetWindowPos(IntPtr handle, IntPtr after, int x, int y, int width, int height, uint flags);

        [StructLayout(LayoutKind.Sequential)]
        private struct NativeRect { public int Left, Top, Right, Bottom; }
        [StructLayout(LayoutKind.Sequential)]
        private struct NativeNcCalc { public NativeRect Current, Previous, Client; public IntPtr Position; }
        [StructLayout(LayoutKind.Sequential)]
        private struct NativePoint { public int X, Y; }
        [StructLayout(LayoutKind.Sequential)]
        private struct NativeMinMax { public NativePoint Reserved, MaximumSize, MaximumPosition, MinimumTrackSize, MaximumTrackSize; }
        [StructLayout(LayoutKind.Sequential)]
        private struct NativeLastInput { public uint Size, Tick; }

        internal LauncherWindow(string root, string key, EventWaitHandle activate, string diagnosticsFile, string diagnosticsPort, int diagnosticsExitMs, bool initializeOnShow = true)
        {
            this.root = root;
            this.key = key;
            this.activate = activate;
            this.diagnosticsFile = diagnosticsFile;
            this.diagnosticsPort = diagnosticsPort;
            this.diagnosticsExitMs = diagnosticsExitMs;
            string bundleManifest = Path.Combine(root, "desktop-runtime.json");
            if (File.Exists(bundleManifest))
            {
                Dictionary<string, object> bundle = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(bundleManifest, Encoding.UTF8));
                object schema, node, browser;
                if (!bundle.TryGetValue("schemaVersion", out schema) || Convert.ToInt32(schema) != 1
                    || !bundle.TryGetValue("node", out node) || !bundle.TryGetValue("webview2", out browser))
                    throw new InvalidOperationException("安装包运行环境清单无效，请重新安装。");
#if PLOTLINE_RUST
                object rustHarness;
                if (!bundle.TryGetValue("rustHarness", out rustHarness) || Convert.ToString(rustHarness) != "rust-agent/plotline-engine.exe")
                    throw new InvalidOperationException("Rust 桌面版运行环境清单无效。");
#endif
                bundledNode = ResolveBundledPath(root, Convert.ToString(node), false);
                bundledWebView = ResolveBundledPath(root, Convert.ToString(browser), true);
                if (!File.Exists(Path.Combine(bundledWebView, "msedgewebview2.exe")))
                    throw new InvalidOperationException("安装包缺少内置界面运行环境，请重新安装。");
            }
#if PLOTLINE_RUST
            if (bundledNode == null) throw new InvalidOperationException("Rust 桌面版缺少运行环境清单。");
            runtimeDirectory = Path.Combine(ProductBrand.RustHome, "desktop");
#else
            runtimeDirectory = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Code-agent", "Launcher", key);
#endif
            Directory.CreateDirectory(runtimeDirectory);
            string home = Environment.GetEnvironmentVariable("CODE_AGENT_HOME");
            string logDirectory = bundledNode == null ? Path.Combine(root, "logs")
                : Path.Combine(String.IsNullOrEmpty(home) ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Code-agent", "data") : home, "logs");
            lifecycle = new NativeLifecycleLog(Path.Combine(logDirectory, "native-lifecycle.log"));
            lastUiHeartbeat = Stopwatch.GetTimestamp();
            heartbeatMonitor = new System.Threading.Timer(delegate
            {
                long gap = (Stopwatch.GetTimestamp() - Interlocked.Read(ref lastUiHeartbeat)) * 1000 / Stopwatch.Frequency;
                if (gap >= 10000 && Interlocked.Exchange(ref heartbeatStalled, 1) == 0)
                    lifecycle.Record("ui-heartbeat-stalled", "gapMs=" + gap + " phase=" + lifecyclePhase + " menu=" + lastNativeMenu + " command=" + lastNativeCommand);
                else if (gap < 10000 && Interlocked.Exchange(ref heartbeatStalled, 0) != 0)
                    lifecycle.Record("ui-heartbeat-resumed", "phase=" + lifecyclePhase);
            }, null, 3000, 3000);
            Text = ProductBrand.Name;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(1380, 880);
            MinimumSize = new Size(960, 640);
            AutoScaleDimensions = new SizeF(96F, 96F);
            AutoScaleMode = AutoScaleMode.Dpi;
            Font = new Font("Microsoft YaHei UI", 10);
            BackColor = Color.FromArgb(245, 247, 251);
            // Keep the sizeable/system-menu styles. Only the duplicate caption
            // is removed once the real workbench has its own window controls.
            FormBorderStyle = FormBorderStyle.Sizable;
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }

            placeholder = new Panel { Dock = DockStyle.Fill, BackColor = BackColor };
            startup = new StartupSurface { Dock = DockStyle.Fill };
            startup.ShowStarting();
            failureText = new Label { AutoSize = false, Visible = false, TextAlign = ContentAlignment.MiddleCenter, Dock = DockStyle.Fill, ForeColor = Color.FromArgb(45, 57, 79) };
            failureActions = new FlowLayoutPanel { Visible = false, Dock = DockStyle.Bottom, Height = 84, FlowDirection = FlowDirection.LeftToRight, Padding = new Padding(28, 12, 0, 0) };
            Button retry = new Button { Text = "重试", Width = 100, Height = 36 };
            Button logs = new Button { Text = "打开日志目录", Width = 150, Height = 36 };
            failureActions.Controls.Add(retry);
            failureActions.Controls.Add(logs);
            placeholder.Controls.Add(startup);
            placeholder.Controls.Add(failureText);
            placeholder.Controls.Add(failureActions);
            Controls.Add(placeholder);
            closeStatusText = new ToolStripStatusLabel { Spring = true, TextAlign = ContentAlignment.MiddleLeft };
            cancelClose = new ToolStripButton("取消关闭");
            closeStatus = new StatusStrip { Visible = false, SizingGrip = false, BackColor = Color.FromArgb(235, 241, 255), ForeColor = Color.FromArgb(42, 65, 112), AccessibleName = "退出状态" };
            closeStatus.Items.Add(closeStatusText); closeStatus.Items.Add(cancelClose); Controls.Add(closeStatus);
            cancelClose.Click += delegate { if (closing && !exitStarted && closeCancellation != null) closeCancellation.Cancel(); else if (!closing) closeStatus.Visible = false; };
            retry.Click += async delegate { await InitializeAsync(); };
            logs.Click += delegate { OpenLogDirectory(); };
            Shown += async delegate
            {
                Rectangle area = Screen.FromControl(this).WorkingArea;
                MinimumSize = new Size(Math.Min(MinimumSize.Width, area.Width - 16), Math.Min(MinimumSize.Height, area.Height - 16));
                if (Width > area.Width - 24 || Height > area.Height - 24)
                {
                    Size = new Size(Math.Min(Width, area.Width - 24), Math.Min(Height, area.Height - 24));
                    Location = new Point(area.Left + (area.Width - Width) / 2, area.Top + (area.Height - Height) / 2);
                }
                if (initializeOnShow) await InitializeAsync();
            };
            FormClosing += OnClosingAsync;
            FormClosed += delegate { WriteDiagnostics("closed", null); heartbeatMonitor.Dispose(); };
            Disposed += delegate { heartbeatMonitor.Dispose(); if (activationTimer != null) activationTimer.Dispose(); };
            HandleDestroyed += delegate { menubarFocusQueued = false; menubarFocusGeneration++; };
            Resize += delegate { PublishWindowState(); };
            LocationChanged += delegate { if (workbenchReady) WriteDiagnostics("ready", null); };
            Activated += delegate { RecordNativeEvent("window-activate", null); PublishWindowState(); };
            Deactivate += delegate { RecordNativeEvent("window-deactivate", null); PublishWindowState(); };
            activationTimer = new System.Windows.Forms.Timer { Interval = 300 };
            activationTimer.Tick += delegate
            {
                Interlocked.Exchange(ref lastUiHeartbeat, Stopwatch.GetTimestamp());
                if (!NativeActivationSignal.TryConsume(activate)) return;
                RecordNativeEvent("window-activation-request", "reason=single-instance-signal");
                if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
                Show(); Activate(); SetForegroundWindow(Handle);
            };
            activationTimer.Start();
            WriteDiagnostics("opening", null);
        }

        internal Dictionary<string, object> WindowChromeState()
        {
            Rectangle work = Screen.FromControl(this).WorkingArea;
            return new Dictionary<string, object> {
                { "integratedTitlebar", nativeDragRegions }, { "nativeDragRegions", nativeDragRegions },
                { "maximized", WindowState == FormWindowState.Maximized },
                { "minimized", WindowState == FormWindowState.Minimized },
                { "active", Form.ActiveForm == this }, { "integratedFrame", integratedFrame },
                { "bounds", RectangleState(Bounds) }, { "clientBounds", RectangleState(RectangleToScreen(ClientRectangle)) }, { "clientSize", new Dictionary<string, object> { { "width", ClientSize.Width }, { "height", ClientSize.Height } } },
                { "workingArea", RectangleState(work) }
            };
        }

        private static Dictionary<string, object> RectangleState(Rectangle rectangle)
        {
            return new Dictionary<string, object> { { "x", rectangle.X }, { "y", rectangle.Y }, { "width", rectangle.Width }, { "height", rectangle.Height } };
        }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams parameters = base.CreateParams;
                // Keep THICKFRAME, SYSMENU and MIN/MAX boxes. Removing CAPTION
                // here also informs WinForms' own SizeFromClientSize/restore
                // calculations, so no queued size fix can interrupt a native
                // drag loop or overwrite Windows' cursor-anchored position.
                if (integratedFrame) parameters.Style &= ~0x00C00000;
                return parameters;
            }
        }

        public new FormWindowState WindowState
        {
            get { return base.WindowState; }
            set
            {
                bool previous = convertingRestoredClientBounds;
                if (integratedFrame && value == FormWindowState.Normal && base.WindowState != FormWindowState.Normal) convertingRestoredClientBounds = true;
                try { base.WindowState = value; }
                finally { convertingRestoredClientBounds = previous; }
            }
        }

        protected override void SetBoundsCore(int x, int y, int width, int height, BoundsSpecified specified)
        {
            // Form's private restore converter adds a symmetric native frame to
            // its saved client height. Match our top-only client extension in
            // that same synchronous conversion, without repairing location or
            // posting a later bounds change into the native move loop.
            if (integratedFrame && convertingRestoredClientBounds && (specified & BoundsSpecified.Height) != 0 && width == Width)
            {
                int topInset = base.SizeFromClientSize(Size.Empty).Height / 2;
                if (topInset > 0 && height == Height + topInset) height -= topInset;
            }
            base.SetBoundsCore(x, y, width, height, specified);
        }

        internal Dictionary<string, object> WindowChromeAction(string method)
        {
            if (method == "window-state")
            {
                clientChromeReady = true;
                if (workbenchReady) SetIntegratedFrame(true);
            }
            if (method == "window-minimize") WindowState = FormWindowState.Minimized;
            else if (method == "window-toggle-maximize")
                WindowState = WindowState == FormWindowState.Maximized ? FormWindowState.Normal : FormWindowState.Maximized;
            else if (method == "window-close")
            {
                // The normal FormClosing path flushes/checks editor drafts and
                // retains the existing cancellation and service-exit behavior.
                BeginInvoke((Action)delegate { Close(); });
            }
            else if (method == "window-drag")
            {
                // Native dragging enters a nested message loop. Let the
                // WebView2 callback return before entering that loop.
                BeginInvoke((Action)delegate
                {
                    if (closing || IsDisposed) return;
                    ReleaseCapture();
                    SendMessage(Handle, 0x00A1, new IntPtr(2), IntPtr.Zero); // WM_NCLBUTTONDOWN / HTCAPTION
                });
            }
            else if (method != "window-state") throw new InvalidOperationException("不支持的窗口操作。");
            PublishWindowState();
            return WindowChromeState();
        }

        internal Task<Dictionary<string, object>> QueueWindowChromeActionAsync(string method)
        {
            // WebView2 invokes host callbacks on its STA. Native window changes
            // may enter a modal Windows message loop; run them only after that
            // callback has returned, including the initial frame-style change.
            TaskCompletionSource<Dictionary<string, object>> completion = new TaskCompletionSource<Dictionary<string, object>>(TaskCreationOptions.RunContinuationsAsynchronously);
            EventHandler destroyed = null;
            destroyed = delegate
            {
                HandleDestroyed -= destroyed;
                completion.TrySetException(new InvalidOperationException("窗口已关闭。"));
            };
            HandleDestroyed += destroyed;
            try
            {
                BeginInvoke((Action)delegate
                {
                    HandleDestroyed -= destroyed;
                    if (completion.Task.IsCompleted) return;
                    try
                    {
                        if (closing || IsDisposed || Disposing) throw new InvalidOperationException("应用正在退出，请稍候。");
                        completion.TrySetResult(WindowChromeAction(method));
                    }
                    catch (Exception error) { completion.TrySetException(error); }
                });
            }
            catch (Exception error) { HandleDestroyed -= destroyed; completion.TrySetException(error); }
            return completion.Task;
        }

        private void PublishWindowState()
        {
            if (closing || IsDisposed || webView == null || webView.CoreWebView2 == null) return;
            try { webView.CoreWebView2.PostWebMessageAsJson(json.Serialize(new Dictionary<string, object> {
                { "channel", "code-agent-desktop" }, { "event", "window-state" }, { "state", WindowChromeState() }
            })); }
            catch (InvalidOperationException) { }
            if (workbenchReady) WriteDiagnostics("ready", null);
        }

        internal void SetIntegratedFrame(bool enabled)
        {
            enabled = enabled && nativeDragRegions;
            if (integratedFrame == enabled) return;
            integratedFrame = enabled;
            if (IsHandleCreated) UpdateStyles();
            if (IsHandleCreated) SetWindowPos(Handle, IntPtr.Zero, 0, 0, 0, 0, 0x0037); // FRAMECHANGED/NOMOVE/NOSIZE/NOZORDER/NOACTIVATE
            PublishWindowState();
        }

        protected override void WndProc(ref Message message)
        {
            if (message.Msg == 0x0112) // WM_SYSCOMMAND
            {
                long command = message.WParam.ToInt64() & 0xfff0;
                if (command == 0xf100) // SC_KEYMENU; do not record text/mnemonic keys.
                {
                    string source = message.LParam == IntPtr.Zero ? "bare" : message.LParam.ToInt64() == 0x20 ? "space" : "other";
                    bool redirect = ShouldRedirectBareKeyMenu(message.LParam);
                    lastNativeCommand = "keymenu:" + source + (redirect ? ":web" : ":native");
                    RecordNativeEvent("keymenu-" + source, "route=" + (redirect ? "web" : "native"));
                    if (redirect)
                    {
                        // The integrated window has a web menubar, not a
                        // native application menu for bare Alt/F10 activation.
                        // Alt+Space and all other system commands stay native.
                        QueueMenubarFocus();
                        message.Result = IntPtr.Zero;
                        return;
                    }
                }
                else lastNativeCommand = command == 0xf060 ? "close" : command == 0xf010 ? "move" : command == 0xf000 ? "size"
                    : command == 0xf020 ? "minimize" : command == 0xf030 ? "maximize" : command == 0xf120 ? "restore" : "other";
            }
            if (message.Msg == 0x0211 || message.Msg == 0x0212) // WM_ENTERMENULOOP / WM_EXITMENULOOP
            {
                lastNativeMenu = message.Msg == 0x0211 ? "entered" : "exited";
                RecordNativeEvent("menu-" + lastNativeMenu, null);
            }
            if (integratedFrame && message.Msg == 0x0084 && !IsZoomed(Handle)) // WM_NCHITTEST
            {
                long packed = message.LParam.ToInt64();
                Point pointer = new Point(unchecked((short)(packed & 0xffff)), unchecked((short)((packed >> 16) & 0xffff)));
                int hit = IntegratedTopResizeHit(Bounds, pointer, NativeWindowDpi());
                if (hit != 0) { message.Result = new IntPtr(hit); return; }
            }
            if (integratedFrame && message.Msg == 0x0083 && message.LParam != IntPtr.Zero) // WM_NCCALCSIZE
            {
                bool full = message.WParam != IntPtr.Zero;
                NativeRect before = full ? ((NativeNcCalc)Marshal.PtrToStructure(message.LParam, typeof(NativeNcCalc))).Current
                    : (NativeRect)Marshal.PtrToStructure(message.LParam, typeof(NativeRect));
                base.WndProc(ref message);
                NativeRect client = full ? ((NativeNcCalc)Marshal.PtrToStructure(message.LParam, typeof(NativeNcCalc))).Current
                    : (NativeRect)Marshal.PtrToStructure(message.LParam, typeof(NativeRect));
                // The restored THICKFRAME otherwise paints a blank sizing band
                // above the web titlebar. Extend only its top; native side and
                // bottom borders and the system's restore geometry stay intact.
                if (IsZoomed(Handle)) client = before;
                else client.Top = before.Top;
                if (full)
                {
                    NativeNcCalc calculated = (NativeNcCalc)Marshal.PtrToStructure(message.LParam, typeof(NativeNcCalc));
                    calculated.Current = client; Marshal.StructureToPtr(calculated, message.LParam, false);
                }
                else Marshal.StructureToPtr(client, message.LParam, false);
                message.Result = IntPtr.Zero;
                return;
            }
            bool previousConversion = convertingRestoredClientBounds;
            if (integratedFrame && message.Msg == 0x0112) // WM_SYSCOMMAND
            {
                long command = message.WParam.ToInt64() & 0xfff0;
                if (command == 0xf120 || command == 0xf010 && IsZoomed(Handle)) convertingRestoredClientBounds = true; // SC_RESTORE / maximized SC_MOVE
            }
            if (message.Msg == 0x0005) // WM_SIZE
            {
                int nextState = message.WParam.ToInt32();
                if (integratedFrame && nextState == 0 && nativeSizeState != 0) convertingRestoredClientBounds = true;
                nativeSizeState = nextState;
            }
            try { base.WndProc(ref message); }
            finally { convertingRestoredClientBounds = previousConversion; }
            if (integratedFrame && message.Msg == 0x0024 && message.LParam != IntPtr.Zero) // WM_GETMINMAXINFO
            {
                NativeMinMax limits = (NativeMinMax)Marshal.PtrToStructure(message.LParam, typeof(NativeMinMax));
                Screen screen = Screen.FromHandle(Handle);
                Rectangle work = screen.WorkingArea, monitor = screen.Bounds;
                limits.MaximumPosition.X = work.Left - monitor.Left;
                limits.MaximumPosition.Y = work.Top - monitor.Top;
                limits.MaximumSize.X = work.Width;
                limits.MaximumSize.Y = work.Height;
                Marshal.StructureToPtr(limits, message.LParam, false);
            }
        }

        internal bool ShouldRedirectBareKeyMenu(IntPtr parameter)
        {
            return parameter == IntPtr.Zero && integratedFrame && Menu == null && MainMenuStrip == null
                && IsHandleCreated && GetMenu(Handle) == IntPtr.Zero;
        }

        private void QueueMenubarFocus()
        {
            if (menubarFocusQueued || closing || IsDisposed || Disposing || !IsHandleCreated || !IsMenubarForeground()) return;
            menubarFocusQueued = true;
            int generation = ++menubarFocusGeneration;
            try
            {
                BeginInvoke((Action)delegate
                {
                    if (generation != menubarFocusGeneration) return;
                    menubarFocusQueued = false;
                    if (closing || IsDisposed || Disposing || !ShouldRedirectBareKeyMenu(IntPtr.Zero) || !IsMenubarForeground()) return;
                    if (DesktopEventOverride != null) { DesktopEventOverride("focus-menubar"); return; }
                    if (webView == null || webView.IsDisposed || webView.CoreWebView2 == null) return;
                    try { webView.CoreWebView2.PostWebMessageAsJson(json.Serialize(new Dictionary<string, object> {
                        { "channel", "code-agent-desktop" }, { "event", "focus-menubar" }
                    })); }
                    catch (InvalidOperationException) { }
                });
            }
            catch (InvalidOperationException) { menubarFocusQueued = false; }
        }

        private bool IsMenubarForeground()
        {
            return MenubarForegroundOverride != null ? MenubarForegroundOverride() : GetForegroundWindow() == Handle;
        }

        private void RecordNativeEvent(string kind, string detail)
        {
            if (lifecycle == null) return; // WndProc can run during Form construction.
            long now = Stopwatch.GetTimestamp(), previous;
            // Fixed event categories, at most two records/category/second.
            // State snapshots above remain current even when a log is limited.
            if (nativeEventLastLog.TryGetValue(kind, out previous) && now - previous < Stopwatch.Frequency / 2) return;
            nativeEventLastLog[kind] = now;
            NativeLastInput input = new NativeLastInput { Size = (uint)Marshal.SizeOf(typeof(NativeLastInput)) };
            string idle = GetLastInputInfo(ref input) ? unchecked((uint)Environment.TickCount - input.Tick).ToString() : "unknown";
            lifecycle.Record(kind, (String.IsNullOrEmpty(detail) ? "" : detail + " ")
                + "foreground=" + (IsHandleCreated && GetForegroundWindow() == Handle) + " inSend=" + InSendMessageEx(IntPtr.Zero)
                + "inputIdleMs=" + idle);
        }

        internal static int IntegratedTopResizeHit(Rectangle bounds, Point pointer, int dpi)
        {
            int grip = Math.Max(1, (int)Math.Ceiling(8.0 * Math.Max(96, dpi) / 96.0));
            if (pointer.Y < bounds.Top || pointer.Y >= bounds.Top + grip || pointer.X < bounds.Left || pointer.X >= bounds.Right) return 0;
            if (pointer.X < bounds.Left + grip) return 13; // HTTOPLEFT
            if (pointer.X >= bounds.Right - grip) return 14; // HTTOPRIGHT
            return 12; // HTTOP
        }

        private int NativeWindowDpi()
        {
            try { uint dpi = GetDpiForWindow(Handle); if (dpi > 0) return (int)dpi; }
            catch (EntryPointNotFoundException) { }
            return DeviceDpi;
        }

        private async Task InitializeAsync()
        {
            if (initializing || closing || IsDisposed) return;
            initializing = true;
            failureActions.Visible = false;
            failureText.Visible = false;
            startup.ShowStarting();
            startup.Visible = true;
            placeholder.Visible = true;
            placeholder.BringToFront();
            workbenchReady = false;
            clientChromeReady = false;
            SetIntegratedFrame(false);
            string failureMessage = null;
            try
            {
                if (ControllerIsRunning(controller) && controllerUrl != null)
                    try { await DesktopRpcAsync("exit", null); } catch (Exception) { }
                await StopFailedControllerAsync();
                controllerUrl = null;
                workspaceUrl = null;
                serviceOrigins.Clear();
                if (webView != null) { Stage("webview-dispose-start"); Controls.Remove(webView); webView.Dispose(); webView = null; Stage("webview-dispose-complete"); }
                if (bundledWebView == null)
                {
                    string runtimeVersion;
                    try { runtimeVersion = CoreWebView2Environment.GetAvailableBrowserVersionString(); }
                    catch (WebView2RuntimeNotFoundException) { throw new InvalidOperationException("未找到 Microsoft Edge WebView2 运行组件。请安装 WebView2 Runtime 后点击重试。"); }
                    if (String.IsNullOrEmpty(runtimeVersion)) throw new InvalidOperationException("未找到 Microsoft Edge WebView2 运行组件。请安装 WebView2 Runtime 后点击重试。");
                }

                nonce = Guid.NewGuid().ToString("N");
                handshakePath = Path.Combine(runtimeDirectory, "handshake-" + nonce + ".json");
                ProcessStartInfo info = new ProcessStartInfo
                {
                    FileName = bundledNode ?? ResolveNode(),
                    Arguments = Quote(Path.Combine(root, "bin", "code-agent-desktop-service.mjs")) + " --root " + Quote(root)
                        + " --handshake-file " + Quote(handshakePath) + " --parent-pid " + Process.GetCurrentProcess().Id
                        + " --nonce " + nonce,
                    WorkingDirectory = root,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    WindowStyle = ProcessWindowStyle.Hidden,
                    RedirectStandardInput = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    StandardOutputEncoding = Encoding.UTF8,
                    StandardErrorEncoding = Encoding.UTF8
                };
                if (bundledNode != null)
                {
                    info.EnvironmentVariables["CODE_AGENT_NODE"] = bundledNode;
                    if (String.IsNullOrEmpty(info.EnvironmentVariables["CODE_AGENT_HOME"]))
                        info.EnvironmentVariables["CODE_AGENT_HOME"] = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Code-agent", "data");
                }
                controller = new Process { StartInfo = info, EnableRaisingEvents = true };
                NativeProcessLifetime lifetime = new NativeProcessLifetime(controller);
                controllerLifetime = lifetime;
                controller.OutputDataReceived += OnControllerOutput;
                controller.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs args) { if (args.Data != null) AppendHostLog(args.Data); };
                controller.Exited += delegate(object sender, EventArgs args)
                {
                    // This ticket belongs to one process. A late event from a
                    // previous controller cannot mark its replacement exited.
                    lifetime.MarkExited();
                    Process ended = (Process)sender;
                    Task.Run(delegate
                    {
                        try { lifecycle.Record("controller-exited", "pid=" + ended.Id + " exitCode=" + ended.ExitCode); }
                        catch (InvalidOperationException) { lifecycle.Record("controller-exited", null); }
                    });
                };
                Stage("controller-start");
                if (!controller.Start()) throw new InvalidOperationException("无法启动本地服务控制程序。");
                lifetime.MarkStarted();
                Stage("controller-started");
                controllerCreated = controller.StartTime;
                controller.BeginOutputReadLine();
                controller.BeginErrorReadLine();
                // A blank browser can initialize while Node starts. Configure the
                // bridge and navigate only after validating this controller's origins.
                await Task.WhenAll(CompleteHandshakeAsync(controller, handshakePath), InitializeBlankWebViewAsync());
                if (permitClose || IsDisposed || Disposing) return;
                ConfigureWebView(webView, true);
                await webView.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync("window.__CODE_AGENT_DESKTOP__={integrated:true,integratedTitlebar:" + (nativeDragRegions ? "true" : "false") + ",nativeDragRegions:" + (nativeDragRegions ? "true" : "false") + "};document.addEventListener('DOMContentLoaded',function(){document.documentElement.dataset.desktop='true';});");
                WebView2 navigatedView = webView;
                webView.CoreWebView2.NavigationCompleted += delegate(object sender, CoreWebView2NavigationCompletedEventArgs args)
                {
                    bool succeeded = args.IsSuccess;
                    string failure = args.WebErrorStatus.ToString();
                    // The ready transition also changes native frame styles.
                    // Snapshot COM event values and leave the callback first.
                    try
                    {
                        BeginInvoke((Action)(async delegate
                        {
                            if (!await CanResumeWorkspaceAsync() || webView == null || webView.IsDisposed || !ReferenceEquals(webView, navigatedView)) return;
                            if (succeeded)
                            {
                                Uri current;
                                if (!Uri.TryCreate(webView.CoreWebView2.Source, UriKind.Absolute, out current) || !SameOrigin(current, workspaceUrl)) return;
                                workbenchReady = true;
                                placeholder.Visible = false;
                                webView.BringToFront();
                                if (clientChromeReady) SetIntegratedFrame(true);
                                WriteDiagnostics("ready", null);
                                if (diagnosticsExitMs > 0 && diagnosticsExitTimer == null)
                                {
                                    diagnosticsExitTimer = new System.Windows.Forms.Timer { Interval = diagnosticsExitMs };
                                    diagnosticsExitTimer.Tick += delegate { diagnosticsExitTimer.Stop(); Close(); };
                                    diagnosticsExitTimer.Start();
                                }
                            }
                            else ShowFailure("工作台加载失败：" + failure);
                        }));
                    }
                    catch (InvalidOperationException) { }
                };
                await WaitForWorkspaceAsync();
                if (await CanResumeWorkspaceAsync()) webView.CoreWebView2.Navigate(workspaceUrl.AbsoluteUri);
            }
            catch (Exception error) { failureMessage = error.Message; }
            finally { initializing = false; }
            if (failureMessage != null && await CanResumeWorkspaceAsync()) ShowFailure(failureMessage);
        }

        private async Task CompleteHandshakeAsync(Process owned, string file)
        {
            Stage("controller-handshake");
            Dictionary<string, object> handshake = await Task.Run(async delegate
            {
                Stopwatch elapsed = Stopwatch.StartNew();
                while (elapsed.ElapsedMilliseconds < 30000)
                {
                    if (owned.HasExited) throw new InvalidOperationException("本地服务控制程序已退出，请查看日志后重试。");
                    if (File.Exists(file))
                    {
                        string content = File.ReadAllText(file, Encoding.UTF8);
                        if (content.Length > 65536) throw new InvalidOperationException("应用服务握手数据无效。");
                        return new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(content);
                    }
                    await Task.Delay(100);
                }
                throw new TimeoutException("应用服务准备超时，请查看日志后重试。");
            });
            if (permitClose || IsDisposed || Disposing) return;
            ValidateHandshake(handshake);
            Stage("controller-handshake-complete");
            File.Delete(file);
        }

        private async Task InitializeBlankWebViewAsync()
        {
            CoreWebView2EnvironmentOptions options = new CoreWebView2EnvironmentOptions();
            if (!String.IsNullOrEmpty(diagnosticsPort))
            {
                int port;
                if (!Int32.TryParse(diagnosticsPort, out port) || port < 1024 || port > 65535) throw new ArgumentException("诊断端口无效。");
                options.AdditionalBrowserArguments = "--remote-debugging-address=127.0.0.1 --remote-debugging-port=" + port;
            }
            Stage("webview-environment-start");
            environment = await CoreWebView2Environment.CreateAsync(bundledWebView, Path.Combine(runtimeDirectory, "WebView2Profile"), options);
            if (permitClose || IsDisposed || Disposing) return;
            environment.BrowserProcessExited += delegate(object sender, CoreWebView2BrowserProcessExitedEventArgs args)
            {
                lifecycle.Record("browser-process-exited", "pid=" + args.BrowserProcessId + " kind=" + args.BrowserProcessExitKind);
            };
            Stage("webview-initialize");
            webView = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = BackColor };
            Controls.Add(webView);
            placeholder.BringToFront();
            await webView.EnsureCoreWebView2Async(environment);
            if (!permitClose && !IsDisposed && !Disposing) Stage("webview-initialized");
        }

        private void ValidateHandshake(Dictionary<string, object> handshake)
        {
            object value;
            if (!handshake.TryGetValue("nonce", out value) || !String.Equals(Convert.ToString(value), nonce, StringComparison.Ordinal)
                || !handshake.TryGetValue("pid", out value) || Convert.ToInt32(value) != controller.Id
                || !handshake.TryGetValue("root", out value) || !String.Equals(Path.GetFullPath(Convert.ToString(value)).TrimEnd('\\'), root.TrimEnd('\\'), StringComparison.OrdinalIgnoreCase)
                || !handshake.TryGetValue("url", out value)) throw new InvalidOperationException("应用服务进程身份校验失败。");
            Uri address;
            if (!Uri.TryCreate(Convert.ToString(value), UriKind.Absolute, out address) || address.Scheme != "http" || address.Host != "127.0.0.1"
                || !String.IsNullOrEmpty(address.UserInfo) || address.AbsolutePath != "/" || !String.IsNullOrEmpty(address.Query) || !String.IsNullOrEmpty(address.Fragment))
                throw new InvalidOperationException("应用服务返回了无效的本机地址。");
            controllerUrl = address;
            serviceOrigins.Clear();
            // Only the two local origins supplied by this verified controller
            // may become workbench windows, including isolated installed ports.
            object urls;
            if (handshake.TryGetValue("serviceUrls", out urls))
            {
                System.Collections.IEnumerable list = urls as System.Collections.IEnumerable;
                if (list != null) foreach (object entry in list)
                {
                    Uri uri;
                    if (Uri.TryCreate(Convert.ToString(entry), UriKind.Absolute, out uri) && IsLocalService(uri)
                        && uri.AbsolutePath == "/" && String.IsNullOrEmpty(uri.Query) && String.IsNullOrEmpty(uri.Fragment)
                        && !serviceOrigins.Exists(existing => SameOrigin(existing, uri))) serviceOrigins.Add(uri);
                }
            }
            if (serviceOrigins.Count != 2) throw new InvalidOperationException("应用服务地址清单无效。");
            if (!handshake.TryGetValue("workspaceUrl", out value)
                || !Uri.TryCreate(Convert.ToString(value), UriKind.Absolute, out workspaceUrl)
                || !AllowedService(workspaceUrl) || !SameOrigin(workspaceUrl, serviceOrigins[1]) || workspaceUrl.AbsolutePath != "/"
                || !String.IsNullOrEmpty(workspaceUrl.Query) || !String.IsNullOrEmpty(workspaceUrl.Fragment))
                throw new InvalidOperationException("工作台地址校验失败。");
        }

        private async Task<Dictionary<string, object>> DesktopRpcAsync(string method, object parameters, int timeoutMilliseconds = 185000, CancellationToken cancellation = default(CancellationToken))
        {
            // Process.HasExited calls WaitHandle.WaitOne even for a zero-timeout
            // poll. On this UI STA that can pump COM while Windows is in a menu
            // loop. Only consume the event-backed lifetime state here.
            if (controllerUrl == null || !ControllerIsRunning(controller)) throw new InvalidOperationException("应用服务管理进程已退出，请重新打开 " + ProductBrand.Name + "。");
            using (DesktopRpcClient client = new DesktopRpcClient())
            {
                client.Encoding = Encoding.UTF8;
                client.Headers[HttpRequestHeader.ContentType] = "application/json; charset=utf-8";
                client.Headers["X-Desktop-Token"] = nonce;
                string body = json.Serialize(new Dictionary<string, object> { { "method", method }, { "params", parameters ?? new Dictionary<string, object>() } });
                WebException failure;
                try
                {
                    string response = await NativeAsyncDeadline.Run(client.UploadStringTaskAsync(new Uri(controllerUrl, "api/desktop/rpc"), "POST", body), timeoutMilliseconds,
                        "应用服务暂未响应，请检查运行状态后重试。", client.CancelAsync, cancellation);
                    return json.Deserialize<Dictionary<string, object>>(response);
                }
                catch (WebException error) { failure = error; }
                // C# 5 cannot await in a catch body. Process only the captured
                // HTTP failure here; successful-response JSON errors still
                // propagate normally instead of entering this recovery path.
                {
                    if (failure.Response != null)
                    {
                        WebResponse response = failure.Response;
                        int responseClosed = 0;
                        Action closeResponse = delegate
                        {
                            if (Interlocked.Exchange(ref responseClosed, 1) != 0) return;
                            try { response.Close(); } catch (Exception) { }
                        };
                        try
                        {
                            // Error headers can arrive before a slow or missing
                            // body. Never synchronously read it on the UI thread
                            // after the upload task's deadline has already ended.
                            string text = await NativeResponseBody.ReadAsync(response.GetResponseStream(), 16 * 1024, 2000,
                                cancellation, closeResponse);
                            try
                            {
                                Dictionary<string, object> data = json.Deserialize<Dictionary<string, object>>(text);
                                object message;
                                if (data != null && data.TryGetValue("error", out message)) throw new InvalidOperationException(Convert.ToString(message));
                            }
                            catch (ArgumentException) { }
                        }
                        catch (OperationCanceledException) { throw; }
                        catch (TimeoutException) { throw new InvalidOperationException("应用服务返回了错误，但错误详情读取超时。请检查运行状态和日志，避免重复提交。"); }
                        catch (IOException) { }
                        finally
                        {
                            // Also cover a failure obtaining the stream, or a
                            // stream whose own Dispose is slow. Never close a
                            // network response synchronously on the UI thread.
                            Task.Run(closeResponse);
                        }
                    }
                    throw new InvalidOperationException("无法连接应用服务管理进程：" + failure.Message);
                }
            }
        }

        private async Task WaitForWorkspaceAsync()
        {
            Stopwatch elapsed = Stopwatch.StartNew();
            Stage("workspace-readiness");
            while (elapsed.ElapsedMilliseconds < 120000)
            {
                elapsed.Stop();
                if (!await CanResumeWorkspaceAsync()) return;
                elapsed.Start();
                int remaining = (int)Math.Max(1, 120000 - elapsed.ElapsedMilliseconds);
                Dictionary<string, object> state = await DesktopRpcAsync("status", null, remaining);
                if (permitClose || IsDisposed || Disposing) return;
                if (closing) continue;
                object value;
                Dictionary<string, object> operation = state.TryGetValue("operation", out value) ? value as Dictionary<string, object> : null;
                if (operation != null && operation.TryGetValue("state", out value) && Convert.ToString(value) == "failed")
                    throw new InvalidOperationException(Convert.ToString(operation["message"]));
                int healthy = 0;
                bool backendReady = false, frontendReady = false;
                System.Collections.IEnumerable services = state.TryGetValue("services", out value) ? value as System.Collections.IEnumerable : null;
                if (services != null) foreach (object item in services)
                {
                    Dictionary<string, object> service = item as Dictionary<string, object>;
                    if (service == null || !service.TryGetValue("state", out value) || Convert.ToString(value) != "healthy") continue;
                    healthy++;
                    if (!service.TryGetValue("id", out value)) continue;
                    string id = Convert.ToString(value);
                    if (id == "backend") backendReady = true;
                    if (id == "frontend") frontendReady = true;
                }
                Dictionary<string, object> desktop = state.TryGetValue("desktop", out value) ? value as Dictionary<string, object> : null;
                bool settled = desktop == null || !desktop.TryGetValue("ready", out value) || Convert.ToBoolean(value);
                startup.ShowServices(backendReady, frontendReady);
                if (healthy == 2 && settled) return;
                remaining = (int)Math.Max(0, 120000 - elapsed.ElapsedMilliseconds);
                int interval = elapsed.ElapsedMilliseconds < 10000 ? 150 : 500;
                if (remaining > 0) await Task.Delay(Math.Min(interval, remaining));
            }
            throw new TimeoutException("工作台准备超时。可重试启动，或打开日志查看原因。");
        }

        private async Task<bool> CanResumeWorkspaceAsync()
        {
            // Closing can still be declined while the controller is starting.
            // Let the original startup resume once that decision is known.
            while (closeFinished != null)
                if (!await closeFinished.Task) return false;
            return !permitClose && !IsDisposed && !Disposing;
        }

        private static bool IsLocalService(Uri uri)
        {
            return uri.Scheme == "http" && uri.Host == "127.0.0.1" && String.IsNullOrEmpty(uri.UserInfo) && uri.Port >= 1024 && uri.Port <= 65535;
        }

        private static bool SameOrigin(Uri left, Uri right)
        {
            return left != null && right != null && left.Scheme == right.Scheme && left.Host == right.Host && left.Port == right.Port && String.IsNullOrEmpty(left.UserInfo);
        }

        private bool AllowedService(Uri uri)
        {
            foreach (Uri service in serviceOrigins) if (SameOrigin(uri, service)) return true;
            return false;
        }

        private void ConfigureWebView(WebView2 view, bool primary)
        {
            CoreWebView2 core = view.CoreWebView2;
            core.ProcessFailed += delegate(object sender, CoreWebView2ProcessFailedEventArgs args)
            {
                lifecycle.Record("webview-process-failed", "primary=" + primary + " kind=" + args.ProcessFailedKind);
                // Do not reload here: an unresponsive renderer may hold
                // unsaved editor content and may still recover on its own.
            };
            core.Settings.AreDevToolsEnabled = !String.IsNullOrEmpty(diagnosticsPort);
            core.Settings.AreDefaultContextMenusEnabled = false;
            core.Settings.IsStatusBarEnabled = false;
            core.Settings.AreBrowserAcceleratorKeysEnabled = false;
            // Set before navigation: WebView2's CSS caption regions preserve
            // native move/double-click/system-menu behavior inside the web UI.
            if (primary)
            {
                try { core.Settings.IsNonClientRegionSupportEnabled = true; nativeDragRegions = true; }
                catch (NotImplementedException) { nativeDragRegions = false; }
            }
            core.NewWindowRequested += delegate(object sender, CoreWebView2NewWindowRequestedEventArgs args)
            {
                args.Handled = true;
                QueueOpenWorkspace(args.Uri);
            };
            core.NavigationStarting += delegate(object sender, CoreWebView2NavigationStartingEventArgs args)
            {
                if (args.Uri == "about:blank") return;
                Uri target;
                if (!Uri.TryCreate(args.Uri, UriKind.Absolute, out target)) { args.Cancel = true; return; }
                if (primary && SameOrigin(target, workspaceUrl)) return;
                if (!primary && AllowedService(target)) return;
                args.Cancel = true;
                if (AllowedService(target)) QueueOpenWorkspace(target.AbsoluteUri);
            };
            core.WebMessageReceived += async delegate(object sender, CoreWebView2WebMessageReceivedEventArgs args)
            {
                if (!primary) return;
                Uri source;
                if (!Uri.TryCreate(args.Source, UriKind.Absolute, out source) || !SameOrigin(source, workspaceUrl)) return;
                string id = null;
                try
                {
                    if (args.WebMessageAsJson.Length > 32768) return;
                    Dictionary<string, object> message = json.Deserialize<Dictionary<string, object>>(args.WebMessageAsJson);
                    object value;
                    if (!message.TryGetValue("channel", out value) || Convert.ToString(value) != "code-agent-desktop"
                        || !message.TryGetValue("id", out value)) return;
                    id = Convert.ToString(value);
                    if (String.IsNullOrEmpty(id) || id.Length > 96 || !message.TryGetValue("method", out value)) return;
                    string method = Convert.ToString(value);
                    Dictionary<string, object> parameters = message.TryGetValue("params", out value) ? value as Dictionary<string, object> : null;
                    if (method == "close-pending")
                    {
                        AcknowledgeClosePending(id);
                        return;
                    }
                    if (method == "close-response")
                    {
                        if (closeReply != null && id == closeRequestId && parameters != null && parameters.TryGetValue("allow", out value) && value is bool)
                            closeReply.TrySetResult((bool)value);
                        return;
                    }
                    if (closing) throw new InvalidOperationException("应用正在退出，请稍候。");
                    if (method == "window-state" || method == "window-minimize" || method == "window-toggle-maximize"
                        || method == "window-drag" || method == "window-close")
                    {
                        ReplyDesktop(core, id, await QueueWindowChromeActionAsync(method), null); return;
                    }
                    if (method == "open-local-browser")
                    {
                        if (!String.Equals(source.AbsolutePath, workspaceUrl.AbsolutePath, StringComparison.Ordinal))
                            throw new InvalidOperationException("请从工作台打开本机服务。");
                        string address = parameters != null && parameters.TryGetValue("url", out value) ? value as string : null;
                        Uri browserTarget;
                        if (String.IsNullOrEmpty(address) || address.Length > 4096 || !Uri.TryCreate(address, UriKind.Absolute, out browserTarget)
                            || (browserTarget.Scheme != Uri.UriSchemeHttp && browserTarget.Scheme != Uri.UriSchemeHttps)
                            || !String.IsNullOrEmpty(browserTarget.UserInfo) || !IsLocalBrowserHost(browserTarget))
                            throw new InvalidOperationException("请输入本机服务的 HTTP 或 HTTPS 地址。");
                        Process.Start(new ProcessStartInfo { FileName = browserTarget.AbsoluteUri, UseShellExecute = true });
                        ReplyDesktop(core, id, new Dictionary<string, object> { { "opened", true } }, null);
                        return;
                    }
                    if (method != "status" && method != "action" && method != "logs" && method != "exit")
                        throw new InvalidOperationException("不支持的桌面操作。");
                    if (method == "exit")
                    {
                        ReplyDesktop(core, id, new Dictionary<string, object> { { "closing", true } }, null);
                        BeginInvoke((Action)delegate { if (!IsDisposed && !Disposing) Close(); }); return;
                    }
                    Dictionary<string, object> result = await DesktopRpcAsync(method, parameters);
                    ReplyDesktop(core, id, result, null);
                    object action, target;
                    if (method == "action" && parameters != null && parameters.TryGetValue("action", out action) && Convert.ToString(action) == "restart"
                        && parameters.TryGetValue("target", out target) && (Convert.ToString(target) == "all" || Convert.ToString(target) == "frontend"))
                    {
                        await WaitForWorkspaceAsync();
                        if (await CanResumeWorkspaceAsync()) core.Reload();
                    }
                }
                catch (ArgumentException) { }
                catch (Exception error) { if (id != null) ReplyDesktop(core, id, null, error.Message); }
            };
            core.DownloadStarting += delegate(object sender, CoreWebView2DownloadStartingEventArgs args)
            {
                // WebView2 callbacks must return before entering modal UI.
                // Hold the download through a deferral while the queued dialog
                // runs on the next WinForms message-pump turn.
                CoreWebView2Deferral deferral;
                try { deferral = args.GetDeferral(); }
                catch (Exception) { try { args.Cancel = true; } catch (Exception) { } return; }
                bool completed = false;
                EventHandler cancelOnDisposal = null;
                Action complete = delegate
                {
                    if (completed) return;
                    completed = true;
                    view.Disposed -= cancelOnDisposal;
                    Disposed -= cancelOnDisposal;
                    HandleDestroyed -= cancelOnDisposal;
                    try { deferral.Complete(); } catch (Exception) { }
                };
                Action cancelDownload = delegate
                {
                    try { args.Cancel = true; } catch (Exception) { }
                    finally { complete(); }
                };
                // BeginInvoke work may be discarded if its handle is destroyed
                // before it runs; those paths must release the deferral too.
                cancelOnDisposal = delegate { cancelDownload(); };
                view.Disposed += cancelOnDisposal;
                Disposed += cancelOnDisposal;
                HandleDestroyed += cancelOnDisposal;
                try
                {
                    BeginInvoke((Action)delegate
                    {
                        if (completed) return;
                        try
                        {
                            if (closing || IsDisposed || Disposing || view.IsDisposed) { args.Cancel = true; return; }
                            using (SaveFileDialog dialog = new SaveFileDialog())
                            {
                                dialog.Title = "保存文件";
                                dialog.FileName = Path.GetFileName(args.ResultFilePath);
                                dialog.Filter = "所有文件|*.*";
                                if (dialog.ShowDialog(this) != DialogResult.OK || completed || closing || IsDisposed || Disposing || view.IsDisposed) { args.Cancel = true; return; }
                                args.ResultFilePath = dialog.FileName;
                                args.Handled = true;
                            }
                        }
                        catch (Exception) { cancelDownload(); }
                        finally { complete(); }
                    });
                }
                catch (Exception) { cancelDownload(); }
            };
        }

        private void ReplyDesktop(CoreWebView2 core, string id, object result, string error)
        {
            if (IsDisposed || closing) return;
            try { core.PostWebMessageAsJson(json.Serialize(new Dictionary<string, object> { { "channel", "code-agent-desktop" }, { "id", id }, { "ok", error == null }, { "result", result }, { "error", error } })); }
            catch (InvalidOperationException) { }
        }

        private static bool IsLocalBrowserHost(Uri target)
        {
            return String.Equals(target.Host, "localhost", StringComparison.OrdinalIgnoreCase)
                || target.Host == "127.0.0.1" || target.Host == "[::1]";
        }

        private void QueueOpenWorkspace(string value)
        {
            // Restoring/showing an existing window is synchronous too; defer
            // both the existing-window and new-window paths out of WebView2.
            try { BeginInvoke((Action)delegate { if (!closing && !IsDisposed && !Disposing) OpenWorkspace(value); }); }
            catch (InvalidOperationException) { }
        }

        private async void OpenWorkspace(string value)
        {
            if (closing || IsDisposed) return;
            Uri target;
            if (!Uri.TryCreate(value, UriKind.Absolute, out target) || !AllowedService(target))
            {
                AppendHostLog("已拒绝打开非本机工作台地址。");
                return;
            }
            if (SameOrigin(target, workspaceUrl))
            {
                if (webView != null && webView.CoreWebView2 != null && webView.CoreWebView2.Source != target.AbsoluteUri) webView.CoreWebView2.Navigate(target.AbsoluteUri);
                if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
                Show(); Activate(); SetForegroundWindow(Handle); return;
            }
            foreach (WorkspaceWindow existing in workspaces)
                if (!existing.IsDisposed && SameOrigin(existing.Address, target))
                {
                    existing.Navigate(target);
                    if (existing.WindowState == FormWindowState.Minimized) existing.WindowState = FormWindowState.Normal;
                    existing.Show(); existing.Activate(); SetForegroundWindow(existing.Handle);
                    return;
                }
            WorkspaceWindow window = new WorkspaceWindow(target, Icon, SameOrigin(target, serviceOrigins[0]));
            workspaces.Add(window);
            window.Show();
            try
            {
                await window.InitializeAsync(environment);
                ConfigureWebView(window.View, false);
                window.Navigate(target);
                WriteDiagnostics("ready", null);
            }
            catch (Exception error) { window.ShowFailure(error.Message); }
        }

        private void OnControllerOutput(object sender, DataReceivedEventArgs args)
        {
            if (args.Data == null) return;
            try
            {
                if (args.Data.Length <= 16384 && args.Data.StartsWith("{", StringComparison.Ordinal))
                {
                    Dictionary<string, object> message = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(args.Data);
                    object kind, url;
                    if (message.TryGetValue("event", out kind) && Convert.ToString(kind) == "open" && message.TryGetValue("url", out url))
                    {
                        string destination = Convert.ToString(url);
                        if (!IsDisposed && IsHandleCreated) BeginInvoke(new Action(delegate { OpenWorkspace(destination); }));
                        return;
                    }
                }
            }
            catch (ArgumentException) { }
            catch (InvalidOperationException) { }
            AppendHostLog(args.Data);
        }

        private static string ResolveNode()
        {
            string configured = Environment.GetEnvironmentVariable("CODE_AGENT_NODE");
            if (!String.IsNullOrEmpty(configured) && Path.IsPathRooted(configured) && File.Exists(configured)) return configured;
            foreach (string item in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';'))
            {
                try
                {
                    string candidate = Path.Combine(item.Trim().Trim('"'), "node.exe");
                    if (File.Exists(candidate)) return candidate;
                }
                catch (ArgumentException) { }
            }
            foreach (string directory in new string[] { Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86) })
            {
                string candidate = Path.Combine(directory, "nodejs", "node.exe");
                if (File.Exists(candidate)) return candidate;
            }
            throw new InvalidOperationException("未找到 Node.js。请安装 Node.js 22.14 或更新版本后重试。");
        }

        private static string ResolveBundledPath(string root, string relative, bool directory)
        {
            if (String.IsNullOrWhiteSpace(relative) || Path.IsPathRooted(relative)) throw new InvalidOperationException("安装包运行环境路径无效。");
            string full = Path.GetFullPath(Path.Combine(root, relative.Replace('/', Path.DirectorySeparatorChar)));
            string prefix = Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
            if (!full.StartsWith(prefix, StringComparison.OrdinalIgnoreCase) || (directory ? !Directory.Exists(full) : !File.Exists(full)))
                throw new InvalidOperationException("安装包运行环境缺失，请重新安装。");
            return full;
        }

        private static string Quote(string value)
        {
            // Match CommandLineToArgvW, including paths ending with a backslash.
            StringBuilder result = new StringBuilder("\"");
            int slashes = 0;
            foreach (char character in value)
            {
                if (character == '\\') { slashes++; continue; }
                if (character == '"') result.Append('\\', slashes * 2 + 1).Append(character);
                else result.Append('\\', slashes).Append(character);
                slashes = 0;
            }
            result.Append('\\', slashes * 2).Append('"');
            return result.ToString();
        }

        private void ShowFailure(string message)
        {
            if (closing || IsDisposed) return;
            SetIntegratedFrame(false);
            startup.Visible = false;
            failureText.Text = "工作台暂时无法打开\r\n\r\n" + message;
            failureText.Visible = true;
            failureActions.Visible = true;
            placeholder.Visible = true;
            placeholder.BringToFront();
            AppendHostLog(message);
            WriteDiagnostics("failed", message);
        }

        private void OpenLogDirectory()
        {
            string home = Environment.GetEnvironmentVariable("CODE_AGENT_HOME");
            string directory = bundledNode == null ? Path.Combine(root, "logs")
                : Path.Combine(String.IsNullOrEmpty(home) ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Code-agent", "data") : home, "logs");
            Directory.CreateDirectory(directory);
            Process.Start(new ProcessStartInfo { FileName = "explorer.exe", Arguments = Quote(directory), UseShellExecute = false });
        }

        private void AppendHostLog(string message)
        {
            try
            {
                string path = Path.Combine(runtimeDirectory, "desktop-host.log");
                if (File.Exists(path) && new FileInfo(path).Length > 1024 * 1024) File.WriteAllText(path, "", Encoding.UTF8);
                File.AppendAllText(path, "[" + DateTimeOffset.Now.ToString("o") + "] " + message.Substring(0, Math.Min(message.Length, 16384)) + Environment.NewLine, Encoding.UTF8);
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        private void WriteDiagnostics(string state, string error)
        {
            Stage(state);
            if (String.IsNullOrEmpty(diagnosticsFile)) return;
            try
            {
                int windows = 0;
                foreach (WorkspaceWindow window in workspaces) if (!window.IsDisposed) windows++;
                string output = Path.GetFullPath(diagnosticsFile);
                Directory.CreateDirectory(Path.GetDirectoryName(output));
                File.WriteAllText(output, json.Serialize(new Dictionary<string, object>
                {
                    { "state", state }, { "pid", Process.GetCurrentProcess().Id }, { "root", root },
#if PLOTLINE_RUST
                    { "edition", ProductBrand.Name }, { "home", ProductBrand.RustHome }, { "engine", Environment.GetEnvironmentVariable("CODE_AGENT_RUST_HARNESS") },
#endif
                    { "url", controllerUrl == null ? null : controllerUrl.AbsoluteUri }, { "controllerPid", controller == null ? 0 : controller.Id },
                    { "workspaceUrl", workspaceUrl == null ? null : workspaceUrl.AbsoluteUri }, { "mainViewUrl", webView == null || webView.CoreWebView2 == null ? null : webView.CoreWebView2.Source }, { "integratedWorkbench", true },
                    { "bundledRuntime", bundledNode != null }, { "nodeExecutable", controller == null ? bundledNode : controller.StartInfo.FileName },
                    { "webViewRuntimeDirectory", bundledWebView }, { "webViewRuntimeVersion", environment == null ? null : environment.BrowserVersionString },
                    { "windowHandle", IsHandleCreated ? Handle.ToInt64() : 0 }, { "windowEnabled", IsHandleCreated && IsWindowEnabled(Handle) },
                    { "integratedTitlebar", integratedFrame }, { "nativeDragRegions", nativeDragRegions },
                    { "windowState", WindowState.ToString() }, { "clientWidth", ClientSize.Width }, { "clientHeight", ClientSize.Height },
                    { "closePending", closePending }, { "closeStatusVisible", closeStatus.Visible },
                    { "bounds", RectangleState(Bounds) }, { "clientBounds", RectangleState(RectangleToScreen(ClientRectangle)) }, { "workingArea", RectangleState(Screen.FromControl(this).WorkingArea) },
                    { "closeStartedEnabled", closeStartedEnabled }, { "workspaceWindows", windows }, { "error", error }
                }), Encoding.UTF8);
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            catch (InvalidOperationException) { }
        }

        private void Stage(string phase)
        {
            if (lifecyclePhase == phase) return;
            lifecyclePhase = phase;
            lifecycle.Record(phase, null);
        }

        internal void FlushLifecycleLog() { lifecycle.WaitForIdle(250); }

        internal bool ControllerIsRunning(Process owned)
        {
            NativeProcessLifetime lifetime = controllerLifetime;
            return owned != null && lifetime != null && ReferenceEquals(owned, lifetime.Owner) && lifetime.IsRunning;
        }

        private async Task ReleaseControllerAsync(Process owned, bool waitForExit)
        {
            if (owned == null) return;
            Stage("controller-shutdown-start");
            try
            {
                // Even a small redirected stdin write can block if a hung
                // controller stops draining its pipe. Keep both the write
                // and process-handle cleanup away from the UI message pump.
                await NativeAsyncDeadline.RunBackground(delegate
                {
                    if (!owned.HasExited)
                    {
                        owned.StandardInput.WriteLine("shutdown"); owned.StandardInput.Flush();
                        if (waitForExit) owned.WaitForExit(5000);
                    }
                }, 6000, "应用控制器暂未结束，后台将继续收尾。");
            }
            catch (IOException) { }
            catch (InvalidOperationException) { }
            catch (TimeoutException) { lifecycle.Record("controller-shutdown-timeout", null); }
            Stage("controller-shutdown-returned");
        }

        private async Task StopFailedControllerAsync()
        {
            Process owned = controller;
            if (owned == null) return;
            await ReleaseControllerAsync(owned, false);
            // Parent monitoring is the final cleanup path; no process-tree kill.
            controller = null;
            controllerLifetime = null;
            Task.Run(delegate { try { owned.Dispose(); } catch (InvalidOperationException) { } });
            if (!String.IsNullOrEmpty(handshakePath) && File.Exists(handshakePath)) File.Delete(handshakePath);
        }

        private void ShowCloseProgress(string message, bool cancellable)
        {
            if (IsDisposed) return;
            closeStatusText.Text = message; cancelClose.Text = closing ? "取消关闭" : "返回工作台";
            cancelClose.Enabled = !closing || (cancellable && !exitStarted);
            closeStatus.Visible = true; closeStatus.BringToFront(); closeStatus.Update();
        }

        internal void AcknowledgeClosePending(string requestId)
        {
            if (!closing || exitStarted || closeReply == null || requestId != closeRequestId) return;
            closePending = true;
            // The web dialog already supplies both confirmation and cancellation.
            // A second native strip duplicates it and changes the workspace size.
            closeStatus.Visible = false;
            WriteDiagnostics("closing-confirmation", null);
        }

        private bool ConfirmCloseDecision(string message, string title)
        {
            return CloseDecisionOverride != null ? CloseDecisionOverride(message, title)
                : MessageBox.Show(this, message, title, MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) == DialogResult.Yes;
        }

        private async Task<string> ExecuteCloseScriptAsync(string script, CancellationToken cancellation)
        {
            Task<string> operation = CloseScriptOverride != null ? CloseScriptOverride(script) : webView.CoreWebView2.ExecuteScriptAsync(script);
            return await NativeAsyncDeadline.Run(operation, 5000, "工作区暂未响应，无法确认未保存的内容。", null, cancellation);
        }

        private async Task<bool> ConfirmWorkbenchCloseAsync(CancellationToken cancellation)
        {
            if (!workbenchReady || (CloseScriptOverride == null && (webView == null || webView.CoreWebView2 == null))) return true;
            try
            {
                string ready = await ExecuteCloseScriptAsync("Boolean(window.__CODE_AGENT_DESKTOP__&&window.__CODE_AGENT_DESKTOP__.closeReady)", cancellation);
                if (ready == "true")
                {
                    closeRequestId = Guid.NewGuid().ToString("N");
                    // The reply arrives in WebMessageReceived. Never inline
                    // the continuation that can close/dispose the WebView there.
                    closeReply = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
                    closePending = false;
                    if (CloseRequestOverride != null) CloseRequestOverride(closeRequestId);
                    else webView.CoreWebView2.PostWebMessageAsJson(json.Serialize(new Dictionary<string, object> { { "channel", "code-agent-desktop" }, { "event", "before-close" }, { "id", closeRequestId } }));
                    try { return await NativeAsyncDeadline.Run(closeReply.Task, 10000, "工作区尚未确认退出。", null, cancellation); }
                    catch (TimeoutException) { }
                    if (closePending)
                    {
                        // The frontend has acknowledged the request and may be
                        // waiting for a person to read its unsaved-file dialog.
                        try { return await NativeAsyncDeadline.Run(closeReply.Task, 120000, "工作区尚未确认退出。", null, cancellation); }
                        catch (TimeoutException) { return false; }
                    }
                    return ConfirmCloseDecision("工作台暂未响应，无法确认是否有未保存的内容。仍要退出吗？", "退出 " + ProductBrand.Name);
                }
                // Preserve the editor's existing beforeunload protection when
                // older frontend assets are restored from a previous install.
                string dirty = await ExecuteCloseScriptAsync("(function(){var e=new Event('beforeunload',{cancelable:true});window.dispatchEvent(e);return e.defaultPrevented;})()", cancellation);
                return dirty != "true" || ConfirmCloseDecision("存在尚未保存的修改。仍要退出 " + ProductBrand.Name + " 吗？", "退出 " + ProductBrand.Name);
            }
            catch (OperationCanceledException) { throw; }
            catch (Exception)
            {
                return ConfirmCloseDecision("工作台暂时无响应，可能存在未保存的内容。仍要退出吗？", "退出 " + ProductBrand.Name);
            }
            finally { closeReply = null; closeRequestId = null; closePending = false; }
        }

        private async void OnClosingAsync(object sender, FormClosingEventArgs args)
        {
            if (permitClose) return;
            args.Cancel = true;
            if (closing) { closeStatus.BringToFront(); return; }
            closing = true;
            closeFinished = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
            if (!String.IsNullOrEmpty(diagnosticsFile)) closeStartedEnabled = IsHandleCreated && IsWindowEnabled(Handle);
            exitStarted = false;
            closeCancellation = new CancellationTokenSource();
            bool failed = false;
            try
            {
                closeStatus.Visible = false;
                WriteDiagnostics("closing-workspace", null);
                Task<bool> confirmation = ConfirmWorkbenchCloseAsync(closeCancellation.Token);
                // Fast checks and an acknowledged web dialog need no extra bar.
                // A stalled workspace still exposes a cancellable native fallback.
                if (await Task.WhenAny(confirmation, Task.Delay(350, closeCancellation.Token)) != confirmation && !closePending && !closeCancellation.IsCancellationRequested)
                    ShowCloseProgress("正在检查工作区…", true);
                if (!await confirmation) return;
                exitStarted = true;
                ShowCloseProgress("正在安全退出应用服务，请稍候…", false);
                WriteDiagnostics("closing-services", null);
                Process owned = controller;
                if (CloseExitOverride != null || ControllerIsRunning(owned))
                {
                    try
                    {
                        if (CloseExitOverride != null) await NativeAsyncDeadline.Run(CloseExitOverride(), CloseExitTimeoutMilliseconds, "服务退出尚未确认。", null, CancellationToken.None);
                        else await DesktopRpcAsync("exit", null, CloseExitTimeoutMilliseconds);
                    }
                    catch (Exception error)
                    {
                        if (!ConfirmCloseDecision(error.Message + "\r\n\r\n仍关闭窗口吗？尚未结束的服务可能继续收尾。\r\n选择“否”返回工作台，服务状态可能已经变化。", "退出 " + ProductBrand.Name)) return;
                    }
                    // Exit stops only this desktop's verified services. The
                    // legacy shutdown then releases its controller connection.
                    if (ControllerIsRunning(owned))
                    {
                        await ReleaseControllerAsync(owned, true);
                    }
                }
                activationTimer.Stop();
                if (diagnosticsExitTimer != null) { diagnosticsExitTimer.Stop(); diagnosticsExitTimer.Dispose(); }
                Stage("workspace-windows-close");
                foreach (WorkspaceWindow workspace in workspaces.ToArray()) if (!workspace.IsDisposed) workspace.Close();
                if (!String.IsNullOrEmpty(handshakePath) && File.Exists(handshakePath)) try { File.Delete(handshakePath); } catch (IOException) { }
                if (webView != null) { Stage("webview-dispose-start"); webView.Dispose(); webView = null; Stage("webview-dispose-complete"); }
                permitClose = true; Close();
            }
            catch (OperationCanceledException) { }
            catch (Exception error) { failed = true; AppendHostLog("退出未完成：" + error.Message); WriteDiagnostics("close-failed", error.Message); }
            finally
            {
                closing = false; exitStarted = false;
                TaskCompletionSource<bool> decision = closeFinished;
                closeFinished = null;
                decision.TrySetResult(!permitClose && !IsDisposed && !Disposing);
                if (closeCancellation != null) { closeCancellation.Dispose(); closeCancellation = null; }
                if (!permitClose && !IsDisposed) { if (failed) ShowCloseProgress("退出未完成，可再次点击关闭重试。", true); else closeStatus.Visible = false; PublishWindowState(); }
            }
        }
    }

    internal sealed class NativeProcessLifetime
    {
        internal readonly Process Owner;
        private int state; // pending, running, exited; exited is terminal.

        internal NativeProcessLifetime(Process owner) { Owner = owner; }
        internal bool IsRunning { get { return Volatile.Read(ref state) == 1; } }
        internal void MarkStarted() { Interlocked.CompareExchange(ref state, 1, 0); }
        internal void MarkExited() { Interlocked.Exchange(ref state, 2); }
    }

    internal static class NativeActivationSignal
    {
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern uint WaitForSingleObject(Microsoft.Win32.SafeHandles.SafeWaitHandle handle, uint milliseconds);

        internal static bool TryConsume(EventWaitHandle signal)
        {
            // WaitHandle.WaitOne(0) can pump COM on the UI STA. A zero-timeout
            // kernel wait consumes the auto-reset signal without dispatching
            // callbacks. SafeHandle marshalling keeps the handle alive for it.
            uint result = WaitForSingleObject(signal.SafeWaitHandle, 0);
            if (result == 0) return true;
            if (result == 258) return false; // WAIT_TIMEOUT
            if (result == 0xffffffff) throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
            throw new InvalidOperationException("应用激活信号状态无效。");
        }
    }

    internal static class NativeAsyncDeadline
    {
        internal static async Task RunBackground(Action action, int milliseconds, string message)
        {
            await Run(Task.Run(delegate { action(); return true; }), milliseconds, message, null, CancellationToken.None);
        }

        internal static async Task<T> Run<T>(Task<T> operation, int milliseconds, string message, Action cancel, CancellationToken cancellation)
        {
            using (CancellationTokenSource delayCancellation = CancellationTokenSource.CreateLinkedTokenSource(cancellation))
            {
                Task deadline = Task.Delay(milliseconds, delayCancellation.Token);
                if (await Task.WhenAny(operation, deadline) == operation) { delayCancellation.Cancel(); return await operation; }
                try { if (cancel != null) cancel(); } catch (Exception) { }
                ObserveFailure(operation);
                cancellation.ThrowIfCancellationRequested();
                throw new TimeoutException(message);
            }
        }

        private static void ObserveFailure<T>(Task<T> operation)
        {
            operation.ContinueWith(delegate(Task<T> failed) { var observed = failed.Exception; }, CancellationToken.None,
                TaskContinuationOptions.OnlyOnFaulted | TaskContinuationOptions.ExecuteSynchronously, TaskScheduler.Default);
        }
    }

    // Diagnostics must never add synchronous disk I/O to native window events.
    // The queue is bounded even if the filesystem stops responding; one writer
    // serializes a small rotating log containing only lifecycle metadata.
    internal sealed class NativeLifecycleLog
    {
        private readonly string path;
        private readonly int pid = Process.GetCurrentProcess().Id;
        private readonly Stopwatch elapsed = Stopwatch.StartNew();
        private readonly Queue<string> pending = new Queue<string>();
        private readonly ManualResetEventSlim idle = new ManualResetEventSlim(true);
        private bool writing;

        internal NativeLifecycleLog(string path) { this.path = path; Record("opening", null); }

        internal void Record(string phase, string detail)
        {
            string line = DateTimeOffset.Now.ToString("o") + " pid=" + pid + " elapsedMs=" + elapsed.ElapsedMilliseconds
                + " " + phase + (String.IsNullOrEmpty(detail) ? "" : " " + detail) + Environment.NewLine;
            lock (pending)
            {
                if (pending.Count >= 256) pending.Dequeue();
                pending.Enqueue(line);
                idle.Reset();
                if (writing) return;
                writing = true;
            }
            Task.Run((Action)Drain);
        }

        internal void WaitForIdle(int milliseconds) { idle.Wait(milliseconds); }

        private void Drain()
        {
            while (true)
            {
                string line;
                lock (pending)
                {
                    if (pending.Count == 0) { writing = false; idle.Set(); return; }
                    line = pending.Dequeue();
                }
                try
                {
                    Directory.CreateDirectory(Path.GetDirectoryName(path));
                    if (File.Exists(path) && new FileInfo(path).Length >= 1024 * 1024)
                    {
                        string previous = path + ".1";
                        if (File.Exists(previous)) File.Delete(previous);
                        File.Move(path, previous);
                    }
                    File.AppendAllText(path, line, Encoding.UTF8);
                }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
        }
    }

    internal sealed class DesktopRpcClient : WebClient
    {
        protected override WebRequest GetWebRequest(Uri address)
        {
            WebRequest request = base.GetWebRequest(address);
            request.Timeout = 185000;
            HttpWebRequest http = request as HttpWebRequest;
            if (http != null) { http.ReadWriteTimeout = 185000; http.AllowAutoRedirect = false; http.Proxy = null; }
            return request;
        }
    }

    internal sealed class WorkspaceWindow : Form
    {
        internal readonly WebView2 View;
        internal Uri Address;
        private readonly Label loading;

        internal WorkspaceWindow(Uri address, Icon icon, bool backend)
        {
            Address = address;
            Text = ProductBrand.Name;
            StartPosition = FormStartPosition.CenterParent;
            ClientSize = new Size(1440, 960);
            MinimumSize = new Size(900, 640);
            AutoScaleMode = AutoScaleMode.Dpi;
            Icon = icon;
            BackColor = Color.FromArgb(245, 247, 251);
            loading = new Label { Text = "正在打开工作台…", Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter };
            View = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = BackColor };
            Controls.Add(View);
            Controls.Add(loading);
            FormClosed += delegate { View.Dispose(); };
        }

        internal async Task InitializeAsync(CoreWebView2Environment environment)
        {
            await View.EnsureCoreWebView2Async(environment);
            View.CoreWebView2.NavigationCompleted += delegate(object sender, CoreWebView2NavigationCompletedEventArgs args)
            {
                if (args.IsSuccess) { loading.Visible = false; View.BringToFront(); }
                else ShowFailure("页面暂时无法加载，请通过工作台的应用状态检查服务。");
            };
        }

        internal void Navigate(Uri address)
        {
            Address = address;
            if (View.CoreWebView2 != null) View.CoreWebView2.Navigate(address.AbsoluteUri);
        }

        internal void ShowFailure(string message)
        {
            loading.Text = message;
            loading.Visible = true;
            loading.BringToFront();
        }
    }
}
