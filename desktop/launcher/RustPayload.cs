using System;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace CodeAgent.DesktopLauncher
{
    // A portable release publishes an immutable runtime only after extraction
    // succeeds. Conversations, settings and workspaces live outside this cache.
    internal static class RustPayload
    {
        private const string Complete = ".payload-ready";

        internal static string Open()
        {
            string configured = Environment.GetEnvironmentVariable("CODE_AGENT_RUST_CACHE");
            if (!String.IsNullOrEmpty(configured) && !Path.IsPathRooted(configured))
                throw new ArgumentException("CODE_AGENT_RUST_CACHE 需要使用绝对路径。");
            string cache = Path.GetFullPath(String.IsNullOrEmpty(configured)
                ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "PlotlineRust", "runtime")
                : configured);
            string digest = Encoding.ASCII.GetString(Bootstrap.Resource("Plotline.RustPayload.sha256")).Trim();
            if (!System.Text.RegularExpressions.Regex.IsMatch(digest, "^[a-f0-9]{64}$"))
                throw new InvalidDataException("内置运行组件校验信息无效。");
            Directory.CreateDirectory(cache);
            string first = SelectRoot(cache, digest);
            if (IsReady(first, digest)) return first;

            using (Form dialog = new Form())
            using (CancellationTokenSource cancel = new CancellationTokenSource())
            {
                dialog.Text = "Plotline Rust";
                dialog.ClientSize = new Size(430, 95);
                dialog.FormBorderStyle = FormBorderStyle.FixedDialog;
                dialog.StartPosition = FormStartPosition.CenterScreen;
                dialog.MinimizeBox = false;
                dialog.MaximizeBox = false;
                dialog.AutoScaleMode = AutoScaleMode.Dpi;
                using (Icon icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath))
                {
                    dialog.Icon = icon;
                    Label caption = new Label { Text = "首次启动，正在准备工作台组件…", AutoSize = true, Left = 20, Top = 18 };
                    ProgressBar bar = new ProgressBar { Left = 20, Top = 50, Width = 390, Height = 18 };
                    dialog.Controls.Add(caption);
                    dialog.Controls.Add(bar);
                    string result = null;
                    Exception failure = null;
                    bool finished = false;
                    dialog.FormClosing += delegate(object sender, FormClosingEventArgs args)
                    {
                        if (!finished) { args.Cancel = true; cancel.Cancel(); caption.Text = "正在取消…"; }
                    };
                    dialog.Shown += async delegate
                    {
                        try
                        {
                            IProgress<int> progress = new Progress<int>(delegate(int n) { if (!bar.IsDisposed) bar.Value = n; });
                            result = await Task.Run(() => Prepare(cache, digest, progress, cancel.Token));
                        }
                        catch (OperationCanceledException) { }
                        catch (Exception error) { failure = error; }
                        finally { finished = true; dialog.Close(); }
                    };
                    dialog.ShowDialog();
                    if (failure != null) throw new IOException("未能准备桌面组件：" + failure.Message, failure);
                    if (result == null) throw new OperationCanceledException();
                    return result;
                }
            }
        }

        private static bool IsReady(string root, string digest)
        {
            string marker = Path.Combine(root, Complete);
            return File.Exists(marker) && File.ReadAllText(marker) == digest
                && File.Exists(Path.Combine(root, "desktop-runtime.json"))
                && File.Exists(Path.Combine(root, "rust-agent", "plotline-engine.exe"))
                && File.Exists(Path.Combine(root, "runtimes", "python", "python.exe"))
                && File.Exists(Path.Combine(root, "runtimes", "node", "node.exe"))
                && File.Exists(Path.Combine(root, "runtimes", "webview2", "msedgewebview2.exe"))
                && File.Exists(Path.Combine(root, "runtimes", "language-tools.json"))
                && File.Exists(Path.Combine(root, "runtimes", "language-servers", "markdown", "marksman.exe"))
                && File.Exists(Path.Combine(root, "web", "dist", "index.html"));
        }

        private static string SelectRoot(string cache, string digest)
        {
            string prefix = Path.Combine(cache, digest.Substring(0, 24));
            string root = prefix;
            for (int n = 1; Directory.Exists(root) && !IsReady(root, digest); n++)
                root = prefix + "-" + n;
            return root;
        }

        private static string Prepare(string cache, string digest, IProgress<int> progress, CancellationToken cancel)
        {
            string key = Bootstrap.Hash(Encoding.UTF8.GetBytes(cache.ToUpperInvariant() + digest));
            using (Mutex mutex = new Mutex(false, @"Local\PlotlineRustExtract-" + key))
            {
                try
                {
                    while (!mutex.WaitOne(200)) cancel.ThrowIfCancellationRequested();
                }
                catch (AbandonedMutexException) { }
                try
                {
                    cancel.ThrowIfCancellationRequested();
                    string root = SelectRoot(cache, digest);
                    if (IsReady(root, digest)) return root;
                    string stage = Path.Combine(cache, ".unpack-" + Guid.NewGuid().ToString("N").Substring(0, 12));
                    Directory.CreateDirectory(stage);
                    try
                    {
                        using (Stream stream = CodeAgent.Installer.PayloadSource.OpenAppendedFile(digest))
                        using (ZipArchive archive = new ZipArchive(stream, ZipArchiveMode.Read))
                            Extract(archive, stage, progress, cancel);
                        cancel.ThrowIfCancellationRequested();
                        File.WriteAllText(Path.Combine(stage, Complete), digest);
                        if (!IsReady(stage, digest)) throw new InvalidDataException("内置运行组件不完整。");
                        Directory.Move(stage, root);
                        return root;
                    }
                    finally
                    {
                        if (Directory.Exists(stage) && String.Equals(Path.GetDirectoryName(Path.GetFullPath(stage)), cache, StringComparison.OrdinalIgnoreCase))
                            Directory.Delete(stage, true);
                    }
                }
                finally { mutex.ReleaseMutex(); }
            }
        }

        private static void Extract(ZipArchive archive, string stage, IProgress<int> progress, CancellationToken cancel)
        {
            string prefix = Path.GetFullPath(stage) + Path.DirectorySeparatorChar;
            long total = 0, done = 0;
            foreach (ZipArchiveEntry item in archive.Entries) total += item.Length;
            int last = -1;
            byte[] buffer = new byte[128 * 1024];
            foreach (ZipArchiveEntry item in archive.Entries)
            {
                cancel.ThrowIfCancellationRequested();
                string name = item.FullName;
                string path = Path.GetFullPath(Path.Combine(stage, name));
                if (name.Contains(":") || !path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("内置组件路径无效。");
                if (item.Name.Length == 0) { Directory.CreateDirectory(path); continue; }
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                using (Stream source = item.Open())
                using (Stream output = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                {
                    int count;
                    while ((count = source.Read(buffer, 0, buffer.Length)) > 0)
                    {
                        cancel.ThrowIfCancellationRequested();
                        output.Write(buffer, 0, count);
                        done += count;
                        int percent = (int)(100 * done / Math.Max(1L, total));
                        if (percent != last) { progress.Report(percent); last = percent; }
                    }
                }
            }
        }
    }
}
