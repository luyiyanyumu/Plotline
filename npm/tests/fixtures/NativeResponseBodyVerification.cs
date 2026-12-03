// Disposable STA/WinForms fault injection. No application services, user data,
// browser profile, model requests or external processes are accessed.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace CodeAgent.DesktopLauncher
{
    internal static class NativeResponseBodyVerification
    {
        private static readonly List<object> Rows = new List<object>();
        private static int uiThread;
        private static int failures;
        private static string output;

        [STAThread]
        private static int Main(string[] args)
        {
            output = Path.GetFullPath(args[0]);
            Directory.CreateDirectory(output);
            uiThread = Thread.CurrentThread.ManagedThreadId;
            Application.EnableVisualStyles();
            using (Form form = new Form())
            {
                form.ShowInTaskbar = false;
                form.StartPosition = FormStartPosition.Manual;
                form.Location = new System.Drawing.Point(-30000, -30000);
                form.Shown += async delegate {
                    try
                    {
                        await Case("normal", new ProbeStream("normal"), 1024, 1500, 0, null, 0);
                        await Case("slow-synchronous-read-entry", new ProbeStream("slow-read"), 1024, 2000, 0, null, 10);
                        await Case("never-ending-async-read", new ProbeStream("never"), 128, 180, 0, typeof(TimeoutException), 3);
                        await Case("cancellation-ignoring-read", new ProbeStream("never"), 128, 2000, 90, typeof(OperationCanceledException), 2);
                        await Case("large-utf8-response", new ProbeStream("large"), 128, 1500, 0, null, 0);
                        await Case("read-failure", new ProbeStream("throw"), 128, 1500, 0, typeof(IOException), 0);
                        await Case("slow-synchronous-dispose", new ProbeStream("slow-dispose"), 1024, 2000, 0, null, 10);
                        await Case("already-cancelled", new ProbeStream("never"), 128, 2000, -1, typeof(OperationCanceledException), 0);
                    }
                    catch (Exception error) { failures++; Rows.Add(new { scenario = "fixture", passed = false, error = error.ToString() }); }
                    finally
                    {
                        File.WriteAllText(Path.Combine(output, "report.json"), new JavaScriptSerializer().Serialize(new {
                            passed = failures == 0, scenarios = Rows
                        }), new UTF8Encoding(false));
                        form.Close();
                    }
                };
                Application.Run(form);
            }
            return failures == 0 ? 0 : 1;
        }

        private static async Task Case(string name, ProbeStream body, int maxBytes, int timeout, int cancelAfter, Type expected, int minHeartbeats)
        {
            int heartbeats = 0, responseDisposals = 0;
            bool responseDisposedOnUi = false;
            long maximumGap = 0, previousTick = 0, readElapsed = 0;
            string result = null;
            Exception observed = null;
            Stopwatch clock = Stopwatch.StartNew();
            using (CancellationTokenSource cancellation = new CancellationTokenSource())
            using (System.Windows.Forms.Timer heartbeat = new System.Windows.Forms.Timer { Interval = 20 })
            {
                heartbeat.Tick += delegate {
                    long now = clock.ElapsedMilliseconds;
                    maximumGap = Math.Max(maximumGap, now - previousTick);
                    previousTick = now; heartbeats++;
                };
                heartbeat.Start();
                if (cancelAfter < 0) cancellation.Cancel();
                else if (cancelAfter > 0) cancellation.CancelAfter(cancelAfter);
                try
                {
                    result = await NativeResponseBody.ReadAsync(body, maxBytes, timeout, cancellation.Token, delegate {
                        responseDisposedOnUi |= Thread.CurrentThread.ManagedThreadId == uiThread;
                        Interlocked.Increment(ref responseDisposals);
                    });
                }
                catch (Exception error) { observed = error; }
                readElapsed = clock.ElapsedMilliseconds;
                // Cleanup may be scheduled independently after a cancelled I/O.
                Stopwatch cleanup = Stopwatch.StartNew();
                while ((body.Disposals != 1 || responseDisposals != 1) && cleanup.ElapsedMilliseconds < 2000) await Task.Delay(10);
                maximumGap = Math.Max(maximumGap, clock.ElapsedMilliseconds - previousTick);
                heartbeat.Stop();
            }
            string reason = null;
            if (expected == null && observed != null) reason = "Unexpected " + observed.GetType().Name;
            else if (expected != null && (observed == null || !expected.IsInstanceOfType(observed))) reason = "Expected " + expected.Name;
            else if (body.ReadOnUi || body.DisposeOnUi || responseDisposedOnUi) reason = "Stream I/O or disposal ran on the UI thread";
            else if (maximumGap > 400) reason = "UI heartbeat gap exceeded 400 ms";
            else if (heartbeats < minHeartbeats) reason = "UI message pump did not tick during delayed I/O";
            else if (body.Disposals != 1 || responseDisposals != 1) reason = "Owned resources were not disposed exactly once";
            else if (readElapsed > (cancelAfter > 0 ? 1200 : timeout + 1000)) reason = "I/O did not respect its deadline/cancellation";
            else if (result != null && result.Length > maxBytes) reason = "Decoded error body exceeded its byte allowance";
            else if (name == "large-utf8-response" && (body.Consumed > maxBytes + 1 || String.IsNullOrEmpty(result))) reason = "Large response was not read with a bounded allowance";
            else if (name == "already-cancelled" && body.Reads != 0) reason = "An already cancelled read still touched its input";
            else if (expected == null && name != "large-utf8-response" && result != "fixture-error-body") reason = "Normal body content changed";
            if (reason != null) failures++;
            Rows.Add(new { scenario = name, passed = reason == null, error = reason, elapsedMilliseconds = readElapsed,
                heartbeats = heartbeats, maximumHeartbeatGapMilliseconds = maximumGap, consumedBytes = body.Consumed,
                bodyDisposals = body.Disposals, responseDisposals = responseDisposals,
                exception = observed == null ? null : observed.GetType().Name });
        }

        private sealed class ProbeStream : Stream
        {
            private readonly string mode;
            private readonly byte[] bytes;
            private readonly TaskCompletionSource<int> never = new TaskCompletionSource<int>();
            private int position;
            internal int Disposals, Reads, Consumed;
            internal bool ReadOnUi, DisposeOnUi;

            internal ProbeStream(string value)
            {
                mode = value;
                bytes = Encoding.UTF8.GetBytes(value == "large" ? new string('\u4e2d', 100000) : "fixture-error-body");
            }
            public override int Read(byte[] buffer, int offset, int count)
            {
                Interlocked.Increment(ref Reads); ReadOnUi |= Thread.CurrentThread.ManagedThreadId == uiThread;
                if (mode == "throw") throw new IOException("Synthetic response read failure.");
                if (mode == "slow-read" && position == 0) Thread.Sleep(900);
                int read = Math.Min(count, bytes.Length - position);
                Buffer.BlockCopy(bytes, position, buffer, offset, read); position += read; Consumed += read;
                return read;
            }
            public override Task<int> ReadAsync(byte[] buffer, int offset, int count, CancellationToken cancellation)
            {
                if (mode == "never")
                {
                    Interlocked.Increment(ref Reads); ReadOnUi |= Thread.CurrentThread.ManagedThreadId == uiThread;
                    return never.Task; // Deliberately ignores cancellation until its owner disposes it.
                }
                return Task.FromResult(Read(buffer, offset, count)); // Can block before returning its Task.
            }
            protected override void Dispose(bool disposing)
            {
                Interlocked.Increment(ref Disposals); DisposeOnUi |= Thread.CurrentThread.ManagedThreadId == uiThread;
                if (mode == "slow-dispose") Thread.Sleep(900);
                never.TrySetException(new ObjectDisposedException("Synthetic closed stream."));
                base.Dispose(disposing);
            }
            public override bool CanRead { get { return true; } }
            public override bool CanSeek { get { return false; } }
            public override bool CanWrite { get { return false; } }
            public override long Length { get { return bytes.Length; } }
            public override long Position { get { return position; } set { throw new NotSupportedException(); } }
            public override void Flush() { }
            public override long Seek(long offset, SeekOrigin origin) { throw new NotSupportedException(); }
            public override void SetLength(long value) { throw new NotSupportedException(); }
            public override void Write(byte[] buffer, int offset, int count) { throw new NotSupportedException(); }
        }
    }
}
