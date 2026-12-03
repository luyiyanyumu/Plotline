// UI-only fixture. It renders the real setup controls without running installation.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Windows.Forms;
using System.Web.Script.Serialization;

namespace CodeAgent.Installer
{
    internal static class InstallerUiVerification
    {
        [STAThread]
        private static int Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            string output = Path.GetFullPath(args[0]);
            Directory.CreateDirectory(output);
            List<object> results = new List<object>();
            bool valid = true;
            foreach (int dpi in new int[] { 96, 144, 192 })
            foreach (string state in new string[] { "ready", "running", "success", "error" })
            using (SetupWindow form = new SetupWindow(@"C:\Users\演示用户\AppData\Local\Programs\Code-agent", true, null))
            {
                form.ApplyPreviewState(state, 46);
                form.StartPosition = FormStartPosition.Manual;
                form.Location = new Point(-30000, -30000);
                form.ShowInTaskbar = false;
                form.Show();
                Application.DoEvents();
                float currentDpi;
                using (Graphics graphics = form.CreateGraphics()) currentDpi = graphics.DpiX;
                List<Control> controls = Walk(form).ToList();
                Dictionary<Control, Font> fonts = controls.ToDictionary(control => control, control => control.Font);
                form.AutoScaleMode = AutoScaleMode.None;
                form.MinimumSize = Size.Empty;
                form.MaximumSize = Size.Empty;
                float ratio = dpi / currentDpi;
                form.Scale(new SizeF(ratio, ratio));
                foreach (Control control in controls)
                {
                    Font original = fonts[control];
                    control.Font = new Font(original.FontFamily, original.SizeInPoints * dpi / 72f, original.Style, GraphicsUnit.Pixel);
                }
                form.PerformLayout();
                Application.DoEvents();
                List<object> important = new List<object>();
                List<string> failures = new List<string>();
                if (form.Text != "Plotline 安装程序" || !Walk(form).Any(control => control.Text == "Plotline")) failures.Add("Setup branding is missing");
                foreach (Control control in Walk(form))
                {
                    if (String.IsNullOrEmpty(control.Name) || !control.Visible) continue;
                    if (control.Parent != null && (control.Left < -2 || control.Top < -2 || control.Right > control.Parent.ClientSize.Width + 2 || control.Bottom > control.Parent.ClientSize.Height + 2))
                        failures.Add(control.Name + " exceeds its parent");
                    if (control.Name == "feedback-title" || control.Name == "install-status")
                    {
                        Size textSize = TextRenderer.MeasureText(control.Text, control.Font, new Size(Math.Max(1, control.Width), Int32.MaxValue), TextFormatFlags.WordBreak);
                        if (textSize.Height > control.Height + 2) failures.Add(control.Name + " clips its text");
                        if (control.Name == "feedback-title" && control.Height > control.Font.Height * 1.7F) failures.Add(control.Name + " wraps its heading");
                    }
                    if (control.Name == "setup-title" || control.Name == "install-path" || control.Name == "path-card" || control.Name == "progress-section" || control.Name == "start-install" || control.Name == "cancel-install")
                        important.Add(new { name = control.Name, bounds = control.Bounds.ToString(), font = control.Font.Name, pixels = control.Font.Size, enabled = control.Enabled, text = control.Text });
                }
                if (failures.Count != 0) valid = false;
                string path = Path.Combine(output, "installer-" + state + "-" + dpi + ".png");
                using (Bitmap image = new Bitmap(form.Width, form.Height))
                {
                    form.DrawToBitmap(image, new Rectangle(Point.Empty, image.Size));
                    image.Save(path, ImageFormat.Png);
                }
                results.Add(new { state = state, dpi = dpi, nativeDpi = currentDpi, size = form.ClientSize.ToString(), failures = failures, controls = important, screenshot = path, previewOnly = true });
                form.Close();
            }
            File.WriteAllText(Path.Combine(output, "layout-report.json"), new JavaScriptSerializer { MaxJsonLength = 1024 * 1024 }.Serialize(results));
            string shortcuts = Path.Combine(output, "shortcut-report.txt");
            try
            {
                VerifyShortcuts(Path.Combine(output, "shortcuts-" + Guid.NewGuid().ToString("N")));
                File.WriteAllText(shortcuts, "Plotline creation, versioned icons, collision rollback, legacy migration and ownership checks passed.");
            }
            catch (Exception error)
            {
                File.WriteAllText(shortcuts, error.ToString());
                valid = false;
            }
            return valid ? 0 : 1;
        }

        private static void VerifyShortcuts(string output)
        {
            string root = Path.Combine(output, "install"), foreign = Path.Combine(output, "other-app.exe");
            Directory.CreateDirectory(root);
            string executable = Path.Combine(root, "Code-agent.exe");
            File.WriteAllText(executable, "shortcut test target");
            File.WriteAllText(foreign, "unrelated shortcut test target");
            string[] current = new[] { Path.Combine(output, "Desktop", "Plotline.lnk"), Path.Combine(output, "Programs", "Plotline", "Plotline.lnk") };
            string[] legacy = new[] { Path.Combine(output, "Desktop", "Code-agent.lnk"), Path.Combine(output, "Programs", "Code-agent", "Code-agent.lnk") };
            InstallCommon.ShortcutLocations = () => current;
            InstallCommon.LegacyShortcutLocations = () => legacy;
            WriteShortcut(legacy[0], executable);
            WriteShortcut(legacy[1], foreign);
            WriteShortcut(current[1], foreign);
            try
            {
                InstallCommon.CreateShortcuts(root);
                throw new InvalidOperationException("The other application's shortcut was accepted");
            }
            catch (InvalidOperationException error)
            {
                if (!error.Message.Contains(current[1])) throw;
            }
            if (File.Exists(current[0]) || !legacy.All(File.Exists) || !ReadShortcutTarget(current[1]).Equals(foreign, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("Shortcut collision did not preserve existing links and roll back the new link");
            File.Delete(current[1]);
            if (InstallCommon.CreateShortcuts(root).Length != 2 || current.Any(path => !ReadShortcutTarget(path).Equals(executable, StringComparison.OrdinalIgnoreCase)))
                throw new InvalidOperationException("Plotline shortcuts must target the unchanged executable path");
            if (current.Any(path => !ReadShortcutProperty(path, "IconLocation").Equals(executable + ",0", StringComparison.OrdinalIgnoreCase)))
                throw new InvalidOperationException("A legacy payload must fall back to the executable icon");
            string icon = WriteIcon(root, SystemIcons.Application);
            byte[] oldLink = File.ReadAllBytes(current[0]);
            WriteShortcut(current[1], foreign);
            try
            {
                InstallCommon.CreateShortcuts(root);
                throw new InvalidOperationException("The versioned icon upgrade accepted a foreign shortcut");
            }
            catch (InvalidOperationException error)
            {
                if (!error.Message.Contains(current[1])) throw;
            }
            if (!File.ReadAllBytes(current[0]).SequenceEqual(oldLink))
                throw new InvalidOperationException("The failed upgrade must restore the original shortcut");
            File.Delete(current[1]);
            InstallCommon.CreateShortcuts(root);
            if (current.Any(path => !ReadShortcutProperty(path, "IconLocation").Equals(icon + ",0", StringComparison.OrdinalIgnoreCase)
                || !ReadShortcutTarget(path).Equals(executable, StringComparison.OrdinalIgnoreCase)))
                throw new InvalidOperationException("Both shortcuts must use the packaged icon and open the existing executable");
            string secondIcon = WriteIcon(root, SystemIcons.Warning);
            InstallCommon.CreateShortcuts(root);
            if (current.Any(path => !ReadShortcutProperty(path, "IconLocation").Equals(executable + ",0", StringComparison.OrdinalIgnoreCase)))
                throw new InvalidOperationException("Two candidate icons must fall back to the executable");
            File.Copy(secondIcon, icon, true);
            File.Delete(secondIcon);
            InstallCommon.CreateShortcuts(root);
            if (current.Any(path => !ReadShortcutProperty(path, "IconLocation").Equals(executable + ",0", StringComparison.OrdinalIgnoreCase)))
                throw new InvalidOperationException("The icon filename must match its content digest");
            InstallCommon.RemoveLegacyShortcuts(root);
            if (File.Exists(legacy[0]) || !ReadShortcutTarget(legacy[1]).Equals(foreign, StringComparison.OrdinalIgnoreCase) || !current.All(File.Exists))
                throw new InvalidOperationException("Legacy migration must remove only the old link pointing to this installation");
            InstallCommon.RemoveOwnedShortcuts(root, current.Concat(legacy));
            if (current.Any(File.Exists) || !File.Exists(legacy[1])) throw new InvalidOperationException("Cleanup must preserve unrelated shortcuts");
        }

        private static string WriteIcon(string root, Icon icon)
        {
            byte[] data;
            using (MemoryStream stream = new MemoryStream()) { icon.Save(stream); data = stream.ToArray(); }
            string directory = Path.Combine(root, "desktop", "icons");
            Directory.CreateDirectory(directory);
            string digest;
            using (SHA256 sha = SHA256.Create()) digest = BitConverter.ToString(sha.ComputeHash(data)).Replace("-", "").ToLowerInvariant();
            string path = Path.Combine(directory, "plotline-" + digest + ".ico");
            File.WriteAllBytes(path, data);
            return path;
        }

        private static void WriteShortcut(string path, string target)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            object shell = InstallCommon.Shell(), link = null;
            try
            {
                link = InstallCommon.Shortcut(shell, path);
                InstallCommon.Set(link, "TargetPath", target);
                link.GetType().InvokeMember("Save", System.Reflection.BindingFlags.InvokeMethod, null, link, null);
            }
            finally { InstallCommon.Release(link); InstallCommon.Release(shell); }
        }

        private static string ReadShortcutTarget(string path)
        {
            return ReadShortcutProperty(path, "TargetPath");
        }

        private static string ReadShortcutProperty(string path, string name)
        {
            if (!File.Exists(path)) return "";
            object shell = InstallCommon.Shell(), link = null;
            try
            {
                link = InstallCommon.Shortcut(shell, path);
                return Convert.ToString(InstallCommon.Get(link, name));
            }
            finally { InstallCommon.Release(link); InstallCommon.Release(shell); }
        }

        private static IEnumerable<Control> Walk(Control root)
        {
            yield return root;
            foreach (Control child in root.Controls)
                foreach (Control descendant in Walk(child)) yield return descendant;
        }
    }
}
