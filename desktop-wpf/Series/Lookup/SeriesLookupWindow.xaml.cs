using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;

namespace Workshop.Desktop;

internal sealed partial class SeriesLookupWindow : Window
{
    private sealed record Volume(string Id, string Title)
    {
        public override string ToString() => Title;
    }
    private sealed record Hit(int Chapter, string Title, int Order, string Unit, string Paragraph, string Side, string Snippet)
    {
        internal string Heading { get; set; } = Title;
        public string Location => $"第 {Order} 段 · {Side}　{Heading}";
        public override string ToString() => $"{Location}　{Snippet}";
    }
    private sealed record Results(Volume[] Volumes, string Volume, Hit[] Items, int Total, int Offset, int PageSize, string? Focus);
    private sealed record Term(string Source, string Target);
    private sealed record Proof(string Edition, int Volume, int Paragraph);
    private sealed record Mapping(Term Term, int Revision, Proof[] Locations, bool InParagraph, bool Manual = false);
    private sealed record Near(string Current, string Previous, string Target);
    private sealed record Example(string? SourceQuote, string TargetQuote);
    private sealed record Report(string Source, string? Target, string Protection, bool Partial, string? SourceLanguage,
        string Basis, string? Language, bool Simulated, bool Remote, int Grouped, Mapping[] Items, Mapping[] ParagraphItems,
        Near[] Near, Example[] Examples, Dictionary<string, int> Exceptions, string Message);

    private static readonly JsonSerializerOptions Reader = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
    private readonly CoreHost host;
    private readonly string path;
    private readonly string book;
    private readonly ChapterLabels labels;
    private readonly int? startChapter;
    private readonly string? startParagraph;
    private CancellationTokenSource? request;
    private Results? page;
    private string? language;
    private string query = "";
    private bool replacing;

    internal (int Chapter, string Paragraph, string Unit)? Destination { get; private set; }

    internal SeriesLookupWindow(CoreHost host, string bookId, string title, int? chapter, string? paragraph,
        ChapterLabels labels)
    {
        this.host = host;
        book = bookId;
        this.labels = labels;
        path = $"/books/{bookId}/native-lookup";
        startChapter = chapter;
        startParagraph = paragraph;
        InitializeComponent();
        Closing += (_, e) => { if (changingWitness) e.Cancel = true; };
        Work.Text = title;
        Closed += (_, _) => request?.Cancel();
    }

    // Changing the hit or destination invalidates every older response, even
    // when the previous HTTP call has completed and is waiting on the UI thread.
    private async Task<T?> Read<T>(object body) where T : class
    {
        request?.Cancel();
        using var current = new CancellationTokenSource();
        request = current;
        try
        {
            var data = await host.CallAsync("POST", path, body, current.Token);
            current.Token.ThrowIfCancellationRequested();
            return data.Deserialize<T>(Reader) ?? throw new JsonException();
        }
        catch (OperationCanceledException) when (current.IsCancellationRequested) { return null; }
        catch (Exception error)
        {
            if (!current.IsCancellationRequested)
                LookupStatus.Text = error is CoreRefusal ? error.Message : "無法讀取預覽，請確認核心連線後重新查詢。";
            return null;
        }
        finally { if (request == current) request = null; }
    }

    private async void Start(object sender, RoutedEventArgs e)
    {
        LookupQuery.Focus();
        await Search(0, startChapter, startParagraph);
    }

    private void ClearReport()
    {
        ResetChinese();
        LookupLanguage.Text = LookupDetails.Text = LookupReport.Text = "";
        LookupJump.IsEnabled = false;
    }

    private async Task Search(int offset, int? chapter = null, string? paragraph = null, bool paging = false)
    {
        ClearReport();
        Controls.IsEnabled = LookupPrevious.IsEnabled = LookupNext.IsEnabled = false;
        LookupHits.ItemsSource = null;
        Position.ToolTip = null;
        Position.Text = LookupCount.Text = "";
        LookupStatus.Text = "正在查找本卷原文和已保存的現稿…";
        var volume = LookupVolume.SelectedValue as string;
        string term = paging ? query : LookupQuery.Text.Trim();
        var result = await Read<Results>(new { action = "search", query = term, volume, offset, chapter, paragraph });
        if (result == null) return;
        foreach (var item in result.Items)
        {
            if (labels.Title(item.Chapter) != ChapterLabels.Normalize(item.Title))
            {
                LookupStatus.Text = "工作稿的章名已變更，請重新載入目錄再搜尋。";
                return;
            }
            item.Heading = labels.Get(item.Chapter);
        }
        page = result;
        query = term;
        replacing = true;
        LookupVolume.ItemsSource = result.Volumes;
        LookupVolume.SelectedValue = result.Volume;
        LookupHits.ItemsSource = result.Items;
        LookupHits.SelectedItem = result.Items.FirstOrDefault(h => h.Paragraph == result.Focus) ?? result.Items.FirstOrDefault();
        replacing = false;
        LookupPrevious.IsEnabled = result.Offset > 0;
        LookupNext.IsEnabled = result.Offset + result.PageSize < result.Total;
        LookupCount.Text = result.Total == 0 ? "沒有符合的段落" :
            $"{result.Offset + 1}–{result.Offset + result.Items.Length} / {result.Total} 段　{(query.Length == 0 ? "全卷" : query)}";
        if (LookupHits.SelectedItem is not Hit hit)
        {
            LookupStatus.Text = "請更換卷次或關鍵字。清空後搜尋可列出全卷段落。";
            return;
        }
        LookupHits.ScrollIntoView(hit);
        await Inspect(hit, true);
    }

    private static string LanguageName(string? code) => code switch
    {
        "ja" => "日文", "zh-Hans" => "簡中", "zh-Hant" => "繁中", _ => "待確認"
    };

    private static string Describe(Report result)
    {
        var text = new StringBuilder();
        void Terms(string scope, Mapping[] rows)
        {
            text.AppendLine($"{scope}　預計送入 {rows.Length} 筆核准對應");
            foreach (var m in rows)
            {
                var where = m.InParagraph ? "" : "（同區塊其他段）";
                string evidence = m.Manual ? "人工指定，限本段本機初譯" : $"核准第 {m.Revision} 版";
                text.AppendLine($"　{m.Term.Source} → {m.Term.Target}　{evidence}{where}");
                text.AppendLine("　出處　" + string.Join("、", m.Locations.Select(p => $"{p.Edition} 第 {p.Volume} 卷第 {p.Paragraph} 段")));
            }
        }
        Terms(result.Grouped > 1 ? $"整個區塊（{result.Grouped} 段）" : "本段", result.Items);
        if (result.Grouped > 1) Terms("只選本段", result.ParagraphItems);
        if (result.Message.Length > 0) text.AppendLine(result.Message);
        if (result.Exceptions.Count > 0 || result.Near.Length > 0)
        {
            text.AppendLine().AppendLine("例外與不適用原因");
            foreach (var reason in result.Exceptions) text.AppendLine($"{reason.Key}（{reason.Value}）");
            foreach (var hint in result.Near)
                text.AppendLine($"{hint.Current} 接近「{hint.Previous}」，僅供核對，未套用「{hint.Target}」。");
        }
        if (result.Examples.Length > 0)
        {
            text.AppendLine().AppendLine("整個區塊可附的唯讀引句（結構化初譯）");
            foreach (var example in result.Examples)
            {
                if (!string.IsNullOrEmpty(example.SourceQuote)) text.AppendLine(example.SourceQuote);
                text.AppendLine(example.TargetQuote);
            }
        }
        return text.ToString().TrimEnd();
    }

    private bool resetting;
    private async Task Inspect(Hit hit, bool reset = false)
    {
        ClearReport();
        if (reset)
        {
            language = null;
            resetting = true;
            LookupRemote.IsChecked = false;
            resetting = false;
        }
        Controls.IsEnabled = true;
        Position.ToolTip = Position.Text = $"{hit.Heading}　／　第 {hit.Order} 段";
        LookupStatus.Text = "正在核對核准版本、適用位置與來源授權…";
        var result = await Read<Report>(new { action = "preview", hit.Chapter, hit.Paragraph, hit.Unit,
            language, remote = LookupRemote.IsChecked == true });
        if (result == null) return;
        var state = result.Protection switch
        {
            "finalized" => "人工定案", "stale" => "定案待核", "locked" => "已鎖定",
            "draft" => "另有未保存編輯", _ => result.Partial ? "局部已存" : ""
        };
        LookupDetails.Text = $"原文　{result.Source.TrimEnd()}\n現稿　{result.Target?.TrimEnd() ?? "尚無已保存的對照稿"}　{state}";
        LookupDetails.ScrollToHome();
        var mode = result.Simulated ? $"模擬{ LanguageName(result.Language) }" : "跟隨來源";
        LookupLanguage.Text = $"來源 {LanguageName(result.SourceLanguage)}（{result.Basis}） · {mode} · {(result.Remote ? "模擬外送" : "本機")}";
        LookupReport.Text = Describe(result);
        sourceText = result.Source;
        ShowChinese.Visibility = !result.Remote && !result.Simulated && result.SourceLanguage == "ja" &&
            !result.Message.Contains("單書") ? Visibility.Visible : Visibility.Collapsed;
        LookupReport.ScrollToHome();
        LookupStatus.Text = "引用預覽不改稿、不變更設定，也不派送。實際使用以請求回執為準。";
        LookupJump.IsEnabled = true;
    }

    private async void ChooseHit(object sender, SelectionChangedEventArgs e)
    {
        if (!replacing && LookupHits.SelectedItem is Hit hit) await Inspect(hit, true);
    }
    private async void ChangeLanguage(object sender, RoutedEventArgs e)
    {
        language = sender == LookupJapanese ? "ja" : sender == LookupSimplified ? "zh-Hans" : null;
        if (LookupHits.SelectedItem is Hit hit) await Inspect(hit, sender == LookupRestore);
    }
    private async void RefreshClick(object sender, RoutedEventArgs e)
    {
        if (LookupHits.SelectedItem is Hit hit) await Inspect(hit);
    }
    private void RemoteClick(object sender, RoutedEventArgs e) { if (!resetting) RefreshClick(sender, e); }
    private async void ChooseVolume(object sender, SelectionChangedEventArgs e)
    {
        if (!replacing && LookupVolume.SelectedValue is string) await Search(0);
    }
    private async void SearchClick(object sender, RoutedEventArgs e) => await Search(0);
    private async void PageChange(object sender, RoutedEventArgs e)
    {
        if (page != null)
            await Search(Math.Max(0, page.Offset + (sender == LookupNext ? page.PageSize : -page.PageSize)), paging: true);
    }
    private void Jump(object sender, RoutedEventArgs e)
    {
        if (LookupJump.IsEnabled && LookupHits.SelectedItem is Hit hit)
        {
            Destination = (hit.Chapter, hit.Paragraph, hit.Unit);
            Close();
        }
    }
    private void Dismiss(object sender, RoutedEventArgs e) => Close();
    private async void QueryKeys(object sender, KeyEventArgs e)
    {
        if (e.Key == Key.Enter) { e.Handled = true; await Search(0); }
    }
    private void WindowKeys(object sender, KeyEventArgs e)
    {
        if (e.Key == Key.Escape) { e.Handled = true; Close(); }
        if (e.Key == Key.F && Keyboard.Modifiers == ModifierKeys.Control)
        {
            e.Handled = true;
            LookupQuery.Focus();
            LookupQuery.SelectAll();
        }
    }
}
