using System;
using System.ComponentModel;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using J = System.Text.Json.JsonElement;

namespace Workshop.Desktop;

internal sealed partial class SeriesSourcesWindow : Window
{
    private sealed record Area(string Id, string Role, string Language, string Kind, int Volume, string First,
        string Last, string FirstTitle, string LastTitle, int Chapters, bool Read, bool Trusted, bool Cite, bool Send)
    {
        internal bool Text => Role is "original" or "reference";
        internal string Span { get; set; } = First == Last ? FirstTitle : FirstTitle + " ～ " + LastTitle;
        internal string Grants => string.Join("、", new[] { Read ? "本機讀取" : "", Trusted ? "信任來源" : "",
            Cite ? "允許引用" : "", Send ? "允許外送" : "" }.Where(x => x != "").DefaultIfEmpty("未授權")) +
            (Send ? "" : "　·　禁止外送");
        internal object Settings => new { role = Role, language = Language, kind = Kind, volume = Volume,
            first = First, last = Last, read = Read, trusted = Trusted, cite = Cite, send = Send };
        public override string ToString()
        {
            string role = Role switch { "original" => "日文原稿", "reference" => "中文對照本",
                "body" => "翻譯正文", "images" => "圖片來源", _ => "其他" };
            string language = Language switch { "ja" => "日文", "zh-Hans" => "簡中", "zh-Hant" => "繁中",
                "mixed" => "混合語言", _ => "待核對" };
            return $"{(Kind == "main" ? "本篇" : "短篇")} {Volume}　·　{role}　·　{language}　·　{Chapters} 節　{Span}";
        }
    }
    private sealed record FileEntry(string Source, string Filename, string Edition, int Revision, bool Enabled,
        Area[] Areas, J[] History)
    {
        public override string ToString() =>
            $"{(Enabled ? "已啟用" : "已停用")}　{Filename}　·　{Edition}　·　修訂 {Revision}　·　{Source[..8]}";
    }
    private sealed record Pair(string Id, int Revision, string Description)
    {
        public override string ToString() => Description;
    }
    private static readonly JsonSerializerOptions Format = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        RespectRequiredConstructorParameters = true,
        RespectNullableAnnotations = true
    };
    private readonly CoreHost host;
    private readonly string series;
    private string Route => $"/library/series/{series}/sources";
    private FileEntry[] files = [];
    private SeriesChapters chapterLabels = new();
    private J[] rules = [];
    private bool busy;
    private FileEntry? Current => SourceFiles.SelectedItem as FileEntry;
    private Area? Selected => SourceRanges.SelectedItem as Area;
    private Area? Draft => Selected is { } area ? area with { Read = SourceRead.IsChecked == true,
        Trusted = SourceTrust.IsChecked == true, Cite = SourceCite.IsChecked == true, Send = SourceSend.IsChecked == true } : null;
    private bool Dirty => Selected != Draft;

    internal SeriesSourcesWindow(CoreHost host, string series, string title)
    {
        this.host = host;
        this.series = series;
        InitializeComponent();
        SourceSeries.Text = title;
    }

    private bool Confirm(string title, string body) => MessageBox.Show(this, body, title,
        MessageBoxButton.YesNo, MessageBoxImage.Question, MessageBoxResult.No) == MessageBoxResult.Yes;

    private void BeforeClose(object? sender, CancelEventArgs e)
    {
        e.Cancel = busy || (Dirty && !Confirm("取消調整", "捨棄這個範圍尚未儲存的權限變更？"));
    }

    private static string Key(J value, string name) => value.TryGetProperty(name, out var field) ? field.ToString() : "";
    private static bool Includes(J rule, FileEntry file, Area? area = null) =>
        new[] { rule.GetProperty("origin"), rule.GetProperty("target") }.Any(side =>
            Key(side, "source") == file.Source && (area == null || Key(side, "area") == area.Id));

    private string Side(J side)
    {
        string first = Key(side, "first"), last = Key(side, "last");
        string span = chapterLabels.Section(side, first, Key(side, "first_title")) +
            (first == last ? "" : " ～ " + chapterLabels.Section(side, last, Key(side, "last_title")));
        if (side.TryGetProperty("book", out var book)) return $"工作稿 {book.GetString()![..8]}　{span}";
        var file = files.Single(f => f.Source == Key(side, "source"));
        var area = file.Areas.Single(a => a.Id == Key(side, "area"));
        return $"{file.Filename} · {file.Edition} · {(area.Kind == "main" ? "本篇" : "短篇")} {area.Volume}　{span}";
    }

    private void SelectSource(object sender, SelectionChangedEventArgs e)
    {
        if (Current is not { } file) return;
        int pairs = rules.Count(r => Key(r, "kind") == "pair" && Includes(r, file));
        SourceState.Text = $"{file}\n{file.Areas.Length} 個範圍　·　{file.Areas.Count(a => a.Read)} 個允許本機讀取　·　{pairs} 組有效配對";
        ToggleSource.Content = file.Enabled ? "停用整份來源" : "重新啟用";
        SourceImpact.Text = file.Enabled
            ? "停用會清除所有範圍的權限。變更任一範圍也會更新整份來源修訂，原有配對、揭露設定和引用核准將失效。"
            : "本檔已停用。重新啟用後須逐一授權，原有配對與核准不會恢復。";
        SourceHistory.Text = "來源修訂紀錄　" + string.Join("　←　", file.History.Select(h =>
            $"第 {Key(h, "revision")} 版 {(h.GetProperty("enabled").GetInt32() == 1 ? "啟用" : "停用")}"));
        // A disabled file and a re-enabled file have identical grant-free
        // ranges. Drop the old selection first so WPF refreshes the editor
        // and the valid pairs even when the selected Area compares equal.
        SourceRanges.SelectedIndex = -1;
        SourceRanges.ItemsSource = file.Areas;
        SourceRanges.SelectedIndex = 0;
    }

    private void SelectRange(object sender, SelectionChangedEventArgs e)
    {
        if (Current is not { } file || Selected is not { } area) return;
        SourceScope.Text = area.ToString();
        SourceGrants.Text = area.Text ? "已保存　" + area.Grants : "不適用參考文字授權";
        GrantEditor.Visibility = file.Enabled && area.Text ? Visibility.Visible : Visibility.Collapsed;
        SourcePairs.ItemsSource = rules.Where(r => Key(r, "kind") == "pair" && Includes(r, file, area))
            .Select(r => new Pair(Key(r, "id"), r.GetProperty("revision").GetInt32(),
                $"{Side(r.GetProperty("origin"))} ↔ {Side(r.GetProperty("target"))}")).ToArray();
        SourcePairPanel.Visibility = SourcePairs.Items.Count > 0 ? Visibility.Visible : Visibility.Collapsed;
        SourcePairs.SelectedIndex = 0;
        Undo(sender, e);
    }

    private void SelectPair(object sender, SelectionChangedEventArgs e) => PairScope.Text = SourcePairs.SelectedItem?.ToString() ?? "";

    private void Undo(object sender, RoutedEventArgs e)
    {
        if (Selected is not { } area) return;
        SourceRead.IsChecked = area.Read;
        SourceTrust.IsChecked = area.Trusted;
        SourceCite.IsChecked = area.Cite;
        SourceSend.IsChecked = area.Send;
        Edit(sender, e);
    }

    private void Edit(object sender, RoutedEventArgs e)
    {
        if (SourceSave == null) return;
        bool changed = Dirty;
        SourceFiles.IsEnabled = SourceRanges.IsEnabled = ToggleSource.IsEnabled = SourcePairPanel.IsEnabled = !changed;
        SourceRefresh.IsEnabled = !busy && !changed;
        SourceSave.IsEnabled = SourceUndo.IsEnabled = changed;
        SourceSave.Opacity = SourceUndo.Opacity = changed ? 1 : .45;
        GrantLimit.Text = changed ? $"尚未保存　{Draft!.Grants}。請確認或取消調整後再切換範圍。" : "";
    }

    private async void Toggle(object sender, RoutedEventArgs e)
    {
        if (busy || Dirty || Current is not { } file) return;
        bool enabled = !file.Enabled;
        string warning = enabled
            ? "重新啟用後，所有文字權限仍會關閉。須另選範圍授權，舊配對與核准不會恢復。"
            : "將清除整份來源的讀取、信任、引用和外送權限，停止後續提取、引用與外送。配對和揭露設定一併失效。\n原檔、既有稿、定案、成品和歷史回執都會保留。";
        if (!Confirm(ToggleSource.Content.ToString()!, $"{file}\n共 {file.Areas.Length} 個範圍。\n{warning}\n確定繼續？")) return;
        var areas = file.Areas.Select(a => a with { Read = false, Trusted = false, Cite = false, Send = false }).ToArray();
        await Update("enabled", new { source = file.Source, revision = file.Revision, enabled },
            file with { Revision = file.Revision + 1, Enabled = enabled, Areas = areas },
            enabled ? "已重新啟用，所有文字權限仍關閉。請選取需要的範圍重新授權。" : "已停用整份來源，所有權限已撤回。");
    }

    private async void Save(object sender, RoutedEventArgs e)
    {
        if (busy || !Dirty || Current is not { Enabled: true } file || Draft is not { Text: true } draft) return;
        if (!Confirm("確認範圍與權限", $"{file}\n{draft}\n原有　{Selected!.Grants}\n改為　{draft.Grants}\n\n" +
            "只改這個範圍。其他範圍的權限保留，但整份來源修訂會更新，舊配對和核准將失效。\n" +
            (draft.Send ? "允許將核准的引用內容交給遠端模型。\n" : "") + "確定保存？")) return;
        var areas = file.Areas.Select(a => a.Id == draft.Id ? draft : a).ToArray();
        await Update("edit", new { source = file.Source, revision = file.Revision, edition = file.Edition,
            areas = areas.Select(a => a.Settings).ToArray() }, file with { Revision = file.Revision + 1, Areas = areas },
            "已保存所選範圍的權限。需要引用時請重新核對配對與稱呼。");
    }

    private async void Withdraw(object sender, RoutedEventArgs e)
    {
        if (busy || Dirty || Current is not { } file || SourcePairs.SelectedItem is not Pair pair) return;
        if (!Confirm("撤回配對", $"{pair}\n確定撤回這組配對？依賴此配對的提取與引用將停止。兩側的單語讀取權限、其他配對和歷史回執都會保留。")) return;
        await Update("withdraw", new { id = pair.Id, revision = pair.Revision }, file,
            "已撤回這組配對，兩側的來源權限不變。", pair);
    }

    private async void Reload(object sender, RoutedEventArgs e) => await Update();

    // Never replay an ambiguous write. Check the receipt and then read back
    // every scope, including unrelated grants that the edit must preserve.
    private async Task Update(string? action = null, object? data = null, FileEntry? expected = null,
        string message = "選取來源與範圍。停用或調整權限不會啟動模型。", Pair? withdrawn = null)
    {
        if (busy) return;
        busy = true;
        SourceBody.IsEnabled = SourceRefresh.IsEnabled = SourceClose.IsEnabled = false;
        string? source = Current?.Source, area = Selected?.Id;
        SourceNotice.Text = "正在核對來源與權限…";
        using var timeout = new CancellationTokenSource(TimeSpan.FromMinutes(2));
        try
        {
            if (expected != null)
            {
                var ack = await host.CallAsync("POST", Route, new { action, data, request_key = Guid.NewGuid().ToString("N") }, timeout.Token);
                if (Key(ack, "series") != series ||
                    Key(ack, withdrawn == null ? "source" : "id") != (withdrawn?.Id ?? expected.Source) ||
                    ack.GetProperty("revision").GetInt32() != (withdrawn == null ? expected.Revision : withdrawn.Revision + 1))
                    throw new JsonException();
            }
            var catalog = await host.CallAsync("GET", Route, null, timeout.Token);
            if (Key(catalog, "series") != series) throw new JsonException();
            files = catalog.GetProperty("sources").Deserialize<FileEntry[]>(Format) ?? throw new JsonException();
            chapterLabels = SeriesChapters.From(catalog);
            foreach (var file in files)
                foreach (var range in file.Areas)
                    range.Span = chapterLabels.SourceRange(file.Source, range.First, range.Last);
            rules = catalog.GetProperty("rules").EnumerateArray().Where(r => r.GetProperty("valid").GetBoolean()).ToArray();
            var current = source == null ? files.First() : files.Single(f => f.Source == source);
            if (expected != null && (current.Revision != expected.Revision || current.Enabled != expected.Enabled ||
                current.Edition != expected.Edition || !current.Areas.SequenceEqual(expected.Areas) ||
                withdrawn != null && rules.Any(r => Key(r, "id") == withdrawn.Id))) throw new JsonException();
            SourceFiles.SelectedIndex = -1;
            SourceFiles.ItemsSource = files;
            SourceFiles.SelectedItem = current;
            SourceRanges.SelectedItem = current.Areas.FirstOrDefault(a => a.Id == area) ?? current.Areas.First();
            SourceBody.IsEnabled = true;
            SourceNotice.Text = message;
        }
        catch (CoreRefusal ex) { SourceNotice.Text = ex.Message + " 請重新整理後核對。"; }
        catch (Exception)
        {
            SourceNotice.Text = action == null ? "無法讀取來源，請重新整理。"
                : "未能確認最新保存結果，未重送。請重新整理並核對來源修訂及權限。";
        }
        finally
        {
            busy = false;
            SourceRefresh.IsEnabled = SourceClose.IsEnabled = true;
        }
    }
}
