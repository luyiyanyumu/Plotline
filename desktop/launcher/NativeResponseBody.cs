// C# 5 / .NET Framework compatible. No WinForms or WebView2 dependency.
using System;
using System.IO;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace CodeAgent.DesktopLauncher
{
    internal static class NativeResponseBody
    {
        // Valid calls take ownership of the stream. Even a synchronous custom
        // ReadAsync implementation, cancellation callback or Dispose cannot run
        // on the caller's UI thread. maxBytes bounds both work and retained data.
        internal static Task<string> ReadAsync(Stream body, int maxBytes, int timeoutMilliseconds,
            CancellationToken cancellation, Action disposeResponse = null)
        {
            if (body == null) throw new ArgumentNullException("body");
            if (maxBytes < 1) throw new ArgumentOutOfRangeException("maxBytes");
            if (timeoutMilliseconds < 1) throw new ArgumentOutOfRangeException("timeoutMilliseconds");
            return Task.Run(async delegate
            {
                OwnedBody owned = new OwnedBody(body, disposeResponse);
                CancellationTokenSource readCancellation = new CancellationTokenSource();
                using (CancellationTokenSource deadlineCancellation = CancellationTokenSource.CreateLinkedTokenSource(cancellation))
                {
                    Task deadline = Task.Delay(timeoutMilliseconds, deadlineCancellation.Token);
                    Task<string> read = Task.Run(async delegate
                    {
                        try
                        {
                            cancellation.ThrowIfCancellationRequested();
                            readCancellation.Token.ThrowIfCancellationRequested();
                            using (MemoryStream bytes = new MemoryStream(Math.Min(maxBytes, 4096)))
                            {
                                byte[] buffer = new byte[Math.Min(maxBytes, 4096)];
                                while (bytes.Length < maxBytes)
                                {
                                    cancellation.ThrowIfCancellationRequested();
                                    readCancellation.Token.ThrowIfCancellationRequested();
                                    int wanted = Math.Min(buffer.Length, maxBytes - (int)bytes.Length);
                                    int count = await body.ReadAsync(buffer, 0, wanted, readCancellation.Token).ConfigureAwait(false);
                                    if (count == 0) break;
                                    bytes.Write(buffer, 0, count);
                                }
                                return Encoding.UTF8.GetString(bytes.ToArray()).TrimStart('\uFEFF');
                            }
                        }
                        finally { owned.Dispose(); }
                    });
                    // A timed-out stream can finish later. Observe that task
                    // without waiting for an uncooperative I/O implementation.
                    read.ContinueWith(delegate(Task<string> failed) { var observed = failed.Exception; }, CancellationToken.None,
                        TaskContinuationOptions.OnlyOnFaulted | TaskContinuationOptions.ExecuteSynchronously, TaskScheduler.Default);
                    if (await Task.WhenAny(read, deadline).ConfigureAwait(false) == read)
                    {
                        deadlineCancellation.Cancel();
                        try { return await read.ConfigureAwait(false); }
                        finally { readCancellation.Dispose(); }
                    }
                    // Cancel/Dispose can themselves contain synchronous work;
                    // don't delay the returned deadline/cancellation for it.
                    Task.Run(delegate
                    {
                        try { readCancellation.Cancel(); }
                        catch (Exception) { }
                        finally { owned.Dispose(); readCancellation.Dispose(); }
                    });
                    cancellation.ThrowIfCancellationRequested();
                    throw new TimeoutException("应用服务错误详情读取超时。");
                }
            });
        }

        private sealed class OwnedBody : IDisposable
        {
            private readonly Stream body;
            private readonly Action disposeResponse;
            private int disposed;

            internal OwnedBody(Stream body, Action disposeResponse)
            {
                this.body = body;
                this.disposeResponse = disposeResponse;
            }

            public void Dispose()
            {
                if (Interlocked.Exchange(ref disposed, 1) != 0) return;
                try { body.Dispose(); }
                catch (Exception) { }
                finally
                {
                    if (disposeResponse != null) try { disposeResponse(); } catch (Exception) { }
                }
            }
        }
    }
}
