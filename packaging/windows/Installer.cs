// Build with scripts/build_windows_release.py. Setup never starts FreeCAD.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;

internal static class Installer
{
    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            if (args.Length == 2 && args[0] == "--extract")
            {
                Extract(Path.GetFullPath(args[1]));
                return 0;
            }
            if (args.Length != 0) return 2;
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new SetupWindow());
            return 0;
        }
        catch (Exception error)
        {
            if (args.Length == 0) MessageBox.Show(error.Message, "FreeCADMCPServer setup");
            return 1;
        }
    }

    internal static void Extract(string destination)
    {
        if (Directory.Exists(destination) || File.Exists(destination))
            throw new IOException("Choose a fresh installation directory. Existing files are preserved.");
        Directory.CreateDirectory(destination);
        string prefix = Path.GetFullPath(destination).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
        using (Stream input = Assembly.GetExecutingAssembly().GetManifestResourceStream("FreeCADMCPServer.Payload.zip"))
        using (ZipArchive archive = new ZipArchive(input, ZipArchiveMode.Read))
        {
            foreach (ZipArchiveEntry entry in archive.Entries)
            {
                string target = Path.GetFullPath(Path.Combine(destination, entry.FullName));
                if (!target.StartsWith(prefix, StringComparison.OrdinalIgnoreCase) || entry.FullName.Contains(":"))
                    throw new IOException("Invalid installer archive member.");
                if (String.IsNullOrEmpty(entry.Name)) Directory.CreateDirectory(target);
                else
                {
                    Directory.CreateDirectory(Path.GetDirectoryName(target));
                    using (Stream source = entry.Open())
                    using (FileStream output = new FileStream(target, FileMode.CreateNew, FileAccess.Write))
                        source.CopyTo(output);
                }
            }
        }
    }

    internal static string Quote(string value)
    {
        if (value.Contains("\"") || value.Contains("\r") || value.Contains("\n"))
            throw new ArgumentException("A path contains an unsupported quote or newline.");
        return "\"" + value.TrimEnd('\\') + "\"";
    }

    internal static void Prepare(string payload, string nativeTarget, bool codex)
    {
        string script = Path.Combine(payload, "scripts", "Setup.ps1");
        string shell = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System),
            "WindowsPowerShell", "v1.0", "powershell.exe");
        string arguments = "-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File " + Quote(script)
            + " -Wheelhouse " + Quote(Path.Combine(payload, "wheelhouse"))
            + " -Integration " + (codex ? "standalone" : "none");
        if (!String.IsNullOrWhiteSpace(nativeTarget))
            arguments += " -FreeCADCmd " + Quote(nativeTarget) + " -ShortcutMode headless";
        ProcessStartInfo start = new ProcessStartInfo(shell, arguments);
        start.UseShellExecute = false;
        start.CreateNoWindow = true;
        start.RedirectStandardOutput = true;
        start.RedirectStandardError = true;
        start.StandardOutputEncoding = Encoding.UTF8;
        start.StandardErrorEncoding = Encoding.UTF8;
        start.WorkingDirectory = payload;
        using (StreamWriter log = new StreamWriter(Path.Combine(payload, "setup.log"), false, new UTF8Encoding(false)))
        using (Process process = new Process())
        {
            process.StartInfo = start;
            object guard = new object();
            DataReceivedEventHandler receive = delegate(object sender, DataReceivedEventArgs e)
            {
                if (e.Data != null) lock (guard) { log.WriteLine(e.Data); log.Flush(); }
            };
            process.OutputDataReceived += receive;
            process.ErrorDataReceived += receive;
            process.Start();
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            process.WaitForExit();
            if (process.ExitCode != 0) throw new IOException("Runtime setup failed. See " + Path.Combine(payload, "setup.log")
                + ". Existing CAD models and previous runtimes remain available. Correct the prerequisite and run Install.cmd in this folder to retry.");
        }
    }

    private sealed class SetupWindow : Form
    {
        private readonly TextBox destination = new TextBox();
        private readonly TextBox nativeTarget = new TextBox();
        private readonly CheckBox codex = new CheckBox();
        private readonly Button install = new Button();
        private readonly Label status = new Label();
        private bool busy;

        internal SetupWindow()
        {
            Text = "FreeCADMCPServer setup";
            ClientSize = new Size(700, 460);
            Font = new Font("Segoe UI", 10);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            Controls.Add(new Label { Text = "FreeCADMCPServer", Left = 30, Top = 24, Width = 640, Height = 40,
                Font = new Font("Segoe UI", 22, FontStyle.Bold) });
            Controls.Add(new Label { Left = 30, Top = 78, Width = 640, Height = 65,
                Text = "Live and headless CAD tools for MCP clients and Python.\r\nRequires Windows x64, Python 3.13 with the py launcher, and FreeCAD 1.0+.\r\nThe runtime and pinned dependencies are bundled. No administrator access needed." });
            Controls.Add(new Label { Text = "Release files (choose a new folder)", Left = 30, Top = 158, Width = 640 });
            destination.SetBounds(30, 184, 640, 28);
            destination.Text = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Programs", "FreeCADMCPServer", Assembly.GetExecutingAssembly().GetName().Version.ToString(),
                DateTime.Now.ToString("yyyyMMdd-HHmmss"));
            Controls.Add(destination);
            Controls.Add(new Label { Text = "Optional FreeCADCmd.exe path (blank preserves an existing binding or detects FreeCAD)",
                Left = 30, Top = 228, Width = 640 });
            nativeTarget.SetBounds(30, 254, 640, 28);
            Controls.Add(nativeTarget);
            codex.Text = "Register the app-owned Codex plugin (requires Codex CLI)";
            codex.SetBounds(30, 302, 640, 26);
            codex.Checked = true;
            Controls.Add(codex);
            status.SetBounds(30, 340, 640, 48);
            status.Text = "MIT license. CAD models and retained runtime history remain in your stable application folder.";
            Controls.Add(status);
            install.Text = "Install"; install.SetBounds(540, 402, 130, 34);
            install.Click += InstallClicked;
            Controls.Add(install);
            FormClosing += delegate(object sender, FormClosingEventArgs e) { if (busy) e.Cancel = true; };
        }

        private async void InstallClicked(object sender, EventArgs e)
        {
            if (install.Text == "Close") { Close(); return; }
            string folder;
            try { folder = Path.GetFullPath(destination.Text); }
            catch (Exception error) { MessageBox.Show(this, error.Message, "Choose a valid folder"); return; }
            string target = nativeTarget.Text.Trim();
            bool integrate = codex.Checked;
            busy = true;
            destination.Enabled = nativeTarget.Enabled = codex.Enabled = install.Enabled = false;
            status.Text = "Installing the verified runtime and Start menu shortcut. This may take a minute...";
            try
            {
                await Task.Run(delegate { Extract(folder); Prepare(folder, target, integrate); });
                status.Text = "Installed. Open FreeCADMCPServer from the Start menu to inspect the installation.\r\nThe release folder contains the README, source and MIT license.";
                install.Text = "Close";
            }
            catch (Exception error)
            {
                status.Text = "Installation did not finish. The release folder and log were retained.";
                MessageBox.Show(this, error.Message, "Setup needs attention", MessageBoxButtons.OK, MessageBoxIcon.Error);
                install.Text = "Close";
            }
            finally { busy = false; install.Enabled = true; }
        }
    }
}
