// Exercise the actual published WPF assembly on a private, never activated desktop.
// Only the harness uses reflection. ModelSettings.Edit creates the real dialog and save callback.
using System.ComponentModel;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;

internal static class Program
{
    private const BindingFlags Instance = BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Instance;
    private const string Fake = "fictional-session-value";
    private static Assembly desktop = null!;

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern nint CreateDesktopW(string name, nint device, nint mode, uint flags, uint access, nint security);
    [DllImport("user32.dll")]
    private static extern bool CloseDesktop(nint handle);
    [DllImport("user32.dll")]
    private static extern nint GetThreadDesktop(uint thread);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool GetUserObjectInformationW(nint handle, int kind, StringBuilder name, int size, out int required);
    [DllImport("kernel32.dll")]
    private static extern uint GetCurrentThreadId();
    [DllImport("kernel32.dll")]
    private static extern nint GetCommandLineW();
    [DllImport("kernel32.dll")]
    private static extern bool CloseHandle(nint handle);
    [DllImport("kernel32.dll")]
    private static extern uint WaitForSingleObject(nint handle, uint timeout);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetExitCodeProcess(nint handle, out int code);
    [DllImport("kernel32.dll")]
    private static extern bool TerminateProcess(nint handle, int code);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool CreateProcessW(string executable, StringBuilder command, nint processAttributes,
        nint threadAttributes, bool inherit, uint flags, nint environment, string? workingDirectory,
        ref Startup startup, out ProcessInfo info);

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct Startup
    {
        public int Size;
        public string? Reserved, Desktop, Title;
        public int X, Y, Width, Height, Columns, Rows, Fill, Flags;
        public short Show, ReservedSize;
        public nint ReservedData, Input, Output, Error;
    }
    [StructLayout(LayoutKind.Sequential)]
    private struct ProcessInfo
    {
        public nint Process, Thread;
        public int Id, ThreadId;
    }

    private static int PrivateDesktop()
    {
        // SetThreadDesktop is too late once the STA has created its COM window.
        var name = "WorkshopTest" + Guid.NewGuid().ToString("N");
        var handle = CreateDesktopW(name, 0, 0, 0, 0x1ff, 0);
        if (handle == 0) throw new Win32Exception();
        try
        {
            var startup = new Startup { Size = Marshal.SizeOf<Startup>(), Desktop = name };
            var command = new StringBuilder(Marshal.PtrToStringUni(GetCommandLineW()) + " " + name);
            if (!CreateProcessW(Environment.ProcessPath!, command, 0, 0, false, 0x08000000, 0, null,
                ref startup, out var info)) throw new Win32Exception();
            try
            {
                if (WaitForSingleObject(info.Process, 90000) != 0)
                {
                    TerminateProcess(info.Process, 1);
                    throw new TimeoutException("WPF did not close");
                }
                if (!GetExitCodeProcess(info.Process, out int code)) throw new Win32Exception();
                return code;
            }
            finally { CloseHandle(info.Thread); CloseHandle(info.Process); }
        }
        finally { CloseDesktop(handle); }
    }

    private static object New(string name, params object?[] args) =>
        Activator.CreateInstance(desktop.GetType($"Workshop.Desktop.{name}", true)!, Instance, null, args, null)!;

    private static object Invoke(object target, string name, params object?[] args) =>
        target.GetType().GetMethod(name, Instance)!.Invoke(target, args)!;

    private static object Property(object target, string name) =>
        target.GetType().GetProperty(name, Instance)!.GetValue(target)!;

    private static void Check(bool condition, string error)
    {
        if (!condition) throw new InvalidDataException(error);
    }

    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            desktop = Assembly.LoadFrom(Path.GetFullPath(args[0]));
            if (args[1] is "crash" or "resume") return Host(args).GetAwaiter().GetResult();
            Check(args[1] is "save" or "reopen", "Unknown operation");
            if (args.Length == 3) return PrivateDesktop();
            var current = new StringBuilder(128);
            if (!GetUserObjectInformationW(GetThreadDesktop(GetCurrentThreadId()), 2, current, 256, out _))
                throw new Win32Exception();
            Check(current.ToString() == args[3] && args[3].StartsWith("WorkshopTest"), "Wrong desktop");
            Profiles(args[2], args[1] == "save");
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex);
            if (args.Length == 4) File.WriteAllText(Path.Combine(args[2], "dialog-error.txt"), ex.ToString());
            return 1;
        }
    }

    private static async Task<int> Host(string[] args)
    {
        var version = desktop.GetCustomAttribute<AssemblyInformationalVersionAttribute>()!.InformationalVersion;
        object Create() => New("CoreHost", args[2], args[3], args[4], version);
        var active = Create();
        await using ((IAsyncDisposable)active)
        {
            await (Task)Invoke(active, "StartAsync", CancellationToken.None);
            Check((string)Property(active, "CoreBuildId") == args[5], "Wrong core build");
            if (args[1] == "crash")
            {
                var other = Create();
                await using ((IAsyncDisposable)other)
                {
                    try
                    {
                        await (Task)Invoke(other, "StartAsync", CancellationToken.None);
                        throw new InvalidOperationException("Second host unexpectedly started");
                    }
                    catch (Exception ex) when (ex.GetType().Name == "CoreHostException" &&
                        (string)Property(ex, "Code") == "library_busy") { }
                }
                Console.WriteLine(JsonSerializer.Serialize(new { version, second = "library_busy" }));
                Console.Out.Flush();
                // Simulate desktop process loss before DisposeAsync. Only this host owns its child.
                Environment.Exit(75);
            }
        }
        Check((bool)Property(active, "GracefulShutdown"), "Core did not exit cleanly");
        Console.WriteLine(JsonSerializer.Serialize(new { version, reopened = true, graceful = true }));
        return 0;
    }

    private static void Profiles(string root, bool save)
    {
        var app = new Application { ShutdownMode = ShutdownMode.OnExplicitShutdown };
        foreach (var file in new[] { "Theme", "Illustrations" })
            app.Resources.MergedDictionaries.Add(new ResourceDictionary {
                Source = new Uri($"pack://application:,,,/譯本工房;component/{file}.xaml") });
        var owner = new Window { ShowInTaskbar = false, ShowActivated = false };
        owner.Show();
        var cases = JsonNode.Parse(File.ReadAllBytes(Path.Combine(root, "cases.json")))!.AsArray();
        Check(cases.Count == 7, "Incomplete historical cases");
        for (var number = 1; number <= cases.Count; number++)
        {
            var expected = cases[number - 1]!;
            string[] branches = number == 1 ? ["rejected", "allowed", "restore", "corrected"] : ["rejected", "allowed"];
            foreach (var branch in branches)
            {
                bool denied = branch == "rejected";
                var path = Path.Combine(root, branch, number.ToString());
                var file = Path.Combine(path, "wpf-models.json");
                var before = File.Exists(file) ? File.ReadAllBytes(file) : null;
                var settings = New("ModelSettings", null, path);
                Exception? failure = null;
                string? reason = null;
                owner.Dispatcher.BeginInvoke(DispatcherPriority.ApplicationIdle, new Action(() =>
                {
                    var window = app.Windows.Cast<Window>().Single(w => w.GetType().Name == "ModelWindow");
                    try
                    {
                        reason = Exercise(window, expected, branch, save, number);
                        if (!denied && save) Check(!window.IsVisible, "Save did not close the dialog");
                    }
                    catch (Exception ex) { failure = ex; }
                    finally { if (window.IsVisible) window.Close(); }
                }));
                bool saved = (bool)Invoke(settings, "Edit", owner);
                if (failure != null) throw new InvalidOperationException($"Case {number}, branch={branch}", failure);
                Check(saved == (save && !denied), "Unexpected settings commit");
                var result = (JsonObject)Invoke(settings, "Profiles");
                var panel = desktop.GetType("Workshop.Desktop.WorkflowPanel", true)!;
                var preview = (string)panel.GetMethod("Describe", BindingFlags.NonPublic | BindingFlags.Static)!
                    .Invoke(null, [result, null, new JsonObject { ["0"] = "ja" }, true])!;
                if (denied)
                {
                    Check(result["translation"]!.AsObject().Count == 0 && preview.Contains("尚未選擇模型") &&
                          (string)Property(settings, "Summary") == reason, "Unrequested fallback");
                    File.WriteAllText(Path.Combine(path, "blocked.json"), result.ToJsonString());
                    Check(reason != null && before != null && before.SequenceEqual(File.ReadAllBytes(file)),
                        "An unsupported selection replaced the old settings");
                    File.WriteAllText(Path.Combine(path, save ? "rejection.txt" : "again.txt"), reason);
                }
                else
                {
                    var persisted = File.ReadAllBytes(file);
                    Check(JsonNode.DeepEquals(result, JsonNode.Parse(persisted)), "Settings did not round-trip");
                    var active = result["translation"]!;
                    Check(preview.Contains(active["model"]!.ToString()) && preview.Contains(active["base_url"]!.ToString()),
                        "Preview did not identify the selected model and destination");
                    Check(!result.ToJsonString().Contains(Fake) && !result.ToJsonString().Contains("api_key"),
                        "Session input leaked");
                    if (!save)
                    {
                        Check(before != null && persisted.SequenceEqual(before), "Reopen modified the settings");
                        File.WriteAllText(Path.Combine(path, "reopened.json"), result.ToJsonString());
                    }
                }
            }
        }
        owner.Close();
        app.Shutdown();
    }

    private static string? Exercise(Window window, JsonNode config, string branch, bool save, int number)
    {
        T Control<T>(string id) where T : FrameworkElement
        {
            var item = (T)window.FindName(id);
            item.BringIntoView();
            window.UpdateLayout();
            Check(item.IsEnabled && item.IsVisible && item.ActualWidth > 0, $"Unavailable control {id}");
            return item;
        }
        void Commit() => Control<Button>("Save").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        var roles = Control<ListBox>("Roles");
        var draft = config["translation"]!;
        if (branch == "rejected" || save && branch is "restore" or "corrected")
        {
            var warning = Control<TextBlock>("Notice").Text;
            Check(warning.Contains("Qwen4 僅供參考譯本提取") && warning.Contains("儲存前保留原檔") &&
                  Control<ComboBox>("Services").SelectedIndex == -1, "Missing initial incompatible-profile warning");
            Commit();
            Check(window.IsVisible && Control<TextBlock>("Notice").Text == warning, "Blind save replaced an old profile");
        }
        if (branch == "restore")
        {
            if (save)
            {
                var panel = (StackPanel)((TextBlock)window.FindName("Details")).Parent;
                ((Expander)panel.Parent).IsExpanded = true;
                var restore = panel.Children.OfType<Button>().Single();
                restore.BringIntoView();
                window.UpdateLayout();
                Check(restore.IsVisible && restore.IsEnabled, "No explicit reset action");
                restore.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            }
            Check((string)Control<ComboBox>("Services").SelectedValue == "sakura" &&
                  Control<TextBlock>("Selection").Text.Contains("sakura-14b"), "Wrong restored model");
            if (save) Commit();
            return null;
        }
        if (branch == "rejected")
        {
            Control<ComboBox>("Services").SelectedValue = "chat";
            Commit();
            Check(window.IsVisible, "Choosing an empty API profile bypassed rejection");
            Control<TextBox>("Endpoint").Text = draft["base_url"]!.ToString();
            Control<ComboBox>("OutputMode").SelectedValue = draft["output_mode"]!.ToString();
            Control<ComboBox>("Conversion").SelectedValue = draft["conversion_policy"]!.ToString();
            var field = Control<TextBox>("ModelId");
            foreach (char ch in draft["model"]!.ToString()) field.AppendText(ch.ToString());
            Check(field.Text == draft["model"]!.ToString(), "Cannot edit a partial model ID");
            Check(Control<TextBlock>("Result").Text.Contains("Qwen4"), "Missing role-specific warning");
            roles.SelectedIndex = 1;
            Commit();
            var reason = Control<TextBlock>("Notice").Text;
            Check(window.IsVisible && roles.SelectedIndex == 0 && reason.Contains("Qwen4 僅供參考譯本提取"),
                "Save failed to reject the wrong role");
            return reason;
        }
        foreach (var role in new[] { "translation", "understanding", "audit" })
        {
            roles.SelectedIndex = Array.IndexOf(new[] { "translation", "understanding", "audit" }, role);
            var service = Control<ComboBox>("Services");
            var data = config[role]!;
            var endpoint = data["base_url"]!.ToString();
            var model = role == "translation" ? $"fixture-chat-{number}" : data["model"]!.ToString();
            var mode = data["output_mode"]!.ToString();
            if (save)
            {
                service.SelectedValue = "chat";
                Control<TextBox>("Endpoint").Text = endpoint;
                var id = Control<TextBox>("ModelId");
                if (role == "translation")
                {
                    id.Text = "sk-fictional-invalid";
                    Check(id.Text.Length == 0, "Suspected credential retained in model field");
                    id.Text = draft["model"]!.ToString();
                    Commit();
                    Check(window.IsVisible && Control<TextBlock>("Notice").Text.Contains("Qwen4"), "No rejection");
                    Control<ComboBox>("Conversion").SelectedValue = data["conversion_policy"]!.ToString();
                }
                id.Text = model;
                Control<PasswordBox>("Secret").Password = Fake;
                var output = Control<ComboBox>("OutputMode");
                output.SelectedValue = mode == "structured" ? "legacy" : "structured";
                output.SelectedValue = mode;
            }
            Check((string)service.SelectedValue == "chat" && Control<TextBox>("Endpoint").Text == endpoint &&
                  Control<CheckBox>("Local").IsChecked == true && Control<TextBox>("ModelId").Text == model &&
                  Control<TextBlock>("Selection").Text.Contains(model) &&
                  (string)Control<ComboBox>("OutputMode").SelectedValue == mode, "Selection changed");
            Check(Control<PasswordBox>("Secret").Password == (save ? Fake : ""), "Wrong credential lifetime");
            if (role == "translation")
                Check((string)Control<ComboBox>("Conversion").SelectedValue == data["conversion_policy"]!.ToString(),
                    "Conversion policy changed");
        }
        roles.SelectedIndex = 3;
        var reference = (ComboBox)window.FindName("Services");
        Check(reference.IsVisible && (string)reference.SelectedValue == "basalt" && reference.Items.Count == 1,
            "Reference service changed");
        if (save) Commit();
        return null;
    }
}
