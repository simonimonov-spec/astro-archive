// Windows .NET Framework launcher; no machine-wide Python or administrator rights.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;
using System.Runtime.InteropServices;

internal sealed class Launcher : Form
{
    const string Releases = "https://github.com/simonimonov-spec/astro-archive/releases";
    const string ReleaseAPI = "https://api.github.com/repos/simonimonov-spec/astro-archive/releases?per_page=100";
    const string PythonURL = "https://www.python.org/ftp/python/3.13.9/python-3.13.9-embed-amd64.zip";
    const string PipURL = "https://pypi.org/pypi/pip/25.3/json";
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 8000000 };
    static readonly Dictionary<string, Dictionary<string, string>> StartupMessages = ReadStartupMessages();
    static readonly string InstallationRoot = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
    static readonly string Language = ReadLanguage(ProfilePath(InstallationRoot));
    readonly string root = InstallationRoot;
    readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer { Interval = 25 };
    readonly Stopwatch clock = Stopwatch.StartNew();
    readonly List<Button> buttons = new List<Button>();
    ListBox issues;
    readonly CancellationTokenSource stop = new CancellationTokenSource();
    readonly bool preview;
    readonly bool skipUpdateOnce;
    string status = T("initialStatus"), detail = T("initialDetail"), phase = T("initialPhase");
    float progress = .04f;
    Icon logo;
    bool busy;
    string updateTitle, updateVersion, updateDate;
    Dictionary<string, object> manifest;
    string selectedPython;
    string selectedPythonw;
    string Runtime { get { return Path.Combine(root, ".runtime", "python"); } }
    string Python { get { return Path.Combine(Runtime, "python.exe"); } }
    string State { get { return Path.Combine(root, "Backend", "Cache", "data", "launcher.json"); } }
    string UpdateStage { get { return Path.Combine(root, ".runtime", "app-update"); } }

    static Dictionary<string, Dictionary<string, string>> ReadStartupMessages()
    {
        using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("startup-locales.json"))
        using (var reader = new StreamReader(stream, Encoding.UTF8))
            return Json.Deserialize<Dictionary<string, Dictionary<string, string>>>(reader.ReadToEnd());
    }

    // The database folder may be moved; Backend/Cache/data-location.json names it ("folder").
    // A missing, unreadable or invalid pointer, or a missing folder, keeps the default folder.
    static string ProfilePath(string installationRoot)
    {
        string cache = Path.Combine(installationRoot, "Backend", "Cache");
        string folder = Path.Combine(cache, "data");
        try
        {
            string pointer = Path.Combine(cache, "data-location.json");
            if (File.Exists(pointer))
            {
                var value = Json.DeserializeObject(File.ReadAllText(pointer, Encoding.UTF8)) as Dictionary<string, object>;
                object named;
                var text = value != null && value.TryGetValue("folder", out named) ? named as string : null;
                if (!String.IsNullOrWhiteSpace(text) && Directory.Exists(text)) folder = text;
            }
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        catch (ArgumentException) { }
        catch (InvalidOperationException) { }
        catch (NotSupportedException) { }
        return Path.Combine(folder, "profile.json");
    }

    static string ReadLanguage(string profilePath)
    {
        try
        {
            if (!File.Exists(profilePath)) return "en";
            var profile = Json.DeserializeObject(File.ReadAllText(profilePath, Encoding.UTF8)) as Dictionary<string, object>;
            object value;
            if (profile == null || !profile.TryGetValue("preferences", out value)) return "en";
            var preferences = value as Dictionary<string, object>;
            if (preferences == null || !preferences.TryGetValue("languageId", out value)) return "en";
            var id = value as string;
            return id == null ? "en" : StartupMessages.Keys.FirstOrDefault(key => String.Equals(key, id, StringComparison.OrdinalIgnoreCase)) ?? "en";
        }
        catch (IOException) { return "en"; }
        catch (UnauthorizedAccessException) { return "en"; }
        catch (ArgumentException) { return "en"; }
        catch (InvalidOperationException) { return "en"; }
    }

    static string StartupMessage(string language, string key)
    {
        Dictionary<string, string> messages;
        string value;
        return StartupMessages.TryGetValue(language, out messages) && messages.TryGetValue(key, out value)
            ? value : StartupMessages["en"][key];
    }

    static string T(string key, params object[] arguments)
    {
        string value = StartupMessage(Language, key);
        return arguments.Length == 0 ? value : String.Format(CultureInfo.GetCultureInfo(Language), value, arguments);
    }

    [STAThread]
    static int Main(string[] args)
    {
        ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        if (args.Contains("--native-dialog-probe")) { WriteReply(new { ready = true, text = T("nativeProbe") }); return 0; }
        if (args.Contains("--native-dialog")) return NativeDialog();
        using (var window = new Launcher(args.Contains("--preview") || args.Contains("--render"), args.Contains("--render"), args.Contains("--skip-update-once")))
        {
            if (args.Contains("--render"))
            {
                int n = Array.IndexOf(args, "--render");
                if (n + 1 == args.Length) return 2;
                window.CreateControl(); window.progress = .64f;
                window.phase = T("componentsPhase");
                window.status = T("renderReady");
                window.detail = T("renderDetail");
                if (args.Contains("--missing"))
                {
                    window.phase = T("componentsNeeded");
                    window.status = T("downloadRequired");
                    window.detail = T("downloadConsent");
                    window.ShowIssues(new[] { T("renderRuntime"), "NumPy • SciPy • Astropy • Photutils • Pillow", T("renderVerify") });
                    window.AddButton(T("showMissing"), delegate { }); window.AddButton(T("download"), delegate { }); window.AddButton(T("cancel"), delegate { });
                }
                if (args.Contains("--update"))
                {
                    window.ShowUpdate(T("renderUpdateTitle"), T("renderUpdateVersion"), "2026-11-14");
                    window.AddButton(T("downloadUpdate"), delegate { }); window.AddButton(T("skipOnce"), delegate { }); window.AddButton(T("skipVersion"), delegate { });
                }
                window.ShowInTaskbar = false; window.Opacity = 0; window.Show(); window.Refresh();
                using (var bitmap = new Bitmap(window.Width, window.Height))
                { window.DrawToBitmap(bitmap, new Rectangle(Point.Empty, window.Size)); bitmap.Save(args[n + 1]); }
                return 0;
            }
            if (args.Contains("--self-test")) return window.SelfTest();
            string identity = Hash(Encoding.UTF8.GetBytes(window.root.ToLowerInvariant()));
            using (var mutex = new Mutex(false, "Local\\AstroArchive-Launcher-" + identity))
            {
                bool owned;
                try { owned = mutex.WaitOne(0); } catch (AbandonedMutexException) { owned = true; }
                if (!owned) return 0;
                try { Application.Run(window); } finally { mutex.ReleaseMutex(); }
            }
        }
        return 0;
    }

    static void WriteReply(object value)
    {
        using (var stream = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)))
        { stream.Write(Json.Serialize(value)); stream.Flush(); }
    }
    static int NativeDialog()
    {
        try
        {
            string input;
            using (var stream = new StreamReader(Console.OpenStandardInput(), Encoding.UTF8)) input = stream.ReadToEnd();
            var request = Dict(Json.DeserializeObject(input));
            var options = Dict(request["options"]); string kind = Str(request, "kind");
            object value = "";
            // The helper is started by a background process, so Windows would keep its
            // dialog behind the application window. Place the invisible owner over the
            // application window and take the foreground before showing the dialog.
            using (var owner = new Form { TopMost = true, Opacity = 0, ShowInTaskbar = false, Width = 1, Height = 1, StartPosition = FormStartPosition.Manual, FormBorderStyle = FormBorderStyle.None })
            {
                Rect app;
                IntPtr appWindow = NativeWindows.Find(Str(options, "owner"));
                if (appWindow != IntPtr.Zero && NativeWindows.GetWindowRect(appWindow, out app))
                    owner.Location = new Point((app.Left + app.Right) / 2, (app.Top + app.Bottom) / 3);
                owner.Show();
                NativeWindows.TakeForeground(owner.Handle);
                if (kind == "folder")
                {
                    string folder = FolderPicker.Pick(owner.Handle, Str(options, "title"), Str(options, "initialdir"));
                    if (folder != null) value = folder;
                }
                else
                {
                    if (kind != "files" && kind != "file" && kind != "save") throw new ArgumentException(T("unknownDialog"));
                    using (FileDialog dialog = kind == "save" ? (FileDialog)new SaveFileDialog() : new OpenFileDialog())
                    {
                        dialog.Title = Str(options, "title"); dialog.InitialDirectory = Str(options, "initialdir");
                        dialog.FileName = Str(options, "initialfile"); dialog.DefaultExt = Str(options, "defaultextension").TrimStart('.');
                        dialog.RestoreDirectory = true;
                        if (options.ContainsKey("filetypes"))
                        {
                            var filters = new List<string>();
                            foreach (var pair in ArrayValue(options["filetypes"]))
                            {
                                var parts = ArrayValue(pair);
                                string pattern = Convert.ToString(parts[1]).Replace(' ', ';');
                                filters.Add(Convert.ToString(parts[0]).Replace('|', ' ') + " (" + pattern + ")|" + pattern);
                            }
                            if (filters.Count > 0) dialog.Filter = string.Join("|", filters);
                        }
                        if (dialog is OpenFileDialog) ((OpenFileDialog)dialog).Multiselect = kind == "files";
                        if (kind == "files") value = new string[0];
                        if (dialog.ShowDialog(owner) == DialogResult.OK)
                            value = kind == "files" ? (object)((OpenFileDialog)dialog).FileNames : dialog.FileName;
                    }
                }
            }
            WriteReply(new { value = value }); return 0;
        }
        catch (Exception error) { WriteReply(new { error = error.Message }); return 1; }
    }

    struct Rect { public int Left, Top, Right, Bottom; }

    static class NativeWindows
    {
        delegate bool EnumProc(IntPtr window, IntPtr data);
        [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc callback, IntPtr data);
        [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr window);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr window, StringBuilder text, int length);
        [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr window, out Rect rect);
        [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, IntPtr process);
        [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
        [DllImport("user32.dll")] static extern bool AttachThreadInput(uint from, uint to, bool attach);
        [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr window);
        [DllImport("user32.dll")] static extern bool BringWindowToTop(IntPtr window);

        public static IntPtr Find(string title)
        {
            IntPtr found = IntPtr.Zero;
            if (String.IsNullOrEmpty(title)) return found;
            EnumWindows((window, data) =>
            {
                if (!IsWindowVisible(window)) return true;
                var text = new StringBuilder(512); GetWindowText(window, text, text.Capacity);
                if (!text.ToString().Trim().EndsWith(title, StringComparison.Ordinal)) return true;  // title ends with the installation id
                found = window; return false;
            }, IntPtr.Zero);
            return found;
        }

        public static void TakeForeground(IntPtr window)
        {
            uint foreground = GetWindowThreadProcessId(GetForegroundWindow(), IntPtr.Zero), current = GetCurrentThreadId();
            bool attached = foreground != 0 && foreground != current && AttachThreadInput(current, foreground, true);
            try { BringWindowToTop(window); SetForegroundWindow(window); }
            finally { if (attached) AttachThreadInput(current, foreground, false); }
        }
    }

    // The modern Windows folder picker (the Explorer-style IFileOpenDialog with FOS_PICKFOLDERS).
    static class FolderPicker
    {
        [ComImport, Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7")] class FileOpenDialog { }
        [ComImport, Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IShellItem
        {
            void BindToHandler(IntPtr bindContext, ref Guid handler, ref Guid interfaceId, out IntPtr result);
            void GetParent(out IShellItem parent);
            void GetDisplayName(uint kind, [MarshalAs(UnmanagedType.LPWStr)] out string name);
        }
        [ComImport, Guid("42f85136-db7e-439c-85f1-e4075d135fc8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IFileDialog
        {
            [PreserveSig] int Show(IntPtr parent);
            void SetFileTypes(uint count, IntPtr types);
            void SetFileTypeIndex(uint index);
            void GetFileTypeIndex(out uint index);
            void Advise(IntPtr events, out uint cookie);
            void Unadvise(uint cookie);
            void SetOptions(uint options);
            void GetOptions(out uint options);
            void SetDefaultFolder(IShellItem item);
            void SetFolder(IShellItem item);
            void GetFolder(out IShellItem item);
            void GetCurrentSelection(out IShellItem item);
            void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string name);
            void GetFileName([MarshalAs(UnmanagedType.LPWStr)] out string name);
            void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string title);
            void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string label);
            void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string label);
            void GetResult(out IShellItem item);
        }
        [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
        static extern void SHCreateItemFromParsingName(string path, IntPtr bindContext, [MarshalAs(UnmanagedType.LPStruct)] Guid interfaceId, out IShellItem item);
        const uint PickFolders = 0x20, ForceFileSystem = 0x40, PathMustExist = 0x800;
        const uint FileSystemPath = 0x80058000;
        const int Cancelled = unchecked((int)0x800704C7);

        public static string Pick(IntPtr owner, string title, string initial)
        {
            var dialog = (IFileDialog)new FileOpenDialog();
            try
            {
                uint options; dialog.GetOptions(out options);
                dialog.SetOptions(options | PickFolders | ForceFileSystem | PathMustExist);
                if (!String.IsNullOrEmpty(title)) dialog.SetTitle(title);
                if (!String.IsNullOrEmpty(initial) && Directory.Exists(initial))
                {
                    IShellItem start; SHCreateItemFromParsingName(initial, IntPtr.Zero, typeof(IShellItem).GUID, out start);
                    dialog.SetFolder(start);
                }
                int result = dialog.Show(owner);
                if (result == Cancelled) return null;
                if (result != 0) Marshal.ThrowExceptionForHR(result);
                IShellItem chosen; dialog.GetResult(out chosen);
                string path; chosen.GetDisplayName(FileSystemPath, out path);
                return path;
            }
            finally { Marshal.ReleaseComObject(dialog); }
        }
    }

    Launcher(bool isPreview, bool rendering, bool skipUpdate)
    {
        preview = isPreview; skipUpdateOnce = skipUpdate; ClientSize = new Size(600, 590);
        FormBorderStyle = FormBorderStyle.FixedSingle; MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen; BackColor = Color.FromArgb(10, 16, 29);
        DoubleBuffered = true; Font = new Font("Segoe UI", 10);
        using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("logo.ico"))
            if (stream != null) { logo = new Icon(stream); Icon = logo; }
        using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("manifest.json"))
        using (var reader = new StreamReader(stream)) manifest = Json.Deserialize<Dictionary<string, object>>(reader.ReadToEnd());
        Text = T("windowTitle") + " · " + DisplayVersion(Str(manifest, "release_tag"));
        timer.Tick += delegate { Invalidate(new Rectangle(0, 0, Width, 460)); }; timer.Start();
        Shown += async delegate
        {
            if (rendering) return;
            if (preview)
            {
                phase = T("previewPhase");
                status = T("checkFiles");
                detail = T("previewDetail");
                AddButton(T("closePreview"), Close);
                timer.Tick += delegate { progress = .15f + .7f * (float)((Math.Sin(clock.Elapsed.TotalSeconds / 3) + 1) / 2); };
            }
            else await Guard(Start);
        };
        FormClosing += delegate { stop.Cancel(); };
    }

    static string Hash(byte[] bytes)
    { using (var sha = SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant(); }
    static Dictionary<string, object> Dict(object value) { return (Dictionary<string, object>)value; }
    static object[] ArrayValue(object value) { return ((IEnumerable)value).Cast<object>().ToArray(); }
    static string Str(Dictionary<string, object> d, string key) { return d.ContainsKey(key) ? Convert.ToString(d[key]) : ""; }
    static string DisplayVersion(string tag)
    {
        bool preview = tag.EndsWith("-preview", StringComparison.OrdinalIgnoreCase);
        Version version = BetaVersion(preview ? tag.Substring(0, tag.Length - "-preview".Length) : tag);
        if (version == null) return string.IsNullOrWhiteSpace(tag) ? "Beta 1.4" : tag;
        return "Beta " + version + (preview ? " Preview" : "");
    }
    void Update(string text, string sub, float value)
    { status = text; detail = sub; progress = value; Invalidate(); }
    void ClearButtons()
    {
        updateTitle = null;
        foreach (var b in buttons) { Controls.Remove(b); b.Dispose(); } buttons.Clear();
        if (issues != null) { Controls.Remove(issues); issues.Dispose(); issues = null; }
    }
    void ShowIssues(IEnumerable<string> lines)
    {
        issues = new ListBox { Left = 36, Top = 198, Width = 528, Height = 158,
            BackColor = Color.FromArgb(13, 24, 39), ForeColor = Color.FromArgb(208, 226, 238),
            BorderStyle = BorderStyle.FixedSingle, HorizontalScrollbar = true, Font = new Font("Segoe UI", 9) };
        issues.Items.AddRange(lines.Cast<object>().ToArray()); Controls.Add(issues);
    }
    void AddButton(string text, Action action, bool whileBusy = false)
    {
        var b = new Button { Text = text, AutoSize = false, Height = 34, Width = 174,
            Top = 532, Left = 24 + buttons.Count * 187, FlatStyle = FlatStyle.Flat,
            BackColor = Color.FromArgb(23, 42, 61), ForeColor = Color.FromArgb(205, 234, 244), Cursor = Cursors.Hand };
        b.FlatAppearance.BorderColor = Color.FromArgb(48, 81, 100);
        b.Click += delegate { if (!busy || whileBusy) action(); }; buttons.Add(b); Controls.Add(b);
    }
    async Task Guard(Func<Task> action)
    {
        if (busy) return; busy = true;
        try { await action(); }
        catch (OperationCanceledException) { }
        catch (Exception ex)
        {
            phase = T("startupStopped");
            Update(T("startupFailed"), ex.Message, progress);
            ClearButtons(); AddButton(T("retry"), async () => await Guard(Start));
            AddButton(T("close"), Close);
        }
        finally { busy = false; }
    }
    List<string> CheckFiles()
    {
        var missing = new List<string>();
        foreach (var entry in Dict(manifest["files"]))
        {
            string path = Path.GetFullPath(Path.Combine(root, entry.Key.Replace('/', Path.DirectorySeparatorChar)));
            if (!path.StartsWith(root + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException(T("invalidPackagePath"));
            // Working copies can change between releases. Only absent files prevent startup.
            if (!File.Exists(path)) missing.Add(entry.Key);
        }
        return missing;
    }
    async Task Start()
    {
        if (File.Exists(Path.Combine(UpdateStage, "pending.json")))
        {
            BeginUpdate(File.ReadAllText(Path.Combine(UpdateStage, "python.txt")), "--recover");
            return;
        }
        ClearButtons(); phase = T("fileCheckPhase");
        Update(T("checkFiles"), T("fileCheckDetail"), .1f);
        var missing = await Task.Run(() => CheckFiles());
        if (missing.Count > 0)
        {
            phase = T("filesMissing");
            Update(T("restoreFiles"), T("restoreFilesDetail"), .1f);
            ShowIssues(missing);
            AddButton(T("showFiles"), () => MessageBox.Show(this, string.Join("\n", missing), T("filesToRestore"), MessageBoxButtons.OK, MessageBoxIcon.Warning));
            string packagePage = Str(manifest, "release_tag").Contains("preview") ? Releases : Releases + "/tag/" + Uri.EscapeDataString(Str(manifest, "release_tag"));
            AddButton(T("releases"), () => OpenRelease(packagePage)); AddButton(T("close"), Close); return;
        }
        phase = T("componentsPhase");
        Update(T("checkPython"), T("findPython"), .28f);
        string probe = await Probe();
        if (probe != "READY")
        {
            phase = T("componentsNeeded");
            Update(T("downloadRequired"), T("downloadConsent"), .28f);
            ShowIssues(probe.Split(new[] { '\n', '\r' }, StringSplitOptions.RemoveEmptyEntries));
            AddButton(T("showMissing"), () => MessageBox.Show(this, probe, T("requiredComponents")));
            AddButton(T("download"), async () => await Guard(async () => { ClearButtons(); await Install(); await Start(); }));
            AddButton(T("cancel"), Close); return;
        }
        if (skipUpdateOnce || ApplicationIsRunning()) await Launch(T("startCurrent"));
        else await CheckUpdates();
    }

    IEnumerable<string> PythonCandidates()
    {
        yield return Python;
        yield return Path.Combine(root, ".venv", "Scripts", "python.exe");
        foreach (var hive in new[] { Registry.CurrentUser, Registry.LocalMachine })
        using (var core = hive.OpenSubKey(@"Software\Python"))
        {
            if (core == null) continue;
            foreach (string vendor in core.GetSubKeyNames())
            using (var versions = core.OpenSubKey(vendor))
            {
                if (versions == null) continue;
                foreach (string version in versions.GetSubKeyNames().Where(v => v == "3.13" || v == "3.13-64"))
                using (var install = versions.OpenSubKey(version + @"\InstallPath"))
                {
                    if (install == null) continue;
                    string executable = install.GetValue("ExecutablePath") as string;
                    string directory = install.GetValue(null) as string;
                    if (!string.IsNullOrWhiteSpace(executable) && Path.IsPathRooted(executable)) yield return executable;
                    if (!string.IsNullOrWhiteSpace(directory) && Path.IsPathRooted(directory)) yield return Path.Combine(directory, "python.exe");
                }
            }
        }
        // Store-app aliases are scoped to the installed Python 3.13 package.
        yield return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "Microsoft", "WindowsApps", "PythonSoftwareFoundation.Python.3.13_qbz5n2kfra8p0", "python.exe");
        string parent = Path.GetDirectoryName(root);
        if (parent == null) yield break;
        foreach (string folder in Directory.EnumerateDirectories(parent, "Astro*"))
        {
            string name = Path.GetFileName(folder);
            if ((name.StartsWith("AstroArchive", StringComparison.OrdinalIgnoreCase) || name.StartsWith("Astro Archive", StringComparison.OrdinalIgnoreCase))
                && File.Exists(Path.Combine(folder, "AstroArchive.exe")))
                yield return Path.Combine(folder, ".runtime", "python", "python.exe");
        }
    }

    async Task<string> Probe()
    {
        string problem = null;
        foreach (string candidate in PythonCandidates().Distinct(StringComparer.OrdinalIgnoreCase))
        {
            string name = Path.GetFileName(candidate);
            if (!name.StartsWith("python", StringComparison.OrdinalIgnoreCase)) continue;
            string windowless = Path.Combine(Path.GetDirectoryName(candidate), name.Insert(6, "w"));
            if (!File.Exists(candidate) || !File.Exists(windowless)) continue;
            string check;
            try { check = (await Execute(candidate, "-I -B \"" + Path.Combine(root, "Tools", "runtime_probe.py") + "\"", 20000)).Trim(); }
            catch (InvalidOperationException ex) { check = ex.Message; }
            catch (System.ComponentModel.Win32Exception ex) { check = ex.Message; }
            catch (TimeoutException ex) { check = ex.Message; }
            if (check == "READY")
            {
                selectedPython = candidate;
                selectedPythonw = windowless;
                return check;
            }
            if (problem == null) problem = check;
        }
        return T("noPython") + "\n" + (problem ?? string.Join("\n", ArrayValue(manifest["packages"]).Select(Convert.ToString)));
    }
    async Task<string> Execute(string executable, string args, int timeout)
    {
        using (var process = new Process())
        {
            process.StartInfo = new ProcessStartInfo(executable, args) { WorkingDirectory = root,
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8 };
            // Keep the probe and app isolated from Python environment overrides.
            process.StartInfo.EnvironmentVariables.Remove("PYTHONPATH"); process.StartInfo.EnvironmentVariables.Remove("PYTHONHOME");
            process.StartInfo.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            process.Start();
            var output = process.StandardOutput.ReadToEndAsync(); var error = process.StandardError.ReadToEndAsync();
            var deadline = Stopwatch.StartNew();
            while (!process.HasExited)
            {
                if (stop.IsCancellationRequested || deadline.ElapsedMilliseconds > timeout)
                {
                    try { process.Kill(); } catch (InvalidOperationException) { }
                    stop.Token.ThrowIfCancellationRequested();
                    throw new TimeoutException(T("operationTimeout"));
                }
                await Task.Delay(100);
            }
            string text = await output, errors = await error;
            if (process.ExitCode != 0) throw new InvalidOperationException(T("componentFailed") + "\n" + errors.Substring(0, Math.Min(1200, errors.Length)));
            return text;
        }
    }
    async Task<byte[]> Download(string url)
    {
        using (var client = new WebClient())
        using (stop.Token.Register(client.CancelAsync))
        {
            client.Headers[HttpRequestHeader.UserAgent] = "AstroArchive-Launcher";
            return await client.DownloadDataTaskAsync(new Uri(url));
        }
    }
    static void Extract(byte[] bytes, string target)
    {
        Directory.CreateDirectory(target);
        using (var archive = new ZipArchive(new MemoryStream(bytes)))
            foreach (var entry in archive.Entries)
            {
                string path = Path.GetFullPath(Path.Combine(target, entry.FullName.Replace('/', Path.DirectorySeparatorChar)));
                if (!path.StartsWith(Path.GetFullPath(target) + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException(T("invalidArchivePath"));
                if (entry.Name.Length == 0) { Directory.CreateDirectory(path); continue; }
                Directory.CreateDirectory(Path.GetDirectoryName(path)); entry.ExtractToFile(path, true);
            }
    }
    Task Install()
    {
        phase = T("componentsDownload");
        Update(T("downloadPython"), T("pythonSource"), .35f);
        string stage = Path.Combine(root, ".runtime", "prepare-" + Guid.NewGuid().ToString("N"));
        return PrepareRuntime(stage, () => InstallRuntime(stage));
    }

    static async Task PrepareRuntime(string stage, Func<Task> prepare)
    {
        try
        {
            Directory.CreateDirectory(stage);
            await prepare();
        }
        catch (Exception ex)
        {
            LogPreparationFailure(stage, "Python runtime preparation failed", ex);
            throw;
        }
        finally
        {
            try { if (Directory.Exists(stage)) Directory.Delete(stage, true); }
            catch (Exception ex)
            {
                if (!IsFileAccessFailure(ex)) throw;
                LogPreparationFailure(stage, "Python runtime staging cleanup failed", ex);
            }
        }
    }

    static bool IsFileAccessFailure(Exception ex)
    {
        return ex is IOException || ex is UnauthorizedAccessException || ex is System.Security.SecurityException;
    }

    static void LogPreparationFailure(string stage, string operation, Exception ex)
    {
        try
        {
            File.AppendAllText(stage + ".log", DateTimeOffset.UtcNow.ToString("o") + " " + operation +
                Environment.NewLine + ex + Environment.NewLine);
        }
        catch (Exception logError)
        {
            if (!IsFileAccessFailure(logError)) throw;
        }
    }

    async Task InstallRuntime(string stage)
    {
        Extract(await Download(PythonURL), stage);
        // The embeddable runtime ignores registry, PATH, user site and other copies.
        File.WriteAllText(Path.Combine(stage, "python313._pth"), "python313.zip\n.\nsite-packages\n", Encoding.ASCII);
        Update(T("preparePip"), T("pipSource"), .48f);
        var metadata = Dict(Json.DeserializeObject(Encoding.UTF8.GetString(await Download(PipURL))));
        var wheel = ArrayValue(metadata["urls"]).Select(Dict).Single(x => Str(x, "filename") == "pip-25.3-py3-none-any.whl");
        string url = Str(wheel, "url");
        if (new Uri(url).Scheme != "https" || new Uri(url).Host != "files.pythonhosted.org") throw new InvalidDataException(T("unknownLibrarySource"));
        byte[] data = await Download(url);
        if (Hash(data) != Str(Dict(wheel["digests"]), "sha256")) throw new InvalidDataException(T("brokenPip"));
        Extract(data, Path.Combine(stage, "site-packages"));
        Update(T("downloadLibraries"), T("takesMinutes"), .6f);
        await Execute(Path.Combine(stage, "python.exe"), "-I -B -m pip --isolated install --disable-pip-version-check --index-url https://pypi.org/simple --only-binary=:all: --no-cache-dir --target \"" + Path.Combine(stage, "site-packages") + "\" -r \"" + Path.Combine(root, "requirements-lock.txt") + "\"", 1200000);
        string check = (await Execute(Path.Combine(stage, "python.exe"), "-I -B \"" + Path.Combine(root, "Tools", "runtime_probe.py") + "\"", 60000)).Trim();
        if (check != "READY") throw new InvalidOperationException(check);
        // Commit only a complete, tested runtime. Keep the old one for recovery.
        if (Directory.Exists(Runtime)) Directory.Move(Runtime, Runtime + ".previous-" + Guid.NewGuid().ToString("N"));
        Directory.Move(stage, Runtime);
    }
    Dictionary<string, object> ReadState()
    {
        try { return Json.Deserialize<Dictionary<string, object>>(File.ReadAllText(State)) ?? new Dictionary<string, object>(); }
        catch (IOException) { return new Dictionary<string, object>(); }
        catch (ArgumentException) { return new Dictionary<string, object>(); }
        catch (InvalidOperationException) { return new Dictionary<string, object>(); }
    }
    static HashSet<string> SkippedReleases(Dictionary<string, object> state)
    {
        var ids = new HashSet<string>();
        string legacy = Str(state, "skipped_release");
        if (legacy.Length > 0) ids.Add(legacy);
        object saved;
        if (state.TryGetValue("skipped_releases", out saved) && saved is IList)
            foreach (object id in (IList)saved) ids.Add(Convert.ToString(id));
        return ids;
    }
    async Task SkipRelease(string id)
    {
        var state = ReadState();
        var ids = SkippedReleases(state);
        ids.Add(id);
        state["skipped_release"] = id;
        state["skipped_releases"] = ids.ToArray();
        Directory.CreateDirectory(Path.GetDirectoryName(State));
        string temp = State + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllText(temp, Json.Serialize(state));
            if (File.Exists(State)) File.Replace(temp, State, null); else File.Move(temp, State);
        }
        finally { if (File.Exists(temp)) File.Delete(temp); }
        await Launch(T("skippedVersion"));
    }
    static Version BetaVersion(string tag)
    {
        if (string.Equals(tag, "beta1-launcher", StringComparison.OrdinalIgnoreCase)) return new Version(1, 1, 0);
        if (string.Equals(tag, "beta1-mit-update", StringComparison.OrdinalIgnoreCase)) return new Version(1, 0, 0);
        var match = System.Text.RegularExpressions.Regex.Match(tag, @"\Abeta([0-9]{1,9})(?:\.([0-9]{1,9}))?(?:\.([0-9]{1,9}))?\z",
            System.Text.RegularExpressions.RegexOptions.IgnoreCase | System.Text.RegularExpressions.RegexOptions.CultureInvariant);
        if (!match.Success) return null;
        int minor, patch;
        int.TryParse(match.Groups[2].Value, out minor);
        int.TryParse(match.Groups[3].Value, out patch);
        return new Version(int.Parse(match.Groups[1].Value), minor, patch);
    }
    static Dictionary<string, object> SelectUpdate(IEnumerable<Dictionary<string, object>> releases, long currentID, string currentTag, DateTimeOffset cutoff)
    {
        Version current = BetaVersion(currentTag);
        var candidates = releases
            .Where(release => !Convert.ToBoolean(release["draft"])
                && !string.IsNullOrEmpty(Str(release, "published_at"))
                && !string.IsNullOrEmpty(Str(release, "tag_name"))
                && Convert.ToInt64(release["id"]) != currentID
                && Str(release, "tag_name") != currentTag)
            .Select(release => new { Release = release, Published = DateTimeOffset.Parse(Str(release, "published_at")), Version = BetaVersion(Str(release, "tag_name")) })
            .Where(candidate => candidate.Published > cutoff);
        if (current != null)
            return candidates.Where(candidate => candidate.Version != null && candidate.Version > current)
                .OrderByDescending(candidate => candidate.Version).ThenByDescending(candidate => candidate.Published)
                .Select(candidate => candidate.Release).FirstOrDefault();
        return candidates.OrderByDescending(candidate => candidate.Published)
            .Select(candidate => candidate.Release).FirstOrDefault();
    }
    async Task CheckUpdates()
    {
        string resultNote = T("checksDone");
        phase = T("updateCheck");
        Update(T("findRelease"), T("officialReleases"), .82f);
        try
        {
            var request = Download(ReleaseAPI);
            if (await Task.WhenAny(request, Task.Delay(6000)) != request)
                throw new WebException(T("updateTimeout"));
            var releases = ArrayValue(Json.DeserializeObject(Encoding.UTF8.GetString(await request))).Select(Dict);
            var release = SelectUpdate(releases, Convert.ToInt64(manifest["release_id"]), Str(manifest, "release_tag"),
                DateTimeOffset.Parse(Str(manifest, "release_cutoff")));
            if (release != null && !SkippedReleases(ReadState()).Contains(Str(release, "id")))
            {
                var package = UpdatePackage(release);
                ShowUpdate(Str(release, "name"), Str(release, "tag_name"), Str(release, "published_at"));
                if (package != null) AddButton(T("downloadUpdate"), async () => await Guard(() => DownloadUpdate(package)));
                else Update(T("noVerifiedPackage"), T("canContinue"), .86f);
                AddButton(T("skipOnce"), async () => await Guard(() => Launch(T("skippedOnce"))));
                AddButton(T("skipVersion"), async () => await Guard(() => SkipRelease(Str(release, "id"))));
                return;
            }
        }
        catch (WebException)
        { resultNote = T("offline"); }
        catch (ArgumentException)
        { resultNote = T("invalidRelease"); }
        catch (InvalidOperationException)
        { resultNote = T("invalidRelease"); }
        catch (FormatException)
        { resultNote = T("invalidRelease"); }
        catch (KeyNotFoundException)
        { resultNote = T("incompleteRelease"); }
        catch (InvalidCastException)
        { resultNote = T("invalidRelease"); }
        await Launch(resultNote);
    }
    void AddContinue()
    { ClearButtons(); AddButton(T("startThisCopy"), async () => await Guard(() => Launch(T("startCurrent")))); AddButton(T("close"), Close); }
    void ShowUpdate(string title, string version, string published)
    {
        updateTitle = string.IsNullOrWhiteSpace(title) ? version : title;
        updateVersion = version;
        DateTime date;
        updateDate = DateTime.TryParse(published, out date) ? date.ToString("dd.MM.yyyy") : "";
        phase = T("updatePhase");
        Update(T("updateAvailable"), T("updateDetails"), .86f);
    }
    static Dictionary<string, object> UpdatePackage(Dictionary<string, object> release)
    {
        string tag = Str(release, "tag_name");
        if (!System.Text.RegularExpressions.Regex.IsMatch(tag, "^[A-Za-z0-9_.-]+$") || !release.ContainsKey("assets")) return null;
        var valid = new List<Dictionary<string, object>>();
        foreach (var item in ArrayValue(release["assets"]))
        {
            var asset = Dict(item); string name = Str(asset, "name"), digest = Str(asset, "digest");
            long size;
            if (!System.Text.RegularExpressions.Regex.IsMatch(name, @"^AstroArchive_[A-Za-z0-9_.-]+_Windows_x64\.zip$") || !long.TryParse(Str(asset, "size"), out size) || size <= 0 || size > 1000000000) continue;
            if (Str(asset, "browser_download_url") != "https://github.com/simonimonov-spec/astro-archive/releases/download/" + tag + "/" + name || !System.Text.RegularExpressions.Regex.IsMatch(digest, "^sha256:[a-fA-F0-9]{64}$")) continue;
            valid.Add(asset);
        }
        return valid.Count == 1 ? valid[0] : null;
    }
    static string HashFile(string path)
    { using (var stream = File.OpenRead(path)) using (var sha = SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant(); }
    async Task DownloadUpdate(Dictionary<string, object> package)
    {
        stop.Token.ThrowIfCancellationRequested();
        string folder = Path.Combine(root, "Backend", "Cache", "data", "Updates"), name = Str(package, "name");
        string expected = Str(package, "digest").Substring(7).ToLowerInvariant(); long size = Convert.ToInt64(package["size"]);
        string target = Path.Combine(folder, name), temporary = Path.Combine(folder, ".update-" + Guid.NewGuid().ToString("N") + ".part");
        Directory.CreateDirectory(folder);
        using (var cancellation = CancellationTokenSource.CreateLinkedTokenSource(stop.Token))
        {
            try
            {
                if (File.Exists(target))
                {
                    if (new FileInfo(target).Length == size && await Task.Run(() => HashFile(target)) == expected)
                    {
                        InstallUpdate(target, expected);
                        return;
                    }
                    target = Path.Combine(folder, Path.GetFileNameWithoutExtension(name) + "-" + Guid.NewGuid().ToString("N").Substring(0,8) + ".zip");
                }
                ClearButtons(); phase = T("downloadUpdatePhase");
                Update(T("downloadAsset", name), T("verifyPending"), 0);
                AddButton(T("stopDownload"), () => cancellation.Cancel(), true);
                using (var client = new WebClient())
                using (cancellation.Token.Register(client.CancelAsync))
                {
                    client.Headers[HttpRequestHeader.UserAgent] = "AstroArchive-Launcher";
                    client.DownloadProgressChanged += delegate(object sender, DownloadProgressChangedEventArgs e)
                    {
                        if (e.BytesReceived > size) { client.CancelAsync(); return; }
                        float fraction = (float)e.BytesReceived / size;
                        Update(T("downloadAsset", name), Math.Min(100, (int)(fraction * 100)) + "% • " + e.BytesReceived / 1024 + " / " + size / 1024 + " KB", fraction);
                    };
                    await client.DownloadFileTaskAsync(new Uri(Str(package, "browser_download_url")), temporary);
                }
                cancellation.Token.ThrowIfCancellationRequested();
                if (new FileInfo(temporary).Length != size || await Task.Run(() => HashFile(temporary)) != expected) throw new InvalidDataException(T("packageVerificationFailed"));
                cancellation.Token.ThrowIfCancellationRequested();
                File.Move(temporary, target);
                InstallUpdate(target, expected);
            }
            catch (Exception error)
            {
                if (stop.IsCancellationRequested) return;
                ClearButtons(); phase = cancellation.IsCancellationRequested ? T("downloadStopped") : T("updateNotStarted");
                Update(phase, cancellation.IsCancellationRequested ? T("tempRemoved") : error.Message, 0);
                AddButton(T("retry"), async () => await Guard(() => DownloadUpdate(package)));
                AddButton(T("startThisCopy"), async () => await Guard(() => Launch(T("startCurrent"))));
                AddButton(T("close"), Close);
            }
            finally
            {
                if (File.Exists(temporary)) File.Delete(temporary);
                if (Directory.Exists(folder) && !Directory.EnumerateFileSystemEntries(folder).Any()) Directory.Delete(folder);
            }
        }
    }
    bool ApplicationIsRunning()
    {
        string identity = Hash(Encoding.UTF8.GetBytes(root.ToLowerInvariant())).Substring(0, 32);
        Mutex running;
        if (!Mutex.TryOpenExisting("Local\\AstroArchive-" + identity, out running)) return false;
        running.Dispose();
        return true;
    }
    void InstallUpdate(string package, string digest)
    {
        stop.Token.ThrowIfCancellationRequested();
        if (ApplicationIsRunning()) throw new InvalidOperationException(T("closeToUpdate"));
        Directory.CreateDirectory(UpdateStage);
        if ((File.GetAttributes(UpdateStage) & FileAttributes.ReparsePoint) != 0
            || (File.GetAttributes(Path.GetDirectoryName(UpdateStage)) & FileAttributes.ReparsePoint) != 0)
            throw new InvalidDataException(T("updateLinkFolder"));
        File.Copy(Path.Combine(root, "Tools", "apply_update.py"), Path.Combine(UpdateStage, "apply_update.py"), true);
        File.WriteAllText(Path.Combine(UpdateStage, "python.txt"), selectedPython);
        BeginUpdate(selectedPython, "\"" + package + "\" " + digest);
    }
    void BeginUpdate(string python, string arguments)
    {
        ClearButtons(); phase = T("installUpdate");
        Update(T("prepareFiles"), T("autoOpen"), 1);
        var info = new ProcessStartInfo(python, "-I -B \"" + Path.Combine(UpdateStage, "apply_update.py") + "\" " + Process.GetCurrentProcess().Id + " " + arguments)
            { WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true };
        using (Process.Start(info)) { }
        Close();
    }
    static void ValidateReleaseURL(string url)
    {
        Uri uri;
        if (!Uri.TryCreate(url, UriKind.Absolute, out uri) || uri.Scheme != "https" || uri.Host != "github.com" || !(uri.AbsolutePath == "/simonimonov-spec/astro-archive/releases" || uri.AbsolutePath.StartsWith("/simonimonov-spec/astro-archive/releases/tag/", StringComparison.Ordinal))) throw new InvalidDataException(T("invalidReleasePage"));
    }
    static void OpenRelease(string url) { ValidateReleaseURL(url); Process.Start(new ProcessStartInfo(url) { UseShellExecute = true }); }
    async Task Launch(string note)
    {
        ClearButtons(); phase = T("startPhase");
        Update(T("openArchive"), note, .96f);
        string token = Guid.NewGuid().ToString("N");
        string ready = Path.Combine(root, "Backend", "Cache", "data", "launcher-ready-" + token + ".json");
        Directory.CreateDirectory(Path.GetDirectoryName(ready));
        var info = new ProcessStartInfo(selectedPythonw, "-I -B \"" + Path.Combine(root, "start.pyw") + "\"") { WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true };
        info.EnvironmentVariables.Remove("PYTHONPATH"); info.EnvironmentVariables.Remove("PYTHONHOME");
        info.EnvironmentVariables["ASTRO_ARCHIVE_READY"] = ready;
        info.EnvironmentVariables["ASTRO_ARCHIVE_RELEASE_TAG"] = Str(manifest, "release_tag");
        info.EnvironmentVariables["ASTRO_ARCHIVE_RELEASE_CUTOFF"] = Str(manifest, "release_cutoff");
        using (var process = Process.Start(info))
        {
            var deadline = Stopwatch.StartNew();
            try
            {
                while (!File.Exists(ready))
                {
                    if (process.HasExited) throw new InvalidOperationException(T("startupExit"));
                    if (deadline.Elapsed.TotalSeconds > 90) throw new TimeoutException(T("startupTimeout"));
                    stop.Token.ThrowIfCancellationRequested(); await Task.Delay(100);
                }
                Update(T("ready"), T("started"), 1); await Task.Delay(250); Close();
            }
            finally { if (File.Exists(ready)) File.Delete(ready); }
        }
    }
    static Dictionary<string, object> TestRelease(long id, string tag, string published, bool draft = false)
    {
        return new Dictionary<string, object> { { "id", id }, { "tag_name", tag }, { "published_at", published }, { "draft", draft } };
    }
    bool TestPreparationFailure()
    {
        string stage = Path.Combine(root, ".runtime", "prepare-test-" + Guid.NewGuid().ToString("N"));
        string lockedFile = Path.Combine(stage, "site-packages", "fk4_no_e_fk4.csv");
        string logPath = stage + ".log";
        var original = new InvalidOperationException("Runtime probe failed in self-test");
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(lockedFile));
            using (File.Open(lockedFile, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                try { PrepareRuntime(stage, () => { throw original; }).GetAwaiter().GetResult(); }
                catch (InvalidOperationException ex)
                {
                    if (!ReferenceEquals(ex, original) || !File.Exists(lockedFile)) return false;
                    string log = File.ReadAllText(logPath);
                    int preparation = log.IndexOf("Python runtime preparation failed", StringComparison.Ordinal);
                    int cleanup = log.IndexOf("Python runtime staging cleanup failed", StringComparison.Ordinal);
                    return preparation >= 0 && cleanup > preparation && log.Contains(original.Message);
                }
            }
            return false;
        }
        finally
        {
            if (Directory.Exists(stage)) Directory.Delete(stage, true);
            File.Delete(logPath);
        }
    }

    int SelfTest()
    {
        try
        {
            if (CheckFiles().Count != 0) return 1;
            // Changed contents are allowed; absent files must still be reported.
            object originalFiles = manifest["files"];
            string fixture = "publication-review/launcher-file-check-" + Guid.NewGuid().ToString("N") + ".txt";
            string fixturePath = Path.Combine(root, fixture);
            Directory.CreateDirectory(Path.GetDirectoryName(fixturePath));
            try
            {
                manifest["files"] = new Dictionary<string, object> { { fixture, "old-hash" } };
                File.WriteAllText(fixturePath, "edited working copy");
                if (CheckFiles().Count != 0) return 5;
                File.Delete(fixturePath);
                if (!CheckFiles().SequenceEqual(new[] { fixture })) return 6;
            }
            finally { manifest["files"] = originalFiles; if (File.Exists(fixturePath)) File.Delete(fixturePath); }
            ValidateReleaseURL(Releases);
            try { ValidateReleaseURL("https://example.com/releases"); return 2; } catch (InvalidDataException) { }
            var skipped = SkippedReleases(new Dictionary<string, object>
                { { "skipped_release", "101" }, { "skipped_releases", new[] { "202" } } });
            if (!skipped.SetEquals(new[] { "101", "202" }) || skipped.Contains("303")) return 7;
            var cutoff = DateTimeOffset.Parse("2026-11-24T11:00:00Z");
            var lower = TestRelease(1, "beta1.2.2", "2026-11-24T12:00:00Z");
            var same = TestRelease(2, "beta1.4.0", "2026-11-25T12:00:00Z");
            var earlier = TestRelease(3, "beta1.4", "2026-11-23T12:00:00Z");
            if (SelectUpdate(new[] { lower, same }, 3, "beta1.4", cutoff) != null) return 8;
            if (SelectUpdate(new[] { earlier }, 1, "beta1.2.2", cutoff) != null) return 9;
            var desired = TestRelease(4, "beta1.10", "2026-11-25T12:00:00Z");
            if (SelectUpdate(new[] { TestRelease(5, "beta1.9", "2026-11-27T12:00:00Z"),
                    TestRelease(6, "beta1.11", "2026-11-28T12:00:00Z", true),
                    TestRelease(7, "plugin-testing", "2026-11-29T12:00:00Z"), desired },
                0, "beta1-launcher", cutoff) != desired) return 10;
            string temporary = Path.Combine(root, ".runtime", "test-" + Guid.NewGuid().ToString("N"));
            try
            {
                using (var stream = new MemoryStream())
                {
                    using (var zip = new ZipArchive(stream, ZipArchiveMode.Create, true)) zip.CreateEntry("../escape.txt");
                    try { Extract(stream.ToArray(), temporary); return 3; } catch (InvalidDataException) { }
                }
            }
            finally { if (Directory.Exists(temporary)) Directory.Delete(temporary, true); }
            if (!TestPreparationFailure()) return 11;
            if (!TestStartupLanguage()) return 12;
            if (!TestProfilePath()) return 13;
            return 0;
        }
        catch { return 4; }
    }

    static bool TestStartupLanguage()
    {
        string profile = Path.Combine(Path.GetTempPath(), "astroarchive-test-" + Guid.NewGuid().ToString("N") + ".json");
        try
        {
            if (ReadLanguage(profile) != "en") return false;
            foreach (string locale in StartupMessages.Keys)
            {
                File.WriteAllText(profile, Json.Serialize(new { preferences = new { languageId = locale } }), Encoding.UTF8);
                if (ReadLanguage(profile) != locale || String.IsNullOrWhiteSpace(StartupMessage(locale, "checkFiles"))) return false;
            }
            File.WriteAllText(profile, "{ invalid");
            return ReadLanguage(profile) == "en";
        }
        finally { File.Delete(profile); }
    }

    static bool TestProfilePath()
    {
        string fake = Path.Combine(Path.GetTempPath(), "astroarchive-test-" + Guid.NewGuid().ToString("N"));
        try
        {
            string cache = Path.Combine(fake, "Backend", "Cache");
            string fallback = Path.Combine(cache, "data", "profile.json");
            Directory.CreateDirectory(cache);
            if (ProfilePath(fake) != fallback) return false;
            string moved = Path.Combine(fake, "moved");
            Directory.CreateDirectory(moved);
            string pointer = Path.Combine(cache, "data-location.json");
            File.WriteAllText(pointer, Json.Serialize(new { version = 1, folder = moved }), Encoding.UTF8);
            if (ProfilePath(fake) != Path.Combine(moved, "profile.json")) return false;
            File.WriteAllText(pointer, Json.Serialize(new { version = 1, folder = Path.Combine(fake, "missing") }), Encoding.UTF8);
            if (ProfilePath(fake) != fallback) return false;
            File.WriteAllText(pointer, "{ invalid");
            if (ProfilePath(fake) != fallback) return false;
            File.WriteAllText(pointer, "[1]");
            return ProfilePath(fake) == fallback;
        }
        finally { if (Directory.Exists(fake)) Directory.Delete(fake, true); }
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        base.OnPaint(e); var g = e.Graphics; g.SmoothingMode = SmoothingMode.AntiAlias;
        double t = clock.Elapsed.TotalSeconds;
        using (var background = new LinearGradientBrush(ClientRectangle, Color.FromArgb(9, 15, 27), Color.FromArgb(15, 29, 43), 70f)) g.FillRectangle(background, ClientRectangle);
        var random = new Random(71);
        for (int i = 0; i < 85; i++)
        {
            int x = random.Next(18, 584), y = random.Next(20, 460);
            using (var star = new SolidBrush(Color.FromArgb(random.Next(35, 110), 177, 214, 235))) g.FillEllipse(star, x, y, i % 6 == 0 ? 2 : 1, i % 6 == 0 ? 2 : 1);
        }
        if (logo != null) g.DrawIcon(logo, new Rectangle(270, 32, 60, 60));
        DrawText(g, "Astro Archive · " + DisplayVersion(Str(manifest, "release_tag")), 108, 23, Color.FromArgb(231, 243, 250), FontStyle.Bold);
        DrawText(g, T("tagline"), 146, 8, Color.FromArgb(123, 160, 183), FontStyle.Regular);
        if (updateTitle != null)
        {
            var card = new Rectangle(36, 196, 528, 158);
            using (var fill = new LinearGradientBrush(card, Color.FromArgb(24, 57, 78), Color.FromArgb(36, 31, 68), 25f))
                g.FillRectangle(fill, card);
            using (var border = new Pen(Color.FromArgb(86, 183, 201))) g.DrawRectangle(border, card);
            DrawText(g, T("releaseBadge"), 208, 10, Color.FromArgb(137, 224, 228), FontStyle.Bold);
            DrawText(g, updateTitle, 244, 17, Color.FromArgb(240, 245, 255), FontStyle.Bold);
            DrawText(g, updateVersion + (updateDate.Length > 0 ? "  •  " + updateDate : ""), 292, 10, Color.FromArgb(190, 197, 225), FontStyle.Regular);
        }
        else
        {
        float cx = 300, cy = 282, radius = 77;
        using (var pen = new Pen(Color.FromArgb(34, 89, 128, 154), 1)) g.DrawEllipse(pen, cx - radius, cy - radius * .62f, radius * 2, radius * 1.24f);
        for (int r = 33; r > 9; r -= 3) using (var glow = new SolidBrush(Color.FromArgb(5, 255, 182, 66))) g.FillEllipse(glow, cx - r, cy - r, r * 2, r * 2);
        using (var sun = new LinearGradientBrush(new RectangleF(cx-13,cy-13,26,26),Color.FromArgb(255,225,141),Color.FromArgb(244,148,49),80)) g.FillEllipse(sun,cx-13,cy-13,26,26);
        float ex = cx + radius * (float)Math.Cos(t * .7), ey = cy + radius * .62f * (float)Math.Sin(t * .7);
        using (var pen = new Pen(Color.FromArgb(45, 137, 173, 199), 1)) g.DrawEllipse(pen, ex - 22, ey - 15, 44, 30);
        using (var earth = new LinearGradientBrush(new RectangleF(ex-10,ey-10,20,20),Color.FromArgb(102,217,237),Color.FromArgb(38,91,170),55)) g.FillEllipse(earth,ex-10,ey-10,20,20);
        using (var land = new SolidBrush(Color.FromArgb(113,183,145))) { g.FillEllipse(land,ex-7,ey-4,7,5); g.FillEllipse(land,ex+1,ey+1,5,6); }
        float mx = ex + 22 * (float)Math.Cos(t * 2.6), my = ey + 15 * (float)Math.Sin(t * 2.6);
        using (var moon = new SolidBrush(Color.FromArgb(205,214,221))) g.FillEllipse(moon,mx-3,my-3,6,6);
        }
        DrawText(g, phase, 374, 8, Color.FromArgb(102, 196, 210), FontStyle.Bold);
        DrawText(g, status, 401, 14, Color.FromArgb(225, 238, 246), FontStyle.Regular);
        using (var track = new Pen(Color.FromArgb(31, 56, 75), 3)) g.DrawLine(track, 50, 457, 550, 457);
        float head = 50 + 500 * Math.Max(0, Math.Min(1, progress));
        using (var trail = new LinearGradientBrush(new PointF(50,457),new PointF(Math.Max(51,head),457),Color.FromArgb(10,55,155,180),Color.FromArgb(117,223,239)))
        using (var pen = new Pen(trail,3)) g.DrawLine(pen,50,457,head,457);
        for (int i=27;i>0;i--) using(var tail=new SolidBrush(Color.FromArgb((int)(110*(1-i/28f)),105,211,234))) g.FillEllipse(tail,head-i*2,454+i*.045f,5,5);
        using(var comet = new SolidBrush(Color.FromArgb(230,251,255))) g.FillEllipse(comet,head-4,453,8,8);
        using(var font = new Font("Segoe UI",9)) using(var brush = new SolidBrush(Color.FromArgb(141,171,191)))
        using(var format=new StringFormat { Alignment=StringAlignment.Center, Trimming=StringTrimming.EllipsisCharacter })
            g.DrawString(detail,font,brush,new RectangleF(24,480,552,45),format);
    }
    void DrawText(Graphics g, string text, float y, float size, Color color, FontStyle style)
    {
        using(var font=new Font("Segoe UI",size,style)) using(var brush=new SolidBrush(color))
        using(var format=new StringFormat { Alignment=StringAlignment.Center, Trimming=StringTrimming.EllipsisCharacter })
            g.DrawString(text,font,brush,new RectangleF(20,y,560,42),format);
    }
    protected override void Dispose(bool disposing)
    { if (disposing) { timer.Dispose(); stop.Dispose(); if (logo != null) logo.Dispose(); } base.Dispose(disposing); }
}
