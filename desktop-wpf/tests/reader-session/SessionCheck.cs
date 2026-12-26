using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using System.Xml.Linq;

namespace Workshop.Desktop;

// Only the self-written two chapter book, in a fresh folder. No global input,
// clipboard, model, network, live library or production configuration.
internal partial class SessionWindow
{
    private static void Require(bool ok, string scenario)
    {
        if (!ok) throw new InvalidOperationException(scenario);
    }

    private async Task Ready()
    {
        var timer = Stopwatch.StartNew();
        do
        {
            await Task.Delay(15);
            await Dispatcher.Yield(DispatcherPriority.ApplicationIdle);
            if (timer.Elapsed.TotalSeconds > 12) throw new TimeoutException(Status.Text);
            Require(queue.Error == null, queue.Error ?? "");
        }
        while (busy || queue.Dirty);
    }

    private async Task Click(Button b)
    {
        Require(b.IsEnabled, "Button disabled " + b.Name);
        b.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        await Ready();
    }

    private Button Item(string text) => Items.Children.OfType<Button>()
        .FirstOrDefault(b => ((StackPanel)b.Content).Children.OfType<TextBlock>().First().Text.Contains(text))
        ?? throw new Exception("Missing " + text + " " + Status.Text);

    private void Capture(string path)
    {
        Page.UpdateLayout();
        var image = new RenderTargetBitmap((int)Page.ActualWidth, (int)Page.ActualHeight, 96, 96, PixelFormats.Pbgra32);
        image.Render(Page);
        var png = new PngBitmapEncoder();
        png.Frames.Add(BitmapFrame.Create(image));
        using var file = File.Open(path, FileMode.CreateNew);
        png.Save(file);
    }

    private static string ReadPreview(string path)
    {
        using var zip = ZipFile.OpenRead(path);
        using var stream = zip.GetEntry("EPUB/chapter.xhtml")!.Open();
        var body = XDocument.Load(stream, LoadOptions.PreserveWhitespace).Descendants().First(e => e.Name.LocalName == "body");
        foreach (var br in body.Descendants().Where(e => e.Name.LocalName == "br").ToList()) br.ReplaceWith("\u2028");
        return string.Join("\n",body.Descendants().Where(e => e.Name.LocalName == "p" &&
            (string?)e.Attribute("class") != "source").Select(e => e.Value));
    }

    private static async Task<SessionWindow> Hidden(string root,
        Func<SessionHost, object, Task<Receipt?>>? transport = null)
    {
        var window = new SessionWindow(root, transport) { ShowActivated = false, ShowInTaskbar = false,
            WindowStartupLocation = WindowStartupLocation.Manual, Left = -20000, Top = -20000, Opacity = 0 };
        window.Show();
        await window.OpenBook();
        await Dispatcher.Yield(DispatcherPriority.ApplicationIdle);
        return window;
    }

    private async Task CloseChecked()
    {
        var done = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        Closed += (_, _) => done.TrySetResult();
        Close();
        await done.Task.WaitAsync(TimeSpan.FromSeconds(10));
    }

    internal static async Task<int> Check(string folder)
    {
        if (Directory.Exists(folder) || File.Exists(folder)) return 2;
        Directory.CreateDirectory(folder);
        try
        {
            string root = Path.Combine(folder, "book");
            var w = await Hidden(root);
            await w.CheckLookup();
            var paper = w.Paper;
            string start = paper.EditorText;
            const string old = "雨停了，\n就把藍色";
            int a = start.IndexOf(old, StringComparison.Ordinal);
            Require(a > 0 && start.Split('\n').Length == 44 && w.Version == 0, "real import");
            w.Capture(Path.Combine(folder, "reader.png"));
            paper.SelectOffsets(a + old.Length, a);
            paper.InsertText("霧散了，請把藍色");
            await w.Ready();
            Require(w.Version == 1 && paper.EditorText == start.Replace(old, "霧散了，請把藍色"), "reverse selection");
            paper.EditKey(Key.Z, ModifierKeys.Control);
            await w.Ready();
            Require(paper.EditorText == start && paper.SelectedText == old && paper.DocumentPosition.Active == a, "Ctrl+Z");
            await w.Click(w.Redo);
            Require(w.Version == 3 && paper.EditorText.Contains("霧散了，請把藍色"), "redo");
            await w.Click(w.Undo);
            const string inserted = "晨霧散了，\n請推開\u2028湛藍色";
            paper.SelectOffsets(a, a + old.Length);
            paper.PasteText(inserted.Replace("\n","\r\n"));
            await w.Ready();
            string revised = start.Replace(old, inserted);
            Require(paper.EditorText == revised && w.Version == 5, "paste");
            await w.Click(w.Undo);
            Require(paper.EditorText == start && w.Version == 6, "paste is one change");
            await w.Click(w.Redo);
            Require(paper.EditorText == revised, "paste redo");
            await w.Click(w.Work);
            var rows = await w.host.Call<Row[]>(new { op="workspace", chapter=0, expected=w.Version });
            Require(string.Join("\n", rows.Select(r=>r.Text)) == revised &&
                    rows[38].Sources.Length == 2 && rows[39].Sources.Length == 2, "workspace text & origins");
            w.Capture(Path.Combine(folder, "parallel.png"));
            await w.Click(w.Item("晨霧"));
            await w.Click(w.Find);
            w.Query.Text = "散了，請推開湛藍色";
            await w.Saved(w.Lookup);
            await w.Click(w.Item("晨霧"));
            Require(paper.SelectedText == "散了，\n請推開\u2028湛藍色", "search jump");
            await w.Click(w.More);
            await w.Click(w.Item("匯出本章"));
            await w.Click(w.Item("另存單語"));
            var edition = w.exported!;
            Require(ReadPreview(edition) == revised, "monolingual EPUB");
            int seam = start.IndexOf("霧的另一頭", StringComparison.Ordinal);
            paper.SelectOffsets(seam, seam);
            paper.EditKey(Key.Enter, ModifierKeys.None);
            await w.Ready();
            int split = w.Version;
            Require(paper.EditorText == revised.Insert(seam, "\n") && split == 8, "old join");
            await w.Click(w.Bookmark);
            paper.SelectOffsets(0,0);
            paper.InsertText("試");
            paper.InsertText("讀");
            await w.Click(w.Contents);
            Require(w.Version == split + 1 && (await w.ReadPage(0)).Marks.Values.Single() == seam + 3,
                    "flush typing on drawer and relocate bookmark");
            await w.Click(w.Item(w.chapters[1].Title));
            Require(w.ChapterIndex == 1 && w.Version == 0, "switch");
            paper.SelectOffsets(0,0);
            paper.InsertText("新");
            await w.Click(w.Contents);
            await w.Click(w.Item(w.chapters[0].Title));
            Require(w.ChapterIndex == 0 && paper.EditorText == "試讀" + revised.Insert(seam,"\n"), "switch back");
            await w.Click(w.Contents);
            await w.Click(w.Item("霧的另一頭"));
            Require(paper.EditCaret == seam + 3, "bookmark jump");
            int pos = paper.EditorText.IndexOf("晨霧",StringComparison.Ordinal);
            paper.SelectOffsets(pos + 3, pos);
            await w.Ready();
            var before = paper.DocumentPosition;
            Require(before.ReadingOffset > 0 && before.Active == pos, "scrolled");
            await w.CloseChecked();
            w = await Hidden(root);
            paper = w.Paper;
            Require(w.Version == 9 && paper.DocumentPosition.Anchor == before.Anchor && paper.EditCaret == pos &&
                paper.DocumentPosition.ReadingOffset == before.ReadingOffset && (await w.ReadPage(0)).Marks.Values.Single() == seam + 3,
                $"reopen {before} -> {paper.DocumentPosition}");
            await w.Click(w.More);
            await w.Click(w.Item("修改紀錄"));
            await w.Click(w.Item("第 7 版"));
            await w.Click(w.Item("還原為第 7 版"));
            Require(w.Version == 10 && paper.EditorText == revised && ReadPreview(edition) == revised, "history");
            await w.Click(w.Undo);
            Require(paper.EditorText == "試讀" + revised.Insert(seam, "\n") && ReadPreview(edition) == revised, "undo restore");
            paper.SelectOffsets(0,0);
            paper.InsertText("壹");
            await w.CloseChecked();
            w = await Hidden(root);
            Require(w.Version == 12 && w.Paper.EditorText.StartsWith("壹試讀") && (await w.ReadPage(1)).Text.StartsWith("新門"),
                    "close with pending + other chapter");
            await w.CloseChecked();
            await TransportCheck(Path.Combine(folder, "fallback"));
            File.WriteAllText(Path.Combine(folder,"passed.txt"), "12 revisions, history restore, 2 chapters, 3 launches, shared output, error paths");
            return 0;
        }
        catch (Exception e)
        {
            File.WriteAllText(Path.Combine(folder, "failure.txt"), e.ToString());
            return 1;
        }
    }

    private static async Task TransportCheck(string root)
    {
        // Faults are injected in the test transport, never in the application host or database.
        int commits = 0;
        bool fail = true, offline = false;
        async Task<Receipt?> Transport(SessionHost host, object msg)
        {
            string op = JsonSerializer.SerializeToElement(msg).GetProperty("op").GetString()!;
            if (op == "commit")
            {
                commits++;
                if (fail) throw new IOException("write failed");
                await host.Call<Receipt?>(msg);
                offline = true;
                throw new IOException("reply lost");
            }
            if (offline) throw new IOException("offline");
            return await host.Call<Receipt?>(msg);
        }
        var w = await Hidden(root, Transport);
        var q = w.queue;
        w.Paper.SelectOffsets(0, 0);
        w.Paper.PasteText("試");
        await q.Flush();
        Require(q.Dirty && !q.Unknown && q.Error != null && (await w.ReadPage(0)).Pending.Length == 1 && commits == 1, "failure kept");
        Require(w.Paper.EditorText.StartsWith("試抵達") && w.Warning.IsVisible && !w.Work.IsEnabled &&
                !w.Notice.IsVisible && w.Backup.IsEnabled && w.Retry.IsEnabled, "failure visible, export blocked");
        w.Close();
        Require(w.IsVisible && !w.closing, "close cannot lose text");
        w.Capture(Path.Combine(Path.GetDirectoryName(root)!, "failure-recovery.png"));
        // Simulate a new process with only the staged record on disk.
        w.closing = true;
        w.Close();
        w = await Hidden(root, Transport);
        q = w.queue;
        Require(q.Recovery && w.Warning.IsVisible && w.Reason.Text.Contains("「試」") &&
            w.Paper.EditorText.StartsWith("抵達") && commits == 1, "uncommitted on reopen");
        string draft = await w.host.Call<string>(new { op="draft", chapter=0, command=q.First.Command });
        Require(draft.StartsWith("試抵達"), "stage recoverable");
        async Task Resolve()
        {
            w.Retry.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            var timer = Stopwatch.StartNew();
            while (w.busy && timer.Elapsed.TotalSeconds < 10) await Task.Delay(15);
            Require(!w.busy, "receipt timeout");
        }
        fail = false;
        await Resolve();
        Require(q.Dirty && q.Unknown && q.Version == 0 && commits == 2, "unknown");
        Require(w.Warning.IsVisible && !w.Discard.IsVisible && (string)w.Retry.Content == "查詢儲存結果",
            "unknown result must not enable discard or retry");
        await Resolve();
        Require(q.Unknown && commits == 2, "no retry");
        offline = false;
        await Resolve();
        var saved = await w.ReadPage(0);
        Require(!q.Dirty && q.Version == 1 && commits == 2 && saved.Text.StartsWith("試抵達") &&
            w.Paper.EditorText == saved.Text && saved.Pending.Length == 0 && !w.Warning.IsVisible, "lookup only");
        await w.CloseChecked();
    }
}
