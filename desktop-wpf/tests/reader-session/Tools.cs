using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Threading;

namespace Workshop.Desktop;

internal partial class SessionWindow
{
    private TextBlock Label(string s, string color = "Muted", double font = 14)
    {
        var label = new TextBlock { Text = s, Foreground = (Brush)FindResource(color), FontSize = font,
            TextWrapping = TextWrapping.Wrap, LineHeight = font * 1.6, Margin = new(6,6,6,6) };
        Items.Children.Add(label);
        return label;
    }

    private Button Option(string text, Func<Task> action, string? note = null)
    {
        var box = new StackPanel();
        box.Children.Add(new TextBlock { Text = text, TextWrapping = TextWrapping.Wrap, FontSize = 15,
            Foreground = (Brush)FindResource("Ink"), LineHeight = 24 });
        if (note != null) box.Children.Add(new TextBlock { Text = note, TextWrapping = TextWrapping.Wrap,
            Margin = new(0,4,0,0), LineHeight = 21, FontSize = 13 });
        var button = new Button { Content = box, HorizontalContentAlignment = HorizontalAlignment.Stretch,
            Padding = new(6,7,6,7), Margin = new(0,0,0,3) };
        button.Click += async (_, _) => await Saved(action);
        Items.Children.Add(button);
        return button;
    }

    private void Panel(string title)
    {
        HideLookup();
        readingReturn = null;
        comparingSuggestion = null;
        UpdateSuggestion();
        ShowTools();
        PanelTitle.Text = title;
        Items.Children.Clear();
        Drawer.Width = Math.Min(ActualWidth * .44, tool == Work || tool == Editions || tool == Record ? 445 : 335);
        Drawer.Visibility = Visibility.Visible;
        UpdateSectionEnd();
        SearchBox.Visibility = tool == Find ? Visibility.Visible : Visibility.Collapsed;
        Scroll.ScrollToTop();
    }

    private async void Tool(object sender, RoutedEventArgs e)
    {
        if (busy || Paper.IsComposing) return;
        if (tool == sender && !(sender == Record && observation?.Running == true)) { HideTool(sender, e); return; }
        await Saved(async () =>
        {
            tool = (Button)sender;
            if (tool == Contents) await Catalogue();
            else if (tool == Work) await Workspace();
            else if (tool == Editions) await WholeBook(false, false);
            else if (tool == Record) ReadingRecord();
            else if (tool == Find)
            {
                Panel("搜尋本章");
                if (Paper.SelectedText.Length is > 0 and < 120) Query.Text = Paper.SelectedText;
                if (Query.Text.Length != 0) await Lookup();
                _ = Dispatcher.BeginInvoke(DispatcherPriority.ContextIdle, () =>
                {
                    if (tool == Find) { Query.Focus(); Query.SelectAll(); }
                });
            }
            else if (tool == Display)
            {
                Panel("閱讀設定");
                Option(vertical ? "改為橫排" : "改為直排", () => Format(!vertical, size));
                Option("放大文字", () => Format(vertical, size + 2)).IsEnabled = size < 42;
                Option("縮小文字", () => Format(vertical, size - 2)).IsEnabled = size > 12;
                Label($"目前字級　{size}");
            }
            else
            {
                Panel("工作稿");
                Option("修訂與候選", Candidates, "比較修訂草稿與其他譯稿");
                Option("審核與沿用", Review, "查看定案、待核對及可能缺譯的地方");
                Option("修改紀錄", Revisions, "查看舊稿、還原版本");
                Option("匯出本章試閱 EPUB", () => Publication(false), "單語譯文或雙語對照，另存新檔");
                Label($"試讀副本　·　第 {Version} 版");
            }
        });
    }

    private Task Format(bool direction, int value)
    {
        vertical = direction;
        size = Math.Clamp(value, 12, 42);
        Collapse();
        Paper.ReflowEditor(vertical, size);
        return Task.CompletedTask;
    }

    private Task SelectText(int start, int end)
    {
        Collapse();
        Paper.SelectOffsets(start, end);
        return Task.CompletedTask;
    }

    private async Task Catalogue()
    {
        Panel("目錄與書籤");
        var duplicateTitles = chapters.GroupBy(c => c.Title).Where(g => g.Count() > 1)
            .Select(g => g.Key).ToHashSet();
        int position = 0;
        foreach (var chapter in chapters)
        {
            position++;
            var b = Option(chapter.Title, () => Navigate(chapter.Index),
                duplicateTitles.Contains(chapter.Title) ? $"同名章節　·　目錄位置 {position}" : null);
            if (chapter.Index == ChapterIndex) b.Background = new SolidColorBrush(Color.FromRgb(35, 65, 61));
        }
        Label("本章書籤", "Mint");
        var page = await ReadPage(ChapterIndex);
        if (page.Version != Version) throw new InvalidDataException("書籤已更新，請重新讀取。");
        if (page.Marks.Count == 0) Label("點上方的書籤圖示，即可記下閱讀位置。");
        foreach (var (name, offset) in page.Marks.OrderBy(m => m.Value))
        {
            Option(name, () => SelectText(offset, offset));
            Option("移除書籤", async () => { await WriteMark(name, null); await Catalogue(); });
        }
    }

    private Task<Dictionary<string,int>> WriteMark(string name, int? offset) =>
        host.Call<Dictionary<string,int>>(new { op = "bookmark", chapter = ChapterIndex, expected = Version, name, offset });

    private static string Short(string text, int count = 36)
    {
        text = text.Replace('\n','　').Replace('\u2028','　');
        var cuts = StringInfo.ParseCombiningCharacters(text);
        return cuts.Length > count ? text[..cuts[count]] + "…" : text;
    }

    private async void Mark(object sender, RoutedEventArgs e)
    {
        await Saved(async () =>
        {
            var pos = Paper.DocumentPosition;
            int at = pos.Active < 0 ? pos.ReadingOffset : Math.Min(pos.Anchor, pos.Active);
            var page = await ReadPage(ChapterIndex);
            string caption = Short(Paper.EditorText[at..], 18).Trim();
            if (caption.Length == 0) caption = "章末";
            string name = caption;
            for (int n = 2; page.Marks.ContainsKey(name); n++) name = caption + $" ({n})";
            await WriteMark(name, at);
            if (tool == Contents) await Catalogue();
            Say("已加入書籤　·　可在目錄中找到");
        });
    }

    private async Task Workspace()
    {
        Panel("工作區　·　原文對照");
        var rows = await host.Call<Row[]>(new { op = "workspace", chapter = ChapterIndex, expected = Version });
        Label($"第 {Version} 版　·　選取譯文回到正文", "Mint");
        var pos = Paper.DocumentPosition;
        int at = pos.Active < 0 ? pos.ReadingOffset : Math.Min(pos.Anchor, pos.Active);
        Button? here = null;
        foreach (var r in rows)
        {
            string sources = string.Join("\n", r.Sources.Select(s => s.Text));
            if (r.Precision == "group") sources = "整組對照　" + sources;
            var item = Option(r.Text.Length == 0 ? "（空段）" : r.Text, () => SelectText(r.Start, r.End), sources);
            if (r.Start <= at && at <= r.End) here = item;
        }
        if (here != null)
        {
            here.Background = new SolidColorBrush(Color.FromRgb(35, 65, 61));
            _ = Dispatcher.BeginInvoke(DispatcherPriority.Loaded, () => here.BringIntoView());
        }
    }

    private void SearchKey(object sender, KeyEventArgs e)
    {
        if (e.Key != Key.Enter) return;
        e.Handled = true;
        SearchClick(sender, e);
    }

    private async void SearchClick(object sender, RoutedEventArgs e) => await Saved(Lookup);

    private async Task Lookup()
    {
        Items.Children.Clear();
        Scroll.ScrollToTop();
        if (string.IsNullOrWhiteSpace(Query.Text)) { Label("請輸入要找的文字。"); return; }
        var hits = await host.Call<Hit[]>(new { op = "search", chapter = ChapterIndex, expected = Version,
            query = Query.Text });
        Label($"第 {Version} 版　·　找到 {hits.Length} 處", "Mint");
        foreach (var hit in hits)
        {
            string text = Paper.EditorText;
            int start = text.LastIndexOf('\n', Math.Max(0,hit.Start - 1)) + 1;
            int end = text.IndexOf('\n', hit.End);
            Option(Short(text[start..(end < 0 ? text.Length : end)], 72), () => SelectText(hit.Start, hit.End));
        }
    }

    private async Task Revisions()
    {
        Panel("修改紀錄");
        var history = await host.Call<Receipt[]>(new { op = "history", chapter = ChapterIndex, expected = Version });
        foreach (var item in history)
        {
            string kind = item.Kind switch
            {
                "undo" => "復原", "redo" => "重做", "restore" => $"還原第 {item.Target} 版",
                "init" => "原始工作稿", "coverage" => "註記缺譯原因",
                _ => item.Actor switch
                {
                    "revision" => "採用修訂", "terms" => item.Offer != null ? "修改稱呼" : "撤回稱呼", "workspace" => "切換譯稿",
                    "model" => "採用模型候選", _ => "手動修改"
                }
            };
            string title = $"第 {item.Version} 版　{kind}";
            if (item.Actor == "terms" && item.Offer != null)
                Option($"查看第 {item.Version} 版的稱呼修改", () => WithdrawPreview(item.Version),
                    "只撤回這次改名，保留之後另改的文字。");
            if (item.Version == Version) { Label("目前　" + title, "Mint"); continue; }
            Option(title, async () =>
            {
                string old = await host.Call<string>(new { op = "version", chapter = ChapterIndex,
                    expected = Version, target = item.Version });
                Panel($"第 {item.Version} 版");
                Option($"還原為第 {item.Version} 版", () => Jump("restore", item.Version), "目前的內容仍會留在紀錄裡");
                Option("回到修改紀錄", Revisions);
                Label(old, "Ink", 16);
            }, DateTimeOffset.FromUnixTimeSeconds((long)item.Created).ToLocalTime().ToString("MM/dd  HH:mm:ss"));
        }
    }

    private sealed record Withdrawal(int Version, int Batch, string Token, TermLocation[] Current, string[] Skipped);

    private async Task WithdrawPreview(int batch)
    {
        int expected = Version, chapter = ChapterIndex;
        var view = await host.Call<Withdrawal>(new { op = "withdrawPreview", chapter, expected, batch });
        if (view.Batch != batch || view.Version != expected) throw new InvalidDataException("請重新查看修改紀錄。");
        Panel("撤回稱呼修改");
        Label($"第 {batch} 版　·　可撤回 {view.Current.Length} 處，保留 {view.Skipped.Length} 處", "Mint");
        foreach (var row in view.Current)
        {
            Label(row.Context, "Ink", 15);
            Label($"「{row.Old}」→「{row.Replacement}」", "Mint");
        }
        if (view.Skipped.Length > 0)
        {
            Label("下列位置已改動或無法核對，不會改寫。以下是當時的文字。", "Gold");
            foreach (var before in view.Skipped) Label(before);
        }
        if (view.Current.Length > 0)
            Option($"確認撤回 {view.Current.Length} 處", async () =>
            {
                if (chapter != ChapterIndex || expected != Version) throw new InvalidDataException("請重新確認撤回範圍。");
                await SaveView();
                var write = new Write(Guid.NewGuid().ToString("N"), chapter, expected, null);
                await CommitDecision(write, new { op = "withdrawTerms", batch, chapter, expected,
                    token = view.Token, command = write.Command, confirmed = true });
            }, batch == expected ? "復原這次改名，連同原先的選取和判定。" : "另存一次修改。後來改過的地方保留現稿。");
        Option("回到修改紀錄", Revisions);
    }

    private sealed record PublicationPreview(string Token, int Version, bool Bilingual,
        int Originals, int Paragraphs, string[] Warnings);

    private async Task Publication(bool bilingual)
    {
        int chapter = ChapterIndex, expected = Version;
        string mode = bilingual ? "雙語" : "單語";
        Panel("匯出本章試閱 EPUB");
        Label(ChapterTitle.Text, "Ink", 17);
        Label($"第 {expected} 版　·　{mode}試閱", "Mint", 16);
        Option(bilingual ? "改為單語譯文" : "改為雙語對照", () => Publication(!bilingual));
        var summary = await host.Call<PublicationPreview>(new { op = "publicationPreview", chapter, expected, bilingual });
        if (summary.Version != expected || summary.Bilingual != bilingual || string.IsNullOrEmpty(summary.Token))
            throw new InvalidDataException("無法確認這份試閱的範圍。");
        Label(bilingual ? $"原文 {summary.Originals} 段，現稿 {summary.Paragraphs} 段。合譯時按整組對照。" :
            $"依目前的分段輸出 {summary.Paragraphs} 段譯文。", "Ink");
        foreach (string note in summary.Warnings) Label(note, "Gold");
        Option($"另存{mode} EPUB", async () =>
        {
            if (chapter != ChapterIndex || expected != Version) throw new InvalidDataException("現稿已變更，請重新預覽。");
            exported = await host.Call<string>(new { op = "publicationExport", chapter, expected, bilingual,
                token = summary.Token });
            Collapse();
            Say($"已匯出本章第 {Version} 版　·　{mode} EPUB");
            hide.Stop();
            Folder.Visibility = Visibility.Visible;
        }, "儲存為新檔，保留先前試閱本。");
        Option("取消", () => { Collapse(); return Task.CompletedTask; });
    }

    private void Reveal(object sender, RoutedEventArgs e)
    {
        if (exported == null) return;
        try
        {
            Process.Start(new ProcessStartInfo(Path.GetDirectoryName(exported)!) { UseShellExecute = true });
        }
        catch (Exception ex) { Say(ex.Message, true); }
    }
}
