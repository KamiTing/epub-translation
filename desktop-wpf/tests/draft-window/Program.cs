// Drive the compiled editor and review controls through the actual CoreHost.
// The test never activates a window, supplies model settings or reads credentials.
using System.Diagnostics;
using System.IO;
using System.Net.Http;
using System.Reflection;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;

internal static class Program
{
    private const BindingFlags Instance = BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Instance;
    private static Assembly app = null!;
    private static string python = "", engine = "", version = "", identity = "";
    private sealed record Trial(string Name, string Folder, string Book, string Unit, string Original,
        string Expected, int Items, int Remaining, bool BeforeEditable, bool AfterEditable);
    private static void Check(bool passed, string name)
    {
        if (!passed) throw new InvalidDataException(name);
    }

    [STAThread]
    private static int Main(string[] args)
    {
        Console.OutputEncoding = System.Text.Encoding.UTF8;
        app = Assembly.LoadFrom(Path.Combine(args[0], "譯本工房.dll"));
        engine = Path.Combine(args[0],"engine");
        python = args[1];
        identity = args[2];
        version = app.GetCustomAttribute<AssemblyInformationalVersionAttribute>()!.InformationalVersion;
        var cases = JsonSerializer.Deserialize<Trial[]>(File.ReadAllText(args[3]))!;
        var application = new Application { ShutdownMode = ShutdownMode.OnExplicitShutdown };
        foreach (var file in new[] { "Theme", "Illustrations" })
            application.Resources.MergedDictionaries.Add(new ResourceDictionary {
                Source = new Uri($"pack://application:,,,/譯本工房;component/{file}.xaml") });
        application.Startup += async (_, _) =>
        {
            try
            {
                foreach (var test in cases)
                {
                    Console.WriteLine($"START {test.Name}");
                    await Run(test,false);
                    await Run(test,true);
                    Console.WriteLine($"PASS {test.Name}");
                }
                application.Shutdown(0);
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine(ex);
                application.Shutdown(1);
            }
        };
        return application.Run();
    }

    // Delegate the unmodified HTTP request to the original loopback transport.
    // For lost replies, drop only a successful *real* response, after commit.
    private sealed class Observe(HttpMessageHandler inner, bool lose) : DelegatingHandler(inner)
    {
        internal int Confirms, Receipts;
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
        {
            string path = request.RequestUri!.AbsolutePath;
            bool drop = path.EndsWith("/confirm") ? ++Confirms == 1 : path.EndsWith("/receipt") && ++Receipts == 1;
            var response = await base.SendAsync(request, token);
            if (lose && drop && response.IsSuccessStatusCode)
            {
                response.Dispose();
                throw new HttpRequestException("Dropped reply after successful response");
            }
            return response;
        }
    }

    private static object New(string name, params object[] args) => Activator.CreateInstance(
        app.GetType("Workshop.Desktop." + name,true)!,Instance,null,args,null)!;
    private static object? Prop(object owner, string name) => owner.GetType().GetProperty(name,Instance)!.GetValue(owner);
    private static Task Call(object o, string name, params object[] args) =>
        (Task)o.GetType().GetMethod(name,Instance)!.Invoke(o,args)!;
    private static T Field<T>(FrameworkElement e, string id) where T: FrameworkElement =>
        (T)(e.FindName(id) ?? throw new InvalidDataException(id));
    private static void Click(Button button)
    {
        Check(button.IsVisible && button.IsEnabled, $"Button unavailable: {button.Name}");
        button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
    }
    private static void Click(FrameworkElement e,string name) => Click(Field<Button>(e,name));
    private static async Task Wait(Func<bool> test, string label)
    {
        var timer = Stopwatch.StartNew();
        while (!test())
        {
            if (timer.Elapsed.TotalSeconds > 15) throw new TimeoutException(label);
            await Task.Delay(25);
        }
    }
    private static Window Hidden(Window w)
    {
        w.WindowStartupLocation = WindowStartupLocation.Manual;
        w.Left = w.Top = -30000;
        w.ShowActivated = w.ShowInTaskbar = false;
        w.Opacity = 0;
        w.Show();
        return w;
    }
    private static void Capture(FrameworkElement e, Trial test, string label)
    {
        e.UpdateLayout();
        var image = new RenderTargetBitmap((int)e.ActualWidth,(int)e.ActualHeight,96,96,PixelFormats.Pbgra32);
        var canvas = new DrawingVisual();
        using (var dc = canvas.RenderOpen()) dc.DrawRectangle(new VisualBrush(e),null,new Rect(e.RenderSize));
        image.Render(canvas);
        var encoder = new PngBitmapEncoder();
        encoder.Frames.Add(BitmapFrame.Create(image));
        using var file = File.Create(Path.Combine(test.Folder,label+".png"));
        encoder.Save(file);
    }

    private static async Task<bool> Review(object host, Trial test, bool changeDecision)
    {
        var w = Hidden((Window)New("ReviewWindow",host,test.Book,0,test.Unit));
        try
        {
            await Wait(() => Field<ListBox>(w,"Queue").SelectedIndex >= 0,"review chapter");
            var buttons = Field<WrapPanel>(w,"Commands").Children.OfType<Button>();
            var finalize = buttons.Single(b => (string)b.Tag=="finalize");
            if (finalize.IsVisible)
            {
                foreach (var box in Field<StackPanel>(w,"ContentStack").Children.OfType<CheckBox>())
                    box.IsChecked = true;
                Check(finalize.IsEnabled,"review did not enable after checking all paragraphs");
            }
            if (changeDecision)
            {
                var action = test.Name=="release" ? "release" : "reopen";
                var change = buttons.Single(b => (string)b.Tag==action);
                if (action=="reopen")
                {
                    Click(change);
                    Check(!Field<Grid>(w,"Confirmation").IsVisible &&
                        Field<TextBlock>(w,"Status").Text.Contains("原因"),"missing reason must fail");
                    Field<TextBox>(w,"Note").Text = "重新核對整個區塊";
                }
                Click(change);
                Click(w,"ConfirmButton");
                await Wait(() => Field<TextBlock>(w,"Status").Text.Contains("已儲存"),"review decision");
                Check(!change.IsVisible,"decision was not applied");
                Check(!finalize.IsVisible,"draft must still block finalization");
            }
            return finalize.IsVisible;
        }
        finally { w.Close(); }
    }

    private static async Task<Window> Editor(object host,Trial test)
    {
        var editor = (UserControl)New("EditorPanel");
        var window = Hidden(new Window { Width=810,Height=620,Content=editor,FontFamily=new FontFamily("Microsoft JhengHei UI") });
        await Call(editor,"BindAsync",host,test.Book,null);
        window.UpdateLayout();
        return window;
    }
    private static void Close(Window window)
    {
        ((IDisposable)window.Content).Dispose();
        window.Close();
    }

    private static async Task Open(UserControl e, Trial test, bool late, int count, bool capture)
    {
        Click(e,"CompareDrafts");
        var items = Field<ListBox>(e,"DraftItems");
        var message = Field<TextBlock>(e,"DraftNotice");
        await Wait(() => items.IsEnabled,"draft preview");
        Check(items.Items.Count == count && items.IsVisible,"draft count");
        if (late && items.Items.Count > 1)
        {
            items.SelectedIndex=1;
            await Wait(() => items.IsEnabled,"copy preview");
        }
        var present = Field<TextBox>(e,"DraftCurrent");
        var proposed = Field<TextBox>(e,"DraftProposed");
        Check(present.IsVisible && proposed.IsVisible && present.IsReadOnly && proposed.IsReadOnly,"read-only comparison");
        Check(Field<TextBlock>(e,"DraftHeading").Text.Contains(late ? "晚到副本" : "暫存草稿"),message.Text);
        if (test.Name != "partial") Check(present.Text == test.Original, "wrong current selection");
        Check(proposed.Text == (late ? "另一視窗的版本" : "未存的人工修改"),"wrong stored text");
        if (capture) Capture(e,test,late ? "copy" : "active");
    }

    private static async Task Resolve(UserControl e, bool adopt, bool doubleClick=false, bool lost=false, bool stale=false)
    {
        Click(e,adopt ? "DraftAdopt" : "DraftDiscard");
        var yes = Field<Button>(e,"DraftConfirm");
        Check(yes.Content.ToString()==(adopt ? "確認採用" : "確認捨棄"),"wrong confirmation");
        Click(yes);
        if (doubleClick)
        {
            Check(!yes.IsEnabled,"second click was enabled");
            yes.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        }
        if (lost)
        {
            await Wait(() => yes.IsEnabled && yes.Content.ToString()=="查詢結果","receipt-only recovery");
            Click(yes);
        }
        if (stale)
        {
            await Wait(() => Field<TextBlock>(e,"DraftNotice").Text.Contains("重新核對"),"stale refusal");
            Check(!Field<Button>(e,"DraftAdopt").IsVisible && !yes.IsVisible,"stale action remained available");
            Click(e,"DraftLater");
        }
        await Wait(() => Field<TextBox>(e,"TargetText").IsVisible,"return to editor");
    }

    private static async Task Operate(Trial test,object host,UserControl e)
    {
        Capture(e,test,"initial");
        if (test.Items == 0) return;
        var copy = test.Name is "copy" or "discard-copy" or "adopt-copy" or "race";
        await Open(e,test,copy,test.Items,true);
        switch(test.Name)
        {
            case "final": case "reopen": case "partial": case "release":
                var warning = Field<TextBlock>(e,"DraftNotice").Text;
                Check(warning.Contains(test.Name switch { "partial"=>"局部", "release"=>"解除保留", _=>"定案" }),warning);
                Check(!Field<Button>(e,"DraftAdopt").IsVisible && !Field<Button>(e,"DraftDiscard").IsVisible,
                    "protected actions available");
                goto case "later";
            case "later":
                if (test.Items > 1)
                {
                    var items = Field<ListBox>(e,"DraftItems");
                    items.SelectedIndex=1;
                    await Wait(() => items.IsEnabled,"switch to late copy");
                    Check(Field<TextBox>(e,"DraftProposed").Text=="另一視窗的版本","late copy not displayed");
                    Capture(e,test,"copy");
                }
                Click(e,"DraftLater");
                await Wait(() => Field<TextBox>(e,"TargetText").IsVisible,"defer");
                if (test.Name is "reopen" or "release")
                {
                    await Review(host,test,true);
                    await Call(e,"RefreshAsync");
                    await Open(e,test,false,2,false);
                    Check(Field<Button>(e,"DraftAdopt").IsVisible,"manual protection not released");
                    Click(e,"DraftLater");
                    await Wait(() => Field<TextBox>(e,"TargetText").IsVisible,"reopened editor");
                }
                break;
            case "race":
                var other = await Editor(host,test);
                try
                {
                    var second = (UserControl)other.Content;
                    await Open(second,test,false,2,false);
                    await Resolve(second,true);
                    await Resolve(e,false,stale:true);
                }
                finally { Close(other); }
                break;
            default:
                var discard = test.Name.StartsWith("discard-");
                if (discard)
                {
                    Click(e,"DraftDiscard");
                    Click(e,"DraftCancel");
                }
                await Resolve(e,!discard,doubleClick:test.Name=="adopt",lost:test.Name=="lost");
                break;
        }
    }

    private static async Task Run(Trial test,bool reopened)
    {
        var host = New("CoreHost",python,engine,Path.Combine(test.Folder,"library"),version);
        try
        {
            await Call(host,"StartAsync",CancellationToken.None);
            Check((string?)Prop(host,"CoreBuildId")==identity,"core identity");
            var client = host.GetType().GetField("client",Instance)!.GetValue(host);
            var handler = typeof(HttpMessageInvoker).GetField("_handler",Instance)!;
            var calls = new Observe((HttpMessageHandler)handler.GetValue(client)!,!reopened && test.Name=="lost");
            handler.SetValue(client,calls);
            var window = await Editor(host,test);
            var e = (UserControl)window.Content;
            try
            {
                var input = Field<TextBox>(e,"TargetText");
                var open = Field<Button>(e,"CompareDrafts");
                if (!reopened)
                {
                    Check(input.Text==test.Original && input.IsReadOnly!=test.BeforeEditable,"initial editor state");
                    Check(open.IsVisible==(test.Items>0),"initial entry");
                    if(test.Name=="copy") Check(open.Content.ToString()!.Contains("晚到副本"),"copy-only label");
                    await Operate(test,host,e);
                }
                Check(input.Text==test.Expected && input.IsReadOnly!=test.AfterEditable,"edited text or protection");
                Check(open.IsVisible==(test.Remaining>0),"remaining entry");
                if (test.Name=="adopt")
                    Check(Field<TextBlock>(e,"TargetHeading").Text.Contains("不自動覆寫") && !input.IsReadOnly,
                          "An adopted human draft stays editable while protected from automatic replacement");
                var finalize = await Review(host,test,false);
                Check(finalize==test.AfterEditable,"wrong finalization rights");
                var confirms = reopened || test.Name is "clean" or "later" or "final" or "partial" or "reopen" or "release"
                    ? 0 : test.Name=="race" ? 2 : 1;
                Check(calls.Confirms==confirms && calls.Receipts==(!reopened && test.Name=="lost" ? 2 : 0),
                    $"unexpected request counts {calls.Confirms}/{calls.Receipts}");
                var label = reopened ? "reopened" : "after";
                Capture(e,test,label);
                File.WriteAllText(Path.Combine(test.Folder,label+".json"),JsonSerializer.Serialize(new {
                    version,identity,coreVersion=Prop(host,"CoreVersion"),reopened,editable=!input.IsReadOnly,finalize,
                    target=input.Text,entry=open.IsVisible,confirms=calls.Confirms,lookups=calls.Receipts
                }));
            }
            finally { Close(window); }
        }
        finally { await ((IAsyncDisposable)host).DisposeAsync(); }
        Check((bool)Prop(host,"GracefulShutdown")!,"host shutdown");
    }
}
