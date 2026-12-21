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
        ShowTools();
        PanelTitle.Text = title;
        Items.Children.Clear();
        Drawer.Width = Math.Min(ActualWidth * .44, tool == Work ? 445 : 335);
        Drawer.Visibility = Visibility.Visible;
        SearchBox.Visibility = tool == Find ? Visibility.Visible : Visibility.Collapsed;
        Scroll.ScrollToTop();
    }

    private async void Tool(object sender, RoutedEventArgs e)
    {
        if (busy || Paper.IsComposing) return;
        if (tool == sender) { HideTool(sender, e); return; }
        await Saved(async () =>
        {
            tool = (Button)sender;
            if (tool == Contents) await Catalogue();
            else if (tool == Work) await Workspace();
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
                Option("匯出本章試閱 EPUB", Publish, "單語譯文，另存新檔");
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
        foreach (var chapter in chapters)
        {
            var b = Option($"第 {chapter.Index + 1} 章　{chapter.Title}", () => Navigate(chapter.Index));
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
                    "revision" => "採用修訂", "terms" => "批次改名", "workspace" => "切換譯稿",
                    "model" => "採用模型候選", _ => "手動修改"
                }
            };
            string title = $"第 {item.Version} 版　{kind}";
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

    private async Task Publish()
    {
        exported = await host.Call<string>(new { op = "preview", chapter = ChapterIndex, expected = Version });
        Collapse();
        Say($"已匯出本章第 {Version} 版　·　{Path.GetFileName(exported)}");
        hide.Stop();
        Folder.Visibility = Visibility.Visible;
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
