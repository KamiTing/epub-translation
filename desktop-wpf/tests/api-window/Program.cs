// Exercise the published dialog in a separate process. No core host, network, real key or user library.
using System.IO;
using System.Reflection;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

internal static class Program
{
    private const BindingFlags Instance = BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Public;

    private static void Check(bool ok, string error)
    {
        if (!ok) throw new InvalidDataException(error);
    }

    [STAThread]
    private static int Main(string[] args)
    {
        try { Run(args); return 0; }
        catch (Exception ex) { Console.Error.WriteLine(ex); return 1; }
    }

    private static void Run(string[] args)
    {
        var assembly = Assembly.LoadFrom(Path.GetFullPath(Path.Combine(args[0], "譯本工房.dll")));
        string folder = Path.GetFullPath(args[1]);
        Check(!Path.Exists(folder), "Use a new folder for synthetic profiles.");
        Directory.CreateDirectory(folder);
        Console.OutputEncoding = System.Text.Encoding.UTF8;
        var app = new Application { ShutdownMode = ShutdownMode.OnExplicitShutdown };
        foreach (var file in new[] { "Theme", "Illustrations" })
            app.Resources.MergedDictionaries.Add(new ResourceDictionary {
                Source = new Uri($"pack://application:,,,/譯本工房;component/{file}.xaml") });
        var settings = assembly.GetType("Workshop.Desktop.ModelSettings",true)!;
        var dialog = assembly.GetType("Workshop.Desktop.ModelWindow",true)!;
        const string fake = "fictional-entry-test";
        for (int run=0; run<4; run++)
        {
            var owner = Activator.CreateInstance(settings,Instance,null,[null,folder],null)!;
            var roles = settings.GetField("roles",Instance)!.GetValue(owner)!;
            void Save() => settings.GetMethod("Save",Instance)!.Invoke(owner,[roles]);
            var window = (Window)Activator.CreateInstance(dialog,Instance,null,[null,roles,"",(Action)Save],null)!;
            window.WindowStartupLocation = WindowStartupLocation.Manual;
            window.ShowActivated = false;
            window.ShowInTaskbar = false;
            window.Left = window.Top = -30000;
            window.Opacity = 0;
            T Find<T>(string name) where T:FrameworkElement => (T)window.FindName(name);
            var list = Find<ListBox>("Roles");
            var service = Find<ComboBox>("Services");
            var key = Find<PasswordBox>("Secret");
            var id = Find<TextBox>("ModelId");
            var address = Find<TextBox>("Endpoint");
            var local = Find<CheckBox>("Local");
            var allowWindows = Find<CheckBox>("AllowWindowsKey");
            Exception? failure = null;
            window.Dispatcher.BeginInvoke(DispatcherPriority.ApplicationIdle,new Action(() =>
            {
                try
                {
                    if (run >= 2)
                    {
                        var effort = Find<ComboBox>("Effort");
                        var recheck = Find<ComboBox>("Recheck");
                        string[] levels = ["low", "medium", "high"];
                        for (int i=0;i<3;i++)
                        {
                            list.SelectedIndex=i;
                            if(run==2)
                            {
                                service.SelectedValue="responses";
                                var custom=Find<StackPanel>("CustomAddress");
                                LogicalTreeHelper.GetChildren(custom).OfType<Panel>()
                                    .SelectMany(p=>p.Children.OfType<Button>()).Single()
                                    .RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                                id.Text="gpt-unknown";
                                Check(effort.Items.Count==1, "unknown model guessed levels");
                                id.Text=i==1 ? "gpt-6.3-astra" : "gpt-6-luna";
                                effort.SelectedValue=levels[i];
                                if (i==1) recheck.SelectedValue="max";
                            }
                            Check(effort.Items.Count==(i==1 ? 6 : 7) && (string)effort.SelectedValue==levels[i], "stage effort");
                            if (i==1) Check((string)recheck.SelectedValue=="max", "independent recheck");
                        }
                        list.SelectedIndex=1;
                        window.UpdateLayout();
                        Find<ScrollViewer>("Pane").ScrollToVerticalOffset(350);
                        window.UpdateLayout();
                        var surface=(FrameworkElement)VisualTreeHelper.GetChild(window,0);
                        var frame = new RenderTargetBitmap((int)surface.ActualWidth,(int)surface.ActualHeight,96,96,PixelFormats.Pbgra32);
                        var canvas = new DrawingVisual();
                        using (var dc = canvas.RenderOpen())
                            dc.DrawRectangle(new VisualBrush(surface),null,new Rect(surface.RenderSize));
                        frame.Render(canvas);
                        var png = new PngBitmapEncoder();
                        png.Frames.Add(BitmapFrame.Create(frame));
                        using (var stream=File.Create(Path.Combine(folder,"efforts.png"))) png.Save(stream);
                        if (run==2) Find<Button>("Save").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                        else window.Close();
                    }
                    else if (run == 0)
                    {
                        service.SelectedValue = "responses";
                        Check(local.IsChecked == true && allowWindows.Visibility == Visibility.Collapsed, "default loopback");
                        key.Password = fake;
                        id.Text = "old-model";
                        var custom = Find<StackPanel>("CustomAddress");
                        var shortcut = LogicalTreeHelper.GetChildren(custom).OfType<Panel>()
                            .SelectMany(p => p.Children.OfType<Button>()).Single();
                        shortcut.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                        Check(address.Text == "https://api.openai.com/v1" && local.IsChecked == false &&
                              key.Password.Length == 0 && id.Text == "", "changing destination retained old data");
                        Check(Find<TextBlock>("KeyLabel").Text.Contains("Windows") && Find<Button>("Connect").IsEnabled &&
                              allowWindows.Visibility == Visibility.Visible && allowWindows.IsChecked == false,
                              "official catalog default and explicit dispatch consent");
                        allowWindows.IsChecked = true;
                        list.SelectedIndex = 2;
                        service.SelectedValue = "chat";
                        shortcut.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                        Check(allowWindows.IsChecked == false, "cross-role consent");
                        list.SelectedIndex = 0;
                        Check(allowWindows.IsChecked == true, "lost role consent");
                        key.Password = fake;
                        Check(allowWindows.Visibility == Visibility.Collapsed && allowWindows.IsChecked == false,
                              "manual key did not override consent");
                        key.Clear();
                        Check(allowWindows.Visibility == Visibility.Visible && allowWindows.IsChecked == false,
                              "clearing manual key restored consent");
                        allowWindows.IsChecked = true;
                        address.Text = "https://api.openai.com.invalid/v1";
                        Check(allowWindows.Visibility == Visibility.Collapsed && allowWindows.IsChecked == false,
                              "custom address retained consent");
                        shortcut.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                        allowWindows.IsChecked = true;
                        service.SelectedValue = "gemini";
                        Check(allowWindows.Visibility == Visibility.Collapsed && allowWindows.IsChecked == false,
                              "native service retained consent");
                        key.Password = fake;
                        id.Text = "models/gemini-text-test";
                        Check(custom.Visibility == Visibility.Collapsed, "editable native host");
                        list.SelectedIndex = 1;
                        service.SelectedValue = "anthropic";
                        Check(key.Password.Length == 0, "cross-role credential");
                        key.Password = fake + "-two";
                        id.Text = "claude-text-test";
                        list.SelectedIndex = 2;
                        service.SelectedValue = "gemini";
                        key.Password = fake + "-three";
                        service.SelectedValue = "anthropic";
                        Check(key.Password.Length == 0, "cross-provider credential");
                        service.SelectedValue = "antigravity";
                        Check(allowWindows.Visibility == Visibility.Collapsed, "subscription offered a Windows key");
                        service.SelectedValue = "chat";
                        shortcut.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                        id.Text = "official-test-model";
                        allowWindows.IsChecked = true;
                        list.SelectedIndex = 1;
                        Check(key.Password == fake + "-two" && id.Text == "claude-text-test", "changed role state");
                        list.SelectedIndex = 2;
                        Check(allowWindows.IsChecked == true, "Windows source not retained in this session");
                        window.UpdateLayout();
                        var root = (FrameworkElement)VisualTreeHelper.GetChild(window,0);
                        var frame = new RenderTargetBitmap((int)Math.Ceiling(root.ActualWidth),(int)Math.Ceiling(root.ActualHeight),96,96,PixelFormats.Pbgra32);
                        var canvas = new DrawingVisual();
                        using (var dc = canvas.RenderOpen())
                            dc.DrawRectangle(new VisualBrush(root),null,new Rect(root.RenderSize));
                        frame.Render(canvas);
                        var png = new PngBitmapEncoder();
                        png.Frames.Add(BitmapFrame.Create(frame));
                        using (var stream = File.Create(Path.Combine(folder,"models.png"))) png.Save(stream);
                        Find<Button>("Save").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                        Check(window.DialogResult == true, "settings not saved");
                    }
                    else
                    {
                        Check((string)service.SelectedValue=="gemini" && id.Text=="gemini-text-test" &&
                              key.Password.Length == 0, "reopen first role");
                        list.SelectedIndex = 1;
                        Check((string)service.SelectedValue=="anthropic" && id.Text=="claude-text-test" &&
                              key.Password.Length == 0, "reopen second role");
                        list.SelectedIndex = 2;
                        Check((string)service.SelectedValue=="chat" && id.Text=="official-test-model" &&
                              allowWindows.Visibility == Visibility.Visible && allowWindows.IsChecked == false &&
                              key.Password.Length == 0, "reopen official role without dispatch consent");
                        list.SelectedIndex = 3;
                        Check(service.Items.Count==1 && !service.IsEnabled, "reference must remain local");
                        window.Close();
                    }
                }
                catch (Exception ex) { failure=ex; if (window.IsVisible) window.Close(); }
            }));
            window.ShowDialog();
            if (failure != null) System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture(failure).Throw();
            var json = File.ReadAllText(Path.Combine(folder,"wpf-models.json"));
            Check(!json.Contains(fake) && !json.Contains("api_key"), "credential persisted");
        }
        Console.WriteLine("Published model settings: OpenAI, Gemini, Claude, role isolation, save and reopen passed.");
        app.Shutdown();
    }
}
