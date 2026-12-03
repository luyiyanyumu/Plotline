using System;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;

// Run each phase in its own process so the previous setup/uninstaller is unlocked.
// Both processes mount the same file-backed HKCU and point shell links into the fixture.
internal static class RustSetupVerification
{
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode)]
    private static extern int RegLoadAppKey(string path, out SafeRegistryHandle result, int access, int flags, int reserved);
    [DllImport("advapi32.dll")]
    private static extern int RegOverridePredefKey(IntPtr key, IntPtr replacement);

    private const string Uninstalls = @"Software\Microsoft\Windows\CurrentVersion\Uninstall";
    private const BindingFlags InternalStatic = BindingFlags.Static | BindingFlags.NonPublic;

    private static void Check(bool passed, string message)
    {
        if (!passed) throw new InvalidOperationException(message);
    }

    private static int InstallThroughWizard(Assembly assembly, string[] args, string target, string result)
    {
        using (Timer timer = new Timer { Interval = 100 })
        {
            Form form = null;
            Button start = null;
            Label title = null;
            bool completed = false;
            string error = null;
            EventHandler opened = delegate
            {
                if (form != null || Application.OpenForms.Count == 0) return;
                form = Application.OpenForms[0];
                form.ShowInTaskbar = false;
                form.Opacity = 0;
                start = (Button)form.AcceptButton;
                title = (Label)form.Controls.Find("setup-title", true)[0];
                string selected = form.Controls.Find("install-path", true)[0].Text;
                if (!title.Text.Contains("Plotline Rust") || !String.Equals(selected, target, StringComparison.OrdinalIgnoreCase))
                {
                    error = "Incorrect wizard branding or preselected installation path: " + selected;
                    form.Close();
                    return;
                }
                timer.Start();
                start.PerformClick();
            };
            timer.Tick += delegate
            {
                if (!File.Exists(result)) return;
                timer.Stop();
                completed = title.Text == "安装完成" && start.Text == "完成";
                if (completed) start.PerformClick();
                else form.Close();
            };
            Application.Idle += opened;
            try
            {
                int exit = (int)assembly.EntryPoint.Invoke(null, new object[] { args });
                Check(completed, error ?? (File.Exists(result) ? File.ReadAllText(result) : "Installation wizard did not finish"));
                return exit;
            }
            finally { Application.Idle -= opened; }
        }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        AppContext.SetSwitch("Switch.System.IO.UseLegacyPathHandling", false);
        AppContext.SetSwitch("Switch.System.IO.BlockLongPaths", false);
        try { Run(args); return 0; }
        catch (Exception error) { Console.Error.WriteLine(error); return 1; }
    }

    private static void Run(string[] args)
    {
        string phase = args[0], product = Path.GetFullPath(args[1]), scratch = Path.GetFullPath(args[2]), version = args[3];
        string target = Path.Combine(scratch, "installed app");
        string[] links = { Path.Combine(scratch, "Desktop", "Plotline Rust.lnk"), Path.Combine(scratch, "Programs", "Plotline Rust.lnk") };
        SafeRegistryHandle handle;
        int status = RegLoadAppKey(Path.Combine(scratch, "test-user.dat"), out handle, 0xF003F, 1, 0);
        Check(status == 0, "Could not open private registry file: " + status);
        IntPtr hkcu = new IntPtr(unchecked((int)0x80000001));
        using (handle)
        {
            Check(RegOverridePredefKey(hkcu, handle.DangerousGetHandle()) == 0, "HKCU isolation failed");
            try
            {
                foreach (string path in new[] { @"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders", @"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders" })
                using (RegistryKey shell = Registry.CurrentUser.CreateSubKey(path))
                    foreach (string name in new[] { "Desktop", "Programs", "Local AppData", "AppData", "Personal" })
                    {
                        string folder = Path.Combine(scratch, name.Replace(' ', '-'));
                        Directory.CreateDirectory(folder);
                        shell.SetValue(name, folder);
                    }
                using (RegistryKey standard = Registry.CurrentUser.CreateSubKey(Uninstalls + @"\CodeAgent"))
                    if (phase == "install") standard.SetValue("DisplayName", "other edition sentinel");
                    else Check((string)standard.GetValue("DisplayName") == "other edition sentinel", "Other edition registration was changed");

                Assembly assembly = Assembly.LoadFrom(product);
                Type common = assembly.GetType("CodeAgent.Installer.InstallCommon", true);
                Check((string)common.GetField("AppId", InternalStatic).GetRawConstantValue() == "PlotlineRust", "Not a Rust edition installer");
                common.GetField("ShortcutLocations", InternalStatic).SetValue(null, (Func<string[]>)(() => links));
                FieldInfo legacy = common.GetField("LegacyShortcutLocations", InternalStatic);
                if (legacy != null) legacy.SetValue(null, (Func<string[]>)(() => new string[0]));

                bool remove = phase == "uninstall";
                string log = Path.Combine(scratch, phase + "-result.json");
                // --remove-root is the real helper entry point. A new process started by
                // the outer uninstaller would not inherit this process's HKCU mapping.
                bool wizard = phase == "install" || phase == "upgrade";
                string[] arguments = remove ? new[] { "--silent", "--remove-root", target, "--result-file", log }
                    : phase == "install" ? new[] { "--dir", target, "--no-launch", "--result-file", log }
                    : phase == "upgrade" ? new[] { "--no-launch", "--result-file", log } : new[] { "--silent", "--no-launch", "--result-file", log };
                int exit = wizard ? InstallThroughWizard(assembly, arguments, target, log)
                    : (int)assembly.EntryPoint.Invoke(null, new object[] { arguments });
                Check(exit == 0, "Product exit " + exit + ": " + (File.Exists(log) ? File.ReadAllText(log) : "(no result)"));
                using (RegistryKey installed = Registry.CurrentUser.OpenSubKey(Uninstalls + @"\PlotlineRust"))
                {
                    Check(remove == (installed == null), "Unexpected Rust registration state");
                    if (!remove)
                    {
                        Check(String.Equals((string)installed.GetValue("InstallLocation"), target, StringComparison.OrdinalIgnoreCase), "Upgrade did not reuse registered location");
                        Check((string)installed.GetValue("DisplayVersion") == version, "Registered version mismatch");
                        Check((string)installed.GetValue("DisplayName") == "Plotline Rust", "Incorrect application name");
                        Check(((string)installed.GetValue("UninstallString")).Trim('"') == Path.Combine(target, "Plotline Rust Uninstall.exe"), "Uninstall command mismatch");
                    }
                }
                foreach (string path in links)
                {
                    Check(File.Exists(path) == !remove, "Shortcut state mismatch: " + path);
                    if (remove) continue;
                    object shell = common.GetMethod("Shell", InternalStatic).Invoke(null, null);
                    object link = common.GetMethod("Shortcut", InternalStatic).Invoke(null, new object[] { shell, path });
                    try
                    {
                        string opens = (string)common.GetMethod("Get", InternalStatic).Invoke(null, new object[] { link, "TargetPath" });
                        Check(String.Equals(opens, Path.Combine(target, "Plotline Rust.exe"), StringComparison.OrdinalIgnoreCase), "Wrong shortcut destination");
                    }
                    finally { Marshal.FinalReleaseComObject(link); Marshal.FinalReleaseComObject(shell); }
                }
                using (RegistryKey other = Registry.CurrentUser.OpenSubKey(Uninstalls + @"\CodeAgent"))
                    Check(other != null && (string)other.GetValue("DisplayName") == "other edition sentinel", "Overwrote original edition");
                Console.WriteLine("PASS: " + phase + " checked Rust registration, shortcuts and original edition");
            }
            finally { RegOverridePredefKey(hkcu, IntPtr.Zero); }
        }
    }
}
