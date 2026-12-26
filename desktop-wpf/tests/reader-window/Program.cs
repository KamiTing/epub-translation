// Load the actual WPF application in an isolated test folder and exercise the
// same selection, input and button handlers. No clipboard or desktop input.
using System.Collections;
using System.Diagnostics;
using System.IO;
using System.Net.Http;
using System.Reflection;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;

internal static class Program
{
    const BindingFlags Flags = BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Instance;
    static string dir = "", book = "", library = "";
    static Assembly app = null!;
    static Application current = null!;

    [STAThread]
    static int Main(string[] args)
    {
        Console.OutputEncoding = System.Text.Encoding.UTF8;
        if (args is not ["--library", var path] || !Path.IsPathFullyQualified(path) ||
            File.ReadAllText(Path.Combine(path,".wpf-preview")) != "wpf-preview-v1") return 2;
        library = path;
        dir = Directory.GetParent(path)!.FullName;
        using var fixture = JsonDocument.Parse(File.ReadAllText(Path.Combine(dir, "reader-fixture.json")));
        book = fixture.RootElement.GetProperty("books")[0].GetString()!;
        app = Assembly.LoadFrom(Path.Combine(AppContext.BaseDirectory, "譯本工房.dll"));
        current = new Application { ShutdownMode = ShutdownMode.OnExplicitShutdown };
        foreach (var file in new[] { "Theme", "Illustrations" })
            current.Resources.MergedDictionaries.Add(new ResourceDictionary {
                Source = new Uri($"pack://application:,,,/譯本工房;component/{file}.xaml") });
        current.Startup += async (_, _) =>
        {
            int code = 1;
            try
            {
                var w = (Window)Activator.CreateInstance(app.GetType("Workshop.Desktop.MainWindow",true)!)!;
                w.ShowActivated = w.ShowInTaskbar = false;
                w.Show();
                if (File.Exists(Path.Combine(dir,"bookmarks.test"))) await Bookmarks(w);
                else await CheckWindow(w);
                w.Close();
                await Wait(() => !w.IsVisible, "close");
                code = 0;
            }
            catch (Exception e)
            {
                foreach (Window w in current.Windows)
                    foreach (string key in new[]{"ReaderSaveStatus","ReaderNotice","Feedback","Headline","StudioHint"})
                        if (w.FindName(key) is TextBlock b && b.Text.Length>0) Console.Error.WriteLine(key+" "+b.Text);
                Console.Error.WriteLine(e);
            }
            current.Shutdown(code);
        };
        return current.Run();
    }

    static object Get(object obj, string key) => obj.GetType().GetProperty(key,Flags)?.GetValue(obj)
        ?? obj.GetType().GetField(key,Flags)?.GetValue(obj) ?? throw new InvalidOperationException(key);
    static object? Call(object obj, string name, params object[] args) => obj.GetType().GetMethods(Flags)
        .Single(m => m.Name == name && m.GetParameters().Length == args.Length).Invoke(obj,args);
    static T Control<T>(FrameworkElement w,string id) where T:FrameworkElement =>
        w.FindName(id) as T ?? throw new InvalidDataException(id);
    static bool Available(FrameworkElement w,string id) => w.FindName(id) is Button { IsEnabled:true, IsVisible:true };
    static void Click(FrameworkElement w, string id)
    {
        if (!Available(w,id)) throw new InvalidOperationException($"Unavailable button {id}");
        Control<Button>(w,id).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
    }
    static async Task Wait(Func<bool> ok, string step, int timeout=20)
    {
        var watch=Stopwatch.StartNew();
        while (!ok())
        {
            if (watch.Elapsed.TotalSeconds>timeout) throw new TimeoutException(step);
            await Task.Delay(40);
        }
    }
    static async Task<Window> Modal(Window parent, string id, string target)
    {
        await Wait(()=>Available(parent,id) &&
            (parent.GetType().Name != "MainWindow" || !(bool)Get(parent,"navigating")),id);
        _ = parent.Dispatcher.InvokeAsync(()=>Click(parent,id));
        Window? child=null;
        await Wait(()=> (child=current.Windows.OfType<Window>().FirstOrDefault(w=>w.IsVisible &&
             w.GetType().Name==target)) != null,target);
        return child!;
    }
    static void Capture(Window w,string name)
    {
        w.UpdateLayout();
        var image = new RenderTargetBitmap((int)w.ActualWidth,(int)w.ActualHeight,96,96,PixelFormats.Pbgra32);
        image.Render(w);
        var encoder = new PngBitmapEncoder();
        encoder.Frames.Add(BitmapFrame.Create(image));
        using var file = File.Create(Path.Combine(dir,name + ".png"));
        encoder.Save(file);
    }

    static string Text(Window w) => (string)Get(Control<FrameworkElement>(w,"Surface"),"EditorText");
    static void Select(Window w, string old)
    {
        var surface=Control<FrameworkElement>(w,"Surface");
        int start=Text(w).IndexOf(old,StringComparison.Ordinal);
        if(start<0) throw new InvalidDataException(old);
        Call(surface,"SelectOffsets",start,start+old.Length);
        if((string)Get(surface,"SelectedText")!=old) throw new InvalidDataException("Selection");
    }
    static async Task Saved(Window w,string contains)
    {
        await Wait(()=>Text(w).Contains(contains) && !(bool)Get(w,"Unsaved") &&
            !(bool)Get(w,"Paused") && !File.Exists(Path.Combine(library,"desktop-reading","work-"+book+".reader-pending")),
            "save "+contains);
    }
    static string RecoveryFile => Path.Combine(library,"desktop-reading","work-"+book+".reader-pending");

    // Drop the first real commit response after persistence. Preserve its
    // pending record to also simulate an abrupt shutdown before local cleanup.
    sealed class LoseOne(HttpMessageHandler handler) : DelegatingHandler(handler)
    {
        public int Writes, Queries;
        public byte[]? First;
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
        {
            bool drop=false;
            if (request.RequestUri!.AbsolutePath.EndsWith("/native-reader") && request.Content != null)
            {
                var obj=JsonNode.Parse(await request.Content.ReadAsByteArrayAsync(token));
                var op=obj?["op"]?.ToString();
                if (op=="commit") drop=++Writes==1;
                if (op=="receipt") ++Queries;
            }
            var response=await base.SendAsync(request,token);
            if (drop && response.IsSuccessStatusCode)
            {
                response.Dispose();
                First=File.ReadAllBytes(RecoveryFile);
                throw new HttpRequestException("Dropped after commit");
            }
            return response;
        }
    }

    static async Task Bookmarks(Window w)
    {
        object? row=null;
        await Wait(()=>(row=Call(w.DataContext,"FindBook",false,book))!=null,"library");
        Call(w.DataContext,"Open",row!);
        var r=await Modal(w,"ReadWork","ReaderWindow");
        await Saved(r,"風停了。\n霧散了。");
        Select(r,"送一封信");
        Click(r,"BookmarkButton");
        await Wait(()=>((IList)Get(Get(r,"state"),"Marks")).Count==1,"saved bookmark");
        var surface=Control<FrameworkElement>(r,"Surface");
        int seam=Text(r).IndexOf("霧散了。",StringComparison.Ordinal);
        Call(surface,"SelectOffsets",seam,seam);
        Call(surface,"EditKey",Key.Back,ModifierKeys.None,null!);
        await Saved(r,"風停了。霧散了。");
        Click(r,"Return");
        await Wait(()=>!r.IsVisible,"saved merge");
        r=await Modal(w,"ReadWork","ReaderWindow");
        await Saved(r,"風停了。霧散了。");
        Click(r,"ReaderContents");
        Click(r,"BookmarkTab");
        var dock=(DockPanel)Control<Panel>(r,"Marks").Children[0];
        ((Button)dock.Children[1]).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        surface=Control<FrameworkElement>(r,"Surface");
        await Wait(()=>(string)Get(surface,"SelectedText")=="送一封信" && !(bool)Get(r,"loading"),"bookmark after merge");
        Console.WriteLine("PASS Backspace merge, reopen from shelf, bookmark still selects intended text");
        Call(surface,"SelectOffsets",seam-1,seam-1);
        Call(surface,"EditKey",Key.Enter,ModifierKeys.None,null!);
        await Saved(r,"風停了。\n霧散了。");
        Click(r,"Return");
        await Wait(()=>!r.IsVisible,"saved split");
        Console.WriteLine("PASS Enter restores source paragraph break");
    }

    static async Task CheckWindow(Window w)
    {
        var model=w.DataContext;
        object? item=null;
        await Wait(()=> (item=Call(model,"FindBook",false,book))!=null,"library");
        var client=Get(Get(w,"host"),"client");
        var field=typeof(HttpMessageInvoker).GetField("_handler",Flags)!;
        var probe=new LoseOne((HttpMessageHandler)field.GetValue(client)!);
        field.SetValue(client,probe);
        Call(model,"Open",item!);
        await Wait(()=>Available(w,"OpenStudio"),"book details");
        Click(w,"OpenStudio");
        await Wait(()=>Available(w,"ReadStudio") && w.GetType().GetField("editor",Flags)?.GetValue(w)!=null,
            "translation studio");
        var editor=(FrameworkElement)Get(w,"editor");
        await Wait(()=>Control<TextBox>(editor,"TargetText").Text.Contains("岬角"),"first translation");
        var r=await Modal(w,"ReadStudio","ReaderWindow");
        await Wait(()=>Text(r).Contains("風停了。"),"reader text");
        var surface=Control<FrameworkElement>(r,"Surface");
        Capture(r,"start");
        Select(r,"藍燈");
        Call(surface,"InsertText","青燈");
        await Saved(r,"一盞青燈");
        if (probe.Writes!=1 || probe.Queries!=1 || probe.First==null) throw new InvalidDataException("Lost reply");
        Console.WriteLine("PASS one write, lost reply, one receipt check");
        Select(r,"風停了。\n霧散了。");
        Call(surface,"InsertText","風止了，霧也散了。");
        await Saved(r,"風止了，霧也散了。");
        Click(r,"ReaderDocUndo");
        await Saved(r,"風停了。\n霧散了。");
        if ((string)Get(surface,"SelectedText")!="風停了。\n霧散了。") throw new InvalidDataException("Undo selection");
        Click(r,"ReaderDocRedo");
        await Saved(r,"風止了，霧也散了。");
        Capture(r,"changes");
        Click(r,"Return");
        await Wait(()=>!r.IsVisible && Control<TextBox>(editor,"TargetText").Text.Contains("青燈"),
            "updated translation in studio");
        Console.WriteLine("PASS open work, inline edit, rewrite across paragraphs, undo/redo and studio refresh");
        await Wait(()=>!(bool)Get(w,"navigating"),"refreshed");
        File.WriteAllBytes(RecoveryFile,probe.First);
        r=await Modal(w,"ReadStudio","ReaderWindow");
        await Saved(r,"風止了，霧也散了。");
        if (probe.Writes!=2 || probe.Queries!=2) throw new InvalidDataException("Replay on recovery");
        Console.WriteLine("PASS earlier pending receipt did not replace a newer version");
        if (File.Exists(Path.Combine(dir,"local-port.txt"))) await LocalRewrite(w,r);
        else
        {
            Select(r,"青燈");
            Call(Control<FrameworkElement>(r,"Surface"),"InsertText","綠燈");
            await Saved(r,"一盞綠燈");
        }
        Click(r,"Return");
        await Wait(()=>!r.IsVisible,"return to studio");
        Console.WriteLine("PASS reopen same saved manuscript");
    }

    // Opt-in only, an ephemeral local model for the synthetic fixture. Do not
    // select a paid service, store a profile or add a key to this request.
    static async Task LocalRewrite(Window w, Window r)
    {
        int port=int.Parse(File.ReadAllText(Path.Combine(dir,"local-port.txt")));
        if(port is < 1024 or > 65535) throw new ArgumentOutOfRangeException(nameof(port));
        string url=$"http://127.0.0.1:{port}/v1";
        var settings=Get(w,"settings");
        var role=((IEnumerable)Get(settings,"roles")).Cast<object>().Single(x=>(string)Get(x,"Id")=="understanding");
        Call(role,"Use","chat");
        Call(role,"ConnectTo",url,true);
        Call(role,"SelectModel","breeze2-8b-q4");
        var p=((JsonObject)Call(settings,"Profiles")!)["understanding"]!;
        if (p["backend"]!.ToString()!="chat" || p["base_url"]!.ToString()!=url ||
            p["local_only"]!.GetValue<bool>()!=true || p["model"]!.ToString()!="breeze2-8b-q4")
            throw new InvalidOperationException("Refused unexpected provider");
        Select(r,"小船");
        var s=await Modal(r,"RewriteText","SuggestionWindow");
        await Wait(()=>Available(s,"SendSuggestion"),"price and scope preview");
        if (!Control<TextBlock>(s,"Model").Text.Contains("breeze2-8b-q4"))
            throw new InvalidOperationException("Unexpected model");
        Control<TextBox>(s,"RequestText").Text="依原文將選取的「小船」改成「小艇」，保留未選文字。";
        var watch=Stopwatch.StartNew();
        Click(s,"SendSuggestion");
        await Wait(()=>!s.IsVisible,"submit suggestion");
        await Wait(()=>Available(r,"ReaderSuggestion") &&
            (Control<Button>(r,"ReaderSuggestion").Content as string) is not "局部重譯中…","reply",90);
        Console.WriteLine($"Received response after {watch.Elapsed.TotalSeconds:F2} s");
        if (!Text(r).Contains("小船駛進")) throw new InvalidOperationException("Applied without approval");
        var comparison=await Modal(r,"ReaderSuggestion","SuggestionWindow");
        await Wait(()=>Available(comparison,"SendSuggestion") || Available(comparison,"DismissSuggestion"),"response");
        Capture(comparison,"reply");
        if(!Available(comparison,"SendSuggestion") || Control<TextBlock>(comparison,"After").Text!="小艇")
            throw new InvalidOperationException("Review the returned result");
        Click(comparison,"SendSuggestion");
        await Wait(()=>!comparison.IsVisible && Text(r).Contains("小艇駛進了港口。"),"selection only");
        Console.WriteLine("PASS actual local provider, original kept until approval, only selected text changed");
    }
}
