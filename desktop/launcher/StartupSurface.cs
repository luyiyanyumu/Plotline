using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace CodeAgent.DesktopLauncher
{
    internal sealed class StartupSurface : Control
    {
        private static readonly Color Canvas = Color.FromArgb(246, 248, 252);
        private static readonly Color Ink = Color.FromArgb(31, 45, 69);
        private static readonly Color Muted = Color.FromArgb(84, 101, 126);
        private static readonly Color Border = Color.FromArgb(209, 218, 232);
        private static readonly Color Violet = Color.FromArgb(91, 77, 191);
        private static readonly Color Teal = Color.FromArgb(32, 126, 121);
        private const int PulseMs = 640;
        private const float DesignHeight = 332;
        // These are the three traces between each service and the central chip.
        private static readonly PointF[][] Traces = {
            new[] { new PointF(48,-20), new PointF(73,-20), new PointF(98,-45), new PointF(149,-45), new PointF(158,-54), new PointF(183,-54) },
            new[] { new PointF(48,0), new PointF(88,0), new PointF(106,-18), new PointF(147,-18), new PointF(164,-1), new PointF(211,-1) },
            new[] { new PointF(48,20), new PointF(76,20), new PointF(99,43), new PointF(141,43) }
        };

        private readonly Bitmap mark;
        private readonly Font wordmark = new Font("Segoe UI", 46, FontStyle.Bold, GraphicsUnit.Pixel);
        private readonly Font subtitle = new Font("Microsoft YaHei UI", 16, FontStyle.Regular, GraphicsUnit.Pixel);
        private readonly Font caption = new Font("Microsoft YaHei UI", 13, FontStyle.Regular, GraphicsUnit.Pixel);
        private readonly Font digits = new Font("Consolas", 15, FontStyle.Bold, GraphicsUnit.Pixel);
        private readonly Timer pulse = new Timer { Interval = 32 };
        private readonly Stopwatch clock = new Stopwatch();
        private bool sampled, backend, frontend, pulseBackend, pulseFrontend;

        [DllImport("user32.dll", EntryPoint = "SystemParametersInfoW")]
        private static extern bool GetSystemAnimation(uint action, uint param, out int enabled, uint flags);

        public StartupSurface()
        {
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint |
                     ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
            Dock = DockStyle.Fill;
            TabStop = false;
            AccessibleRole = AccessibleRole.StaticText;
            AccessibleName = ProductBrand.Name;
            using (Stream stream = typeof(StartupSurface).Assembly.GetManifestResourceStream("CodeAgent.StartupMark.png"))
            using (Image original = Image.FromStream(stream))
                mark = new Bitmap(original);
            pulse.Tick += delegate {
                if (clock.ElapsedMilliseconds >= PulseMs) StopPulse();
                Invalidate();
            };
            ShowStarting();
        }

        public void ShowStarting()
        {
            StopPulse();
            sampled = backend = frontend = false;
            UpdateDescription();
            Invalidate();
        }

        public void ShowServices(bool backendReady, bool frontendReady)
        {
            if (sampled && backendReady == backend && frontendReady == frontend) return;
            pulseBackend = backendReady && !backend;
            pulseFrontend = frontendReady && !frontend;
            sampled = true;
            backend = backendReady;
            frontend = frontendReady;
            UpdateDescription();
            StopPulse();
            int enabled;
            if ((pulseBackend || pulseFrontend) && Visible && IsHandleCreated &&
                !SystemInformation.HighContrast && GetSystemAnimation(0x1042, 0, out enabled, 0) && enabled != 0)
            {
                clock.Restart();
                pulse.Start();
            }
            Invalidate();
        }

        private int ReadyCount { get { return (backend ? 1 : 0) + (frontend ? 1 : 0); } }
        private string Headline { get { return !sampled ? "正在启动应用服务…" : ReadyCount == 2 ? "应用服务已就绪" : "正在准备工作台…"; } }
        private string ServiceText(string name, bool ready) { return name + " · " + (ready ? "已就绪" : sampled ? "准备中" : "待检测"); }

        private void UpdateDescription()
        {
            Text = Headline + "  应用服务 " + (sampled ? ReadyCount.ToString() : "—") + " / 2 已就绪。" +
                ServiceText("后端服务", backend) + "，" + ServiceText("界面服务", frontend);
            AccessibleDescription = Text;
        }

        private void StopPulse() { pulse.Stop(); clock.Reset(); }
        protected override void OnVisibleChanged(EventArgs e)
        {
            base.OnVisibleChanged(e);
            if (!Visible && pulse != null) StopPulse();
        }
        protected override void Dispose(bool disposing)
        {
            if (disposing) {
                pulse.Dispose(); mark.Dispose(); wordmark.Dispose(); subtitle.Dispose(); caption.Dispose(); digits.Dispose();
            }
            base.Dispose(disposing);
        }

        private static GraphicsPath Rounded(RectangleF r, float radius)
        {
            GraphicsPath path = new GraphicsPath();
            float d = 2 * radius;
            path.AddArc(r.X, r.Y, d, d, 180, 90); path.AddArc(r.Right-d, r.Y, d, d, 270, 90);
            path.AddArc(r.Right-d, r.Bottom-d, d, d, 0, 90); path.AddArc(r.X, r.Bottom-d, d, d, 90, 90);
            path.CloseFigure();
            return path;
        }

        private static void Dot(Graphics g, Brush brush, float x, float y, float r)
        { g.FillEllipse(brush, x-r, y-r, 2*r, 2*r); }

        private static void DrawGrid(Graphics g)
        {
            using (var near = new SolidBrush(Color.FromArgb(71, 141, 156, 186)))
            using (var far = new SolidBrush(Color.FromArgb(37, 141, 156, 186))) {
                for (int y=-80; y<=80; y+=12) for (int x=-252; x<=252; x+=12) {
                    float d = x*x/(254f*254f) + y*y/(82f*82f);
                    if (d < 1) Dot(g, d < .55f ? near : far, x, y, .85f);
                }
            }
        }

        private static PointF SignalPosition(PointF[] points, float t)
        {
            float x = points[points.Length-1].X - t*(points[points.Length-1].X-points[0].X);
            for (int i=1; i<points.Length; i++) {
                PointF a=points[i-1], b=points[i];
                if (x <= b.X) return new PointF(x, a.Y+(b.Y-a.Y)*(x-a.X)/(b.X-a.X));
            }
            return points[points.Length-1];
        }

        private static void DrawBus(Graphics g, int direction, bool ready, Color accent, bool signal, float progress, bool contrast)
        {
            GraphicsState previous = g.Save();
            g.ScaleTransform(direction, 1);
            Color line = contrast ? SystemColors.WindowText : ready ? Color.FromArgb(149, accent) : Color.FromArgb(187, 199, 218);
            using (Pen trace = new Pen(line, 1.4f))
            using (Brush terminal = new SolidBrush(ready ? accent : contrast ? SystemColors.Window : Canvas))
            using (Brush glow = new SolidBrush(Color.FromArgb(44, accent)))
            using (Brush live = new SolidBrush(accent)) {
                trace.LineJoin = LineJoin.Round;
                foreach (PointF[] path in Traces) {
                    g.DrawLines(trace, path);
                    PointF p = path[path.Length-1];
                    Dot(g, terminal, p.X, p.Y, 2.8f);
                    g.DrawEllipse(trace, p.X-2.8f, p.Y-2.8f, 5.6f, 5.6f);
                }
                if (signal) {
                    PointF p = SignalPosition(Traces[1], progress);
                    Dot(g, glow, p.X, p.Y, 7); Dot(g, live, p.X, p.Y, 2.9f);
                }
            }
            g.Restore(previous);
        }

        private void DrawChip(Graphics g, bool contrast)
        {
            GraphicsState previous = g.Save();
            g.TranslateTransform(0, 72);
            if (!contrast) DrawGrid(g);
            float progress = Math.Min(1f, clock.ElapsedMilliseconds / (float)PulseMs);
            DrawBus(g, -1, backend, contrast ? SystemColors.Highlight : Violet, clock.IsRunning && pulseBackend, progress, contrast);
            DrawBus(g, 1, frontend, contrast ? SystemColors.Highlight : Teal, clock.IsRunning && pulseFrontend, progress, contrast);
            using (GraphicsPath frame = Rounded(new RectangleF(-48,-48,96,96),18))
            using (Brush paper = new SolidBrush(contrast ? SystemColors.Window : Color.White))
            using (Pen outline = new Pen(contrast ? SystemColors.WindowText : Border, 1.2f))
            using (Pen contact = new Pen(contrast ? SystemColors.WindowText : Color.FromArgb(156,170,195), 2)) {
                contact.StartCap = contact.EndCap = LineCap.Round;
                for (int p = -12; p <= 12; p += 6) {
                    g.DrawLine(contact, p, -52, p, -48); g.DrawLine(contact, p, 48, p, 52);
                }
                g.FillPath(paper, frame); g.DrawPath(outline, frame);
                g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                g.DrawImage(mark, new RectangleF(-36,-36,72,72));
            }
            g.Restore(previous);
        }

        private static void CenterText(Graphics g, string text, Font font, Brush brush, float y, float height)
        {
            using (var format = new StringFormat { Alignment=StringAlignment.Center, LineAlignment=StringAlignment.Center })
                g.DrawString(text, font, brush, new RectangleF(-230, y, 460, height), format);
        }

        private void DrawService(Graphics g, float x, string name, bool ready, Color accent, Brush text, bool contrast)
        {
            Color track = ready ? accent : contrast ? SystemColors.WindowText : Color.FromArgb(211, 220, 233);
            using (Pen pen = new Pen(track, 2.5f)) {
                pen.StartCap = pen.EndCap = LineCap.Round;
                g.DrawLine(pen, x, 288, x+167, 288);
            }
            using (Pen pen = new Pen(ready ? accent : contrast ? SystemColors.WindowText : Muted, 1.4f))
            using (Brush fill = new SolidBrush(pen.Color)) {
                if (ready) Dot(g, fill, x+4, 308, 3.4f);
                else g.DrawEllipse(pen, x+.7f, 304.7f, 6.6f, 6.6f);
            }
            g.DrawString(ServiceText(name,ready), caption, text, x+13, 298.2f);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            bool contrast = SystemInformation.HighContrast;
            g.Clear(contrast ? SystemColors.Window : Canvas);
            if (ClientSize.Width < 1 || ClientSize.Height < 1) return;
            float scale = Math.Min(g.DpiX/96f, Math.Min(ClientSize.Width/500f, ClientSize.Height/(DesignHeight+16)));
            GraphicsState previous = g.Save();
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
            g.TranslateTransform(ClientSize.Width/2f, (ClientSize.Height-DesignHeight*scale)/2f);
            g.ScaleTransform(scale, scale);
            DrawChip(g, contrast);
            using (Brush ink = new SolidBrush(contrast ? SystemColors.WindowText : Ink))
            using (Brush muted = new SolidBrush(contrast ? SystemColors.WindowText : Muted))
            using (Brush paper = new SolidBrush(contrast ? SystemColors.Window : Color.White))
            using (Pen border = new Pen(contrast ? SystemColors.WindowText : Border, 1))
            using (GraphicsPath box = Rounded(new RectangleF(-195,246,390,84),12)) {
                CenterText(g, ProductBrand.Name, wordmark, ink, 140, 59);
                CenterText(g, Headline, subtitle, muted, 204, 29);
                g.FillPath(paper, box); g.DrawPath(border, box);
                g.DrawString("应用服务", caption, ink, -178, 257);
                using (var right = new StringFormat { Alignment = StringAlignment.Far }) {
                    g.DrawString((sampled ? ReadyCount.ToString() : "—")+" / 2", digits, ink,
                        new RectangleF(100,258,78,21), right);
                }
                DrawService(g,-177,"后端服务",backend, contrast ? SystemColors.Highlight : Violet, muted, contrast);
                DrawService(g,10,"界面服务",frontend, contrast ? SystemColors.Highlight : Teal, muted, contrast);
            }
            g.Restore(previous);
        }
    }
}
