using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Threading;
using System.Xml.Linq;

namespace Workshop.Desktop;

// Only the synthetic two-chapter book. The first-run and subsequent-reader
// checks never read from the user's normal reader or any previous artifacts.
internal partial class SessionWindow
{
    private static bool Fixture(string root)
    {
        if (Path.GetFileName(root) != "work" || Directory.Exists(Path.Combine(root, "editions"))) return false;
        using var marker = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(Path.GetDirectoryName(root)!, "sample-trial.json")));
        using var book = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(root, "book.json")));
        var info = marker.RootElement;
        var meta = book.RootElement;
        return info.GetProperty("fixture").GetString() == "reader-r06-fog" &&
            info.GetProperty("project").GetString() == "work" &&
            info.GetProperty("book").GetString() == meta.GetProperty("book").GetString() &&
            meta.GetProperty("title").GetString() == "霧港來信" &&
            meta.GetProperty("format").GetString() == "reader-r06-handoff";
    }

    private static IEnumerable<string> ControlNames(DependencyObject root)
    {
        if (root is Control) yield return root.GetType().FullName!;
        for (int n = 0; n < VisualTreeHelper.GetChildrenCount(root); n++)
            foreach (var name in ControlNames(VisualTreeHelper.GetChild(root, n))) yield return name;
    }

    private void CheckNative(string folder)
    {
        using var app = Process.GetCurrentProcess();
        var python = host.ActiveCore ?? throw new InvalidDataException("No session");
        string root = AppContext.BaseDirectory;
        string name = typeof(SessionWindow).Assembly.GetName().Name!;
        using var dependencies = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(root, name + ".deps.json")));
        using var runtime = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(root, name + ".runtimeconfig.json")));
        static string[] Modules(Process p) =>
            p.Modules.Cast<ProcessModule>().Select(m => m.ModuleName).Order().ToArray();
        var evidence = new
        {
            desktop = Modules(app), child = python.ProcessName, childModules = Modules(python),
            libraries = dependencies.RootElement.GetProperty("libraries").EnumerateObject().Select(p => p.Name).ToArray(),
            frameworks = runtime.RootElement.GetProperty("runtimeOptions").GetProperty("frameworks").EnumerateArray()
                .Select(p => p.GetProperty("name").GetString()).ToArray(),
            controls = ControlNames(this).Distinct().Order().ToArray(),
            files = Directory.EnumerateFiles(root).Select(Path.GetFileName).Order().ToArray()
        };
        string json = JsonSerializer.Serialize(evidence, new JsonSerializerOptions { WriteIndented = true });
        File.WriteAllText(Path.Combine(folder, "native.json"), json);
        Require(evidence.libraries.Length == 1 && evidence.libraries[0].StartsWith(name + "/") &&
            evidence.frameworks.Contains("Microsoft.WindowsDesktop.App") && evidence.controls.Contains(typeof(Button).FullName) &&
            evidence.controls.Contains(typeof(ScrollViewer).FullName) && evidence.child == "python" &&
            !new[] { "WebView", "Electron", "Chromium", "libcef", "node.exe", "node.dll", "Tauri", "mshtml" }
                .Any(s => json.Contains(s, StringComparison.OrdinalIgnoreCase)), "Native dependencies");
    }

    private bool HasLabel(string value) => Items.Children.OfType<TextBlock>().Any(l => l.Text.Contains(value));
    private bool HasAction(string value) => Items.Children.OfType<Button>()
        .Any(b => AutomationProperties.GetName(b).Contains(value));

    private static void VerifyArchive(string file, bool bilingual, string first, string second)
    {
        using var zip = ZipFile.OpenRead(file);
        var pages = zip.Entries.Where(e => e.FullName.StartsWith("EPUB/chapter-") &&
            e.FullName.EndsWith(".xhtml")).OrderBy(e => e.FullName).ToArray();
        Require(pages.Length == 2, "chapter count");
        for (int i = 0; i < 2; i++)
        {
            using var data = pages[i].Open();
            var paras = XDocument.Load(data).Descendants().Where(x => x.Name.LocalName == "p").ToArray();
            bool Source(XElement p) => (string?)p.Attribute("class") == "source";
            int sources = paras.Count(Source);
            var text = string.Join("\n", paras.Where(p => !Source(p)).Select(p => p.Value));
            Require(sources == (bilingual ? i == 0 ? 45 : 7 : 0) && text == (i == 0 ? first : second),
                $"chapter {i}, originals {sources}, current {text.Length}");
        }
    }

    internal static async Task<int> CheckWholeBook(string folder, string? upgraded = null, bool forms = false,
        bool unresolved = false)
    {
        if (Directory.Exists(folder) || File.Exists(folder)) return 2;
        Directory.CreateDirectory(folder);
        try
        {
            if (forms)
            {
                await CheckObservation(folder);
                File.WriteAllText(Path.Combine(folder, "passed.txt"), "Simulated reading forms only. No human observation.");
                return 0;
            }
            if (upgraded != null) Require(Fixture(upgraded), "Only a fresh reader-r06-fog fixture is allowed.");
            var root = upgraded ?? Path.Combine(folder, "trial");
            var w = await Hidden(root);
            string first = w.Paper.EditorText, second = (await w.ReadPage(1)).Text;
            Require(w.ChapterIndex == 0 && w.Version == 0 && first.StartsWith("抵達港口") &&
                second.StartsWith("門後"), "fixture text or revision");
            string editions = Path.Combine(root, "editions");
            if (upgraded == null)
            {
                await w.Click(w.Editions);
                Require(w.HasLabel("現稿 51 段") && !Directory.Exists(editions), "whole preview " + w.Status.Text);
                await w.Click(w.Item("改為雙語"));
                Require(w.HasLabel("原文 52 段，現稿 51 段") && !Directory.Exists(editions), "bilingual scope");
                w.Capture(Path.Combine(folder, "whole-preview.png"));
                await w.Click(w.Item("另存整書雙語試閱"));
                var previous = w.exported ?? throw new InvalidDataException(w.Status.Text);
                VerifyArchive(previous, true, first, second);
                byte[] original = File.ReadAllBytes(previous);
                int seam = first.IndexOf("霧的另一頭", StringComparison.Ordinal);
                await w.Click(w.Editions);
                w.Paper.SelectOffsets(seam, seam);
                w.Paper.InsertText("\n");
                await w.Click(w.Editions);
                Require(w.Version == 1 && w.HasLabel("現稿 52 段"), "save barrier on export " + w.Status.Text);
                await w.Click(w.Item("另存整書單語試閱"));
                Require(w.exported != previous && File.ReadAllBytes(previous).SequenceEqual(original),
                    "old preview changed");
                VerifyArchive(w.exported!, false, first.Insert(seam, "\n"), second);
            }

            await w.Click(w.Editions);
            await w.Click(w.Item("出版檢查"));
            Require(w.HasLabel("尚不能正式匯出") && !w.HasAction("匯出正式") &&
                w.HasLabel("已定案 0／2"), "initial gate " + w.Status.Text);
            w.Capture(Path.Combine(folder, "blocked.png"));
            w.CheckNative(folder);
            if (unresolved)
            {
                Require(w.HasLabel("請核對否定或限制") && !w.HasAction("核對本章並定案") &&
                    !Directory.Exists(editions), "existing finding must block approval and release");
                await w.Click(w.Item("回到整書試閱"));
                Require(w.HasLabel("請核對否定或限制") && w.HasAction("另存整書單語試閱"),
                    "preview must keep outstanding warning");
                await w.Click(w.Item("另存整書單語試閱"));
                VerifyArchive(w.exported ?? throw new InvalidDataException(w.Status.Text), false, first, second);
                await w.CloseChecked();
                File.WriteAllText(Path.Combine(folder, "passed.txt"),
                    "An unresolved original finding prevents approval and publication, and remains visible on trial export.");
                return 0;
            }

            async Task Confirm(int done)
            {
                await w.Click(w.Item("核對本章並定案"));
                Require(w.HasAction("確認這版全章") && !w.HasAction("匯出正式"), "chapter comparison " + w.Status.Text);
                await w.Click(w.Item("確認這版全章"));
                Require(w.HasLabel($"已定案 {done}／2"), "progress " + done + " " + w.Status.Text);
            }
            if (upgraded == null)
            {
                await Confirm(1);
                await w.Click(w.Item("前往　" + w.chapters[1].Title));
                await Confirm(2);
                Require(w.HasLabel("未交接書庫") && !w.HasAction("匯出正式") &&
                    Directory.GetFiles(editions, "*.epub").Length == 2, "a trial can never register an edition");
            }
            else
            {
                await w.Click(w.Item("核對本章並定案"));
                await w.Click(w.Item("取消定案"));
                Require(w.HasLabel("已定案 0／2"), "cancel is read only");
                await Confirm(1);
                Require(!w.HasAction("匯出正式") && !Directory.Exists(editions), "incomplete export");
                await w.Click(w.Item("前往　" + w.chapters[1].Title));
                Require(w.ChapterIndex == 1 && w.Version == 0, "chapter transition");
                await Confirm(2);
                w.Capture(Path.Combine(folder, "ready.png"));
                await w.Click(w.Item("匯出正式單語"));
                var mono = w.exported ?? throw new InvalidDataException(w.Status.Text);
                VerifyArchive(mono, false, first, second);
                byte[] original = File.ReadAllBytes(mono);
                await w.CloseChecked();
                w = await Hidden(root);
                await w.Click(w.Editions);
                await w.Click(w.Item("改為雙語"));
                await w.Click(w.Item("出版檢查"));
                Require(w.ChapterIndex == 1 && w.HasLabel("已定案 2／2"), "approval across reopen");
                await w.Click(w.Item("匯出正式雙語"));
                var dual = w.exported ?? throw new InvalidDataException(w.Status.Text);
                VerifyArchive(dual, true, first, second);
                Require(dual != mono && File.ReadAllBytes(mono).SequenceEqual(original), "old release changed");
                w.Paper.SelectOffsets(0, 0);
                w.Paper.InsertText("新");
                await w.Click(w.Editions);
                await w.Click(w.Item("出版檢查"));
                Require(w.Version == 1 && w.HasLabel("已定案 1／2") && !w.HasAction("匯出正式"),
                    "new wording cannot inherit chapter approval " + w.Status.Text);
                VerifyArchive(mono, false, first, second);
                VerifyArchive(dual, true, first, second);
            }
            await w.CloseChecked();
            File.WriteAllText(Path.Combine(folder, "passed.txt"), upgraded == null ?
                "Two-chapter preview. Bilingual and monolingual archives. Existing copy retained. Publication blocked." :
                "Synthetic handoff. Cancel, confirm chapter one, block, chapter two, single, reopen, bilingual, new wording blocked, editions preserved.");
            return 0;
        }
        catch (Exception ex)
        {
            File.WriteAllText(Path.Combine(folder, "failure.txt"), ex.ToString());
            return 1;
        }
    }

    private static async Task CheckObservation(string folder)
    {
        string project = Path.Combine(folder, "simulation");
        using (var setup = new SessionHost(project)) await setup.Call<Book>(new { op = "start" });
        async Task<SessionWindow> Invite()
        {
            var w = new SessionWindow(project) { ShowActivated = false, ShowInTaskbar = false,
                WindowStartupLocation = WindowStartupLocation.Manual, Left = -20000, Top = -20000, Opacity = 0 };
            w.InviteFirstRead();
            w.Show();
            await Dispatcher.Yield(DispatcherPriority.ApplicationIdle);
            Require(!w.Page.IsVisible && w.Invitation.IsVisible && w.host.ActiveCore == null, "no premature exposure");
            return w;
        }
        var w = await Invite();
        w.Later.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        Require(!w.IsVisible && !Directory.Exists(w.NotesFolder), "later must not record a session");
        w = await Invite();
        await w.Click(w.StartReading);
        Require(w.observation?.Kind == "first-read" && File.Exists(w.OpenedNote) && w.Page.IsVisible,
            "first read " + w.InvitationNote.Text);
        await w.Click(w.Record);
        w.Capture(Path.Combine(folder, "reading-form.png"));
        w.CheckNative(folder);
        TextBox Field(string key) => w.Items.Children.OfType<DockPanel>()
            .SelectMany(p => p.Children.OfType<TextBox>()).Single(t => AutomationProperties.GetAutomationId(t) == key);
        void Fill(string key, string value) => Field(key).Text = value;
        var outcomes = w.Items.Children.OfType<WrapPanel>().Single().Children.OfType<RadioButton>().ToArray();
        Require(Field("activeSeconds").Text.Length == 0 && outcomes.All(b => b.IsChecked != true), "no preset approval");
        outcomes.Single(b => (string)b.Content == "受阻").IsChecked = true;
        Fill("characters", "20");
        Fill("corrections", "-1");
        await w.Click(w.Item("保存本機紀錄"));
        Require(w.observation != null && w.Status.Text.Contains("非負整數"), "invalid count rejected");
        Fill("corrections", "0");
        Fill("findControl", "1");
        await w.Click(w.Record);
        await w.Click(w.Record);
        Require(Field("characters").Text == "20", "retain unfinished answers");
        await w.Click(w.Item("保存本機紀錄"));
        Require(w.observation == null, "save reading record " + w.Status.Text);
        await w.CloseChecked();
        w = await Invite();
        Require(w.returningReader, "repeat reading must not count twice");
        await w.Click(w.StartReading);
        Require(w.Page.IsVisible && w.observation == null, "repeat reading");
        foreach (var kind in new[] { "合段", "跨段改寫", "自願排版" })
        {
            await w.Click(w.Record);
            await w.Click(w.Item(kind));
            await w.Click(w.Record);
            Fill("activeSeconds", "0.01");
            await w.Click(w.Item("保存本機紀錄"));
            await w.Click(w.Item("繼續閱讀"));
        }
        var seen = new HashSet<string>();
        foreach (var path in Directory.GetFiles(w.NotesFolder, "*.json"))
        {
            using var doc = JsonDocument.Parse(File.ReadAllBytes(path));
            var note = doc.RootElement;
            Require(note.GetProperty("source").GetString() == "simulation" &&
                !note.TryGetProperty("passed", out _) && !note.TryGetProperty("title", out _), "self-report isolation");
            if (!note.TryGetProperty("kind", out var kind)) continue;
            Require(seen.Add(kind.GetString()!), "duplicate");
            if (kind.GetString() == "first-read")
            {
                var fields = note.GetProperty("counts");
                Require(note.GetProperty("outcome").GetString() == "blocked" &&
                    fields.GetProperty("activeSeconds").ValueKind == JsonValueKind.Null &&
                    fields.GetProperty("corrections").GetInt32() == 0 && fields.GetProperty("findControl").GetInt32() == 1,
                    "unknown and zero are different");
            }
        }
        Require(seen.SetEquals(["first-read", "join", "rewrite", "layout"]), "segregated observations");
        await w.CloseChecked();
    }
}
