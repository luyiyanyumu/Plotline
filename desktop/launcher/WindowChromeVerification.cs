// Own-form native geometry/controls regression. Does not launch services, touch
// user profiles, or target any window outside this disposable fixture.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace CodeAgent.DesktopLauncher
{
    internal static class WindowChromeVerification
    {
        [DllImport("user32.dll")] private static extern IntPtr GetWindowLongPtr(IntPtr handle, int index);
        [DllImport("user32.dll")] private static extern IntPtr SendMessage(IntPtr handle, int message, IntPtr wParam, IntPtr lParam);
        [DllImport("user32.dll")] private static extern bool PostMessage(IntPtr handle, int message, IntPtr wParam, IntPtr lParam);
        private static readonly BindingFlags Hidden = BindingFlags.Instance | BindingFlags.NonPublic;
        private static readonly List<object> rows = new List<object>();
        private static string output;
        private static bool passed;
        private static volatile bool finished;

        private sealed class MenuProbe : NativeWindow
        {
            internal int Entered, Exited;
            internal MenuProbe(Form form) { AssignHandle(form.Handle); }
            protected override void WndProc(ref Message message)
            {
                if (message.Msg == 0x0211)
                {
                    Entered++;
                    // Dismiss only this fixture's real native menu loop.
                    PostMessage(Handle, 0x001f, IntPtr.Zero, IntPtr.Zero);
                }
                if (message.Msg == 0x0212) Exited++;
                base.WndProc(ref message);
            }
        }

        private sealed class CallbackProbe : NativeWindow
        {
            private readonly LauncherWindow form;
            internal Task<Dictionary<string, object>> Pending;
            internal bool Deferred;

            internal CallbackProbe(LauncherWindow form) { this.form = form; AssignHandle(form.Handle); }
            protected override void WndProc(ref Message message)
            {
                if (message.Msg == 0x8001)
                {
                    Pending = form.QueueWindowChromeActionAsync("window-toggle-maximize");
                    Deferred = !Pending.IsCompleted && form.WindowState == FormWindowState.Normal;
                    return;
                }
                base.WndProc(ref message);
            }
        }

        [STAThread]
        private static int Main(string[] args)
        {
            output = Path.GetFullPath(args[0]); Directory.CreateDirectory(output);
            Task.Run(delegate { Thread.Sleep(25000); if (!finished) { File.WriteAllText(Path.Combine(output, "watchdog.json"), "{\"passed\":false,\"reason\":\"own-form native menu watchdog\"}"); Environment.Exit(3); } });
            AppDomain.CurrentDomain.AssemblyResolve += delegate(object sender, ResolveEventArgs request) {
                string name = new AssemblyName(request.Name).Name;
                return name == "Microsoft.Web.WebView2.Core" || name == "Microsoft.Web.WebView2.WinForms" ? Assembly.LoadFrom(Path.Combine(args[1], name + ".dll")) : null;
            };
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            int stage = 0, exitCalls = 0;
            Rectangle normal = Rectangle.Empty;
            Point dragged = Point.Empty;
            int originalCaption = 0, originalSide = 0;
            using (EventWaitHandle activation = new EventWaitHandle(false, EventResetMode.AutoReset))
            using (LauncherWindow form = new LauncherWindow(output, "chrome-fixture", activation, null, null, 0, false))
            using (System.Windows.Forms.Timer inspect = new System.Windows.Forms.Timer { Interval = 140 })
            {
                form.StartPosition = FormStartPosition.Manual;
                Rectangle work = Screen.PrimaryScreen.WorkingArea;
                form.Location = new Point(work.Left + 30, work.Top + 30);
                form.Size = new Size(Math.Min(1050, work.Width - 60), Math.Min(720, work.Height - 60));
                form.ShowInTaskbar = false;
                form.CloseScriptOverride = delegate { return Task.FromResult("false"); };
                form.CloseExitOverride = delegate { exitCalls++; return Task.FromResult(new Dictionary<string, object>()); };
                form.CloseDecisionOverride = delegate { throw new Exception("A clean close must not need confirmation"); };
                inspect.Tick += delegate {
                    try
                    {
                        if (stage == 0)
                        {
                            Point client = form.PointToScreen(Point.Empty);
                            originalCaption = client.Y - form.Top; originalSide = client.X - form.Left;
                            Check(originalCaption > originalSide + 10, "placeholder-retains-system-caption", new { originalCaption, originalSide });
                            // Unsupported WebView2 retains the standard frame.
                            form.SetIntegratedFrame(true);
                            Check(!(bool)form.WindowChromeState()["integratedFrame"], "unsupported-runtime-retains-system-frame", null);
                            typeof(LauncherWindow).GetField("nativeDragRegions", Hidden).SetValue(form, true);
                            form.SetIntegratedFrame(true);
                            stage++; return;
                        }
                        if (stage == 1)
                        {
                            Point client = form.PointToScreen(Point.Empty);
                            int top = client.Y - form.Top, side = client.X - form.Left;
                            uint style = unchecked((uint)GetWindowLongPtr(form.Handle, -16).ToInt64());
                            Check(top == 0 && side > 0 && Math.Abs(side - originalSide) <= 2, "no-restored-top-band-native-side-border-retained", new { top, side, originalCaption, originalSide });
                            Check((style & 0x00040000) != 0 && (style & 0x00010000) != 0 && (style & 0x00080000) != 0,
                                "size-maximize-and-system-menu-styles-retained", new { style });
                            Check((style & 0x00C00000) == 0, "integrated-native-style-has-no-system-caption", null);
                            // The left sizing border is still native nonclient.
                            Point probe = new Point(form.Left + 1, form.Top + form.Height / 2);
                            IntPtr point = new IntPtr((probe.Y << 16) | (probe.X & 0xffff));
                            int hit = SendMessage(form.Handle, 0x0084, IntPtr.Zero, point).ToInt32();
                            Check(hit >= 10 && hit <= 17, "native-edge-hit-testing-retained", new { hit });
                            foreach (int edge in new int[] { 12, 13, 14 })
                            {
                                int x = edge == 13 ? form.Left + 1 : edge == 14 ? form.Right - 2 : form.Left + form.Width / 2;
                                Point topProbe = new Point(x, form.Top + 1);
                                int topHit = SendMessage(form.Handle, 0x0084, IntPtr.Zero, new IntPtr((topProbe.Y << 16) | (topProbe.X & 0xffff))).ToInt32();
                                Check(topHit == edge, "restored-top-resize-hit-" + edge, new { topHit, dpi = form.DeviceDpi });
                            }
                            foreach (int dpi in new int[] { 96, 120, 144, 192 })
                            {
                                Rectangle negative = new Rectangle(-1200, -800, 900, 600);
                                int grip = (int)Math.Ceiling(8.0 * dpi / 96.0);
                                Check(LauncherWindow.IntegratedTopResizeHit(negative, new Point(-800, -800 + grip - 1), dpi) == 12
                                    && LauncherWindow.IntegratedTopResizeHit(negative, new Point(-800, -800 + grip), dpi) == 0,
                                    "dpi-scaled-top-grip-" + dpi, new { dpi, grip });
                            }
                            normal = form.Bounds;
                            form.WindowChromeAction("window-toggle-maximize");
                            stage++; return;
                        }
                        if (stage == 2)
                        {
                            Rectangle area = Screen.FromControl(form).WorkingArea;
                            Rectangle visible = form.RectangleToScreen(form.ClientRectangle);
                            Check(form.WindowState == FormWindowState.Maximized && visible == area && form.ClientSize == area.Size,
                                "maximized-visible-client-matches-working-area", new { bounds = form.Bounds, client = visible, area });
                            Check((bool)form.WindowChromeState()["maximized"], "maximized-state-reply", null);
                            form.WindowChromeAction("window-toggle-maximize"); stage++; return;
                        }
                        if (stage == 3)
                        {
                            Check(form.WindowState == FormWindowState.Normal && form.Bounds == normal, "restore-retains-normal-bounds", new { normal, actual = form.Bounds });
                            for (int cycle = 0; cycle < 3; cycle++)
                            {
                                SendMessage(form.Handle, 0x0112, new IntPtr(0xf030), IntPtr.Zero); // SC_MAXIMIZE
                                SendMessage(form.Handle, 0x0112, new IntPtr(0xf120), IntPtr.Zero); // SC_RESTORE
                                Check(form.Bounds == normal && form.PointToScreen(Point.Empty).Y == form.Top,
                                    "system-menu-restore-without-size-drift-" + cycle, new { actual = form.Bounds });
                            }
                            form.WindowChromeAction("window-minimize"); stage++; return;
                        }
                        if (stage == 4)
                        {
                            Check(form.WindowState == FormWindowState.Minimized && (bool)form.WindowChromeState()["minimized"], "minimize-state-reply", null);
                            form.WindowState = FormWindowState.Normal; stage++; return;
                        }
                        if (stage == 5)
                        {
                            Check(form.Bounds == normal, "restore-after-minimize-retains-bounds", null);
                            form.WindowChromeAction("window-toggle-maximize"); stage++; return;
                        }
                        if (stage == 6)
                        {
                            // Native move starts, Windows restores and chooses
                            // the cursor-anchored location, then the move ends.
                            // Subsequent host callbacks must not alter it.
                            SendMessage(form.Handle, 0x0231, IntPtr.Zero, IntPtr.Zero);
                            form.WindowState = FormWindowState.Normal;
                            dragged = new Point(work.Left + 140, work.Top + 150);
                            form.Location = dragged;
                            SendMessage(form.Handle, 0x0232, IntPtr.Zero, IntPtr.Zero);
                            stage++; return;
                        }
                        if (stage == 7)
                        {
                            Check(form.Location == dragged && form.Size == normal.Size,
                                "native-drag-restore-retains-system-position-after-move-end", new { dragged, actual = form.Bounds, expectedSize = normal.Size });
                            form.SetIntegratedFrame(false);
                            Point client = form.PointToScreen(Point.Empty);
                            Check(client.Y - form.Top == originalCaption, "failure-placeholder-can-restore-system-caption", null);
                            typeof(LauncherWindow).GetField("workbenchReady", Hidden).SetValue(form, true);
                            inspect.Stop();
                            form.WindowChromeAction("window-close");
                            stage++; return;
                        }
                    }
                    catch (Exception error)
                    {
                        rows.Add(new { passed = false, error = error.ToString() });
                        inspect.Stop(); typeof(LauncherWindow).GetField("permitClose", Hidden).SetValue(form, true); form.Close();
                    }
                };
                form.Shown += async delegate {
                    try
                    {
                        Rectangle before = form.Bounds;
                        CallbackProbe callback = new CallbackProbe(form);
                        try
                        {
                            // Simulate a host callback entered by a native
                            // message: no style/state change is allowed until
                            // its stack has returned to the outer message loop.
                            SendMessage(form.Handle, 0x8001, IntPtr.Zero, IntPtr.Zero);
                            Check(callback.Deferred, "native-window-change-is-deferred-until-callback-return", null);
                            await callback.Pending;
                            Check(form.WindowState == FormWindowState.Maximized, "queued-window-action-completes", null);
                            await form.QueueWindowChromeActionAsync("window-toggle-maximize");
                            Check(form.Bounds == before, "queued-window-restore-retains-bounds", new { before, actual = form.Bounds });
                        }
                        finally { callback.ReleaseHandle(); }
                        using (LauncherWindow discarded = new LauncherWindow(output, "discarded-queue", activation, null, null, 0, false))
                        {
                            IntPtr handle = discarded.Handle;
                            Task<Dictionary<string, object>> pending = discarded.QueueWindowChromeActionAsync("window-state");
                            discarded.Dispose();
                            bool rejected = false;
                            try { await pending; } catch (InvalidOperationException) { rejected = true; }
                            Check(rejected, "destroyed-window-rejects-pending-native-action", null);
                        }
                        await VerifyMenuEntry(form, activation);
                        inspect.Start();
                    }
                    catch (Exception error)
                    {
                        rows.Add(new { passed = false, error = error.ToString() });
                        typeof(LauncherWindow).GetField("permitClose", Hidden).SetValue(form, true); form.Close();
                    }
                };
                Application.Run(form);
                if (stage == 8) { Check(exitCalls == 1, "window-close-uses-existing-exit-pipeline-once", new { exitCalls }); passed = true; }
            }
            finished = true;
            File.WriteAllText(Path.Combine(output, "report.json"), new JavaScriptSerializer().Serialize(new { passed, scenarios = rows }), new System.Text.UTF8Encoding(false));
            return passed ? 0 : 1;
        }

        private static async Task VerifyMenuEntry(LauncherWindow form, EventWaitHandle activation)
        {
            Rectangle before = form.Bounds;
            int focusEvents = 0;
            bool foreground = true;
            // Model focus transitions without forcing this test above a user's
            // foreground application or relying on Windows activation grants.
            form.MenubarForegroundOverride = delegate { return foreground; };
            form.DesktopEventOverride = delegate(string name) { if (name != "focus-menubar") throw new Exception("Unexpected desktop event."); focusEvents++; };
            MenuProbe probe = new MenuProbe(form);
            try
            {
                Check(!form.ShouldRedirectBareKeyMenu(IntPtr.Zero), "native-placeholder-keeps-bare-menu-command", null);
                SendMessage(form.Handle, 0x0112, new IntPtr(0xf100), new IntPtr(0x20));
                Check(probe.Entered > 0 && probe.Entered == probe.Exited, "native-placeholder-system-menu-opens-and-cancels", new { probe.Entered, probe.Exited });
                typeof(LauncherWindow).GetField("nativeDragRegions", Hidden).SetValue(form, true);
                form.SetIntegratedFrame(true);
                int menuCount = probe.Entered;
                Stopwatch command = Stopwatch.StartNew();
                SendMessage(form.Handle, 0x0112, new IntPtr(0xf100), IntPtr.Zero);
                Check(command.ElapsedMilliseconds < 1000 && probe.Entered == menuCount && focusEvents == 0,
                    "bare-integrated-keymenu-returns-without-native-loop", new { elapsedMilliseconds = command.ElapsedMilliseconds });
                await Task.Delay(60);
                Check(focusEvents == 1, "foreground-bare-keymenu-queues-web-menubar-focus", new { focusEvents });
                SendMessage(form.Handle, 0x0112, new IntPtr(0xf100), IntPtr.Zero);
                SendMessage(form.Handle, 0x0112, new IntPtr(0xf100), IntPtr.Zero);
                await Task.Delay(60);
                Check(focusEvents == 2, "queued-menubar-focus-coalesces-duplicates", new { focusEvents });
                Check(!form.ShouldRedirectBareKeyMenu(new IntPtr(0x20)) && !form.ShouldRedirectBareKeyMenu(new IntPtr('f')),
                    "space-and-mnemonic-parameters-stay-native", null);
                SendMessage(form.Handle, 0x0112, new IntPtr(0xf100), new IntPtr(0x20));
                Check(probe.Entered == menuCount + 1 && probe.Exited == probe.Entered, "integrated-alt-space-system-menu-is-preserved", new { probe.Entered, probe.Exited });
                using (MainMenu menu = new MainMenu(new MenuItem[] { new MenuItem("Fixture") }))
                {
                    form.Menu = menu;
                    Check(!form.ShouldRedirectBareKeyMenu(IntPtr.Zero), "native-main-menu-is-not-overridden", null);
                    form.Menu = null;
                }
                using (MenuStrip strip = new MenuStrip())
                {
                    form.MainMenuStrip = strip;
                    Check(!form.ShouldRedirectBareKeyMenu(IntPtr.Zero), "native-menu-strip-is-not-overridden", null);
                    form.MainMenuStrip = null;
                }
                foreground = false;
                SendMessage(form.Handle, 0x0112, new IntPtr(0xf100), IntPtr.Zero);
                await Task.Delay(60);
                Check(focusEvents == 2, "background-keymenu-does-not-send-web-focus", new { foregroundEligibility = "injected" });
                foreground = true;
                SendMessage(form.Handle, 0x0112, new IntPtr(0xf100), IntPtr.Zero);
                foreground = false;
                await Task.Delay(60);
                Check(focusEvents == 2, "queued-keymenu-rechecks-foreground-before-posting", new { foregroundEligibility = "injected" });
                foreground = true;
                SendMessage(form.Handle, 0x0112, new IntPtr(0xf100), IntPtr.Zero);
                typeof(LauncherWindow).GetField("closing", Hidden).SetValue(form, true);
                await Task.Delay(60);
                typeof(LauncherWindow).GetField("closing", Hidden).SetValue(form, false);
                Check(focusEvents == 2, "closing-drops-queued-menubar-focus", null);
                using (LauncherWindow discarded = new LauncherWindow(output, "discarded-menubar", activation, null, null, 0, false))
                {
                    int discardedEvents = 0;
                    discarded.DesktopEventOverride = delegate { discardedEvents++; };
                    discarded.MenubarForegroundOverride = delegate { return true; };
                    IntPtr discardedHandle = discarded.Handle;
                    typeof(LauncherWindow).GetField("nativeDragRegions", Hidden).SetValue(discarded, true);
                    discarded.SetIntegratedFrame(true);
                    SendMessage(discarded.Handle, 0x0112, new IntPtr(0xf100), IntPtr.Zero);
                    discarded.Dispose();
                    await Task.Delay(60);
                    Check(discardedEvents == 0, "destroyed-window-drops-queued-menubar-focus", null);
                }
            }
            finally
            {
                probe.ReleaseHandle(); form.DesktopEventOverride = null; form.MenubarForegroundOverride = null;
                typeof(LauncherWindow).GetField("closing", Hidden).SetValue(form, false);
                form.SetIntegratedFrame(false);
                typeof(LauncherWindow).GetField("nativeDragRegions", Hidden).SetValue(form, false);
                form.Bounds = before;
            }
        }

        private static void Check(bool condition, string name, object evidence)
        {
            rows.Add(new { scenario = name, passed = condition, evidence });
            if (!condition) throw new Exception(name);
        }
    }
}
