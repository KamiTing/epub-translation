using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using J = System.Text.Json.JsonElement;

namespace Workshop.Desktop;

internal sealed partial class SeriesEvidenceWindow : Window
{
    private readonly CoreHost host;
    private readonly string path, series;
    private readonly ModelSettings settings;
    private readonly CancellationTokenSource lifetime = new();
    private bool busy, writing, uncertain;
    private J catalog;
    private SeriesChapters chapterLabels = new();
    internal bool Changed { get; private set; }

    internal SeriesEvidenceWindow(CoreHost host, string seriesId, string title, ModelSettings settings)
    {
        this.host = host;
        this.settings = settings;
        series = seriesId;
        path = $"/library/series/{seriesId}/sources";
        InitializeComponent();
        Heading.Text = "系列證據與稱呼　·　" + title;
        StateFilter.ItemsSource = new[] { "all", "candidate", "approved", "rejected", "withdrawn", "inactive" }
            .Select(k => new Choice(k, Status(k))).ToArray();
        StateFilter.SelectedIndex = 0;
        Closed += (_, _) => lifetime.Cancel();
    }

    private sealed record Choice(string Id, string Caption, J Data = default)
    {
        public string MainText { get; init; } = Caption;
        public string Hint { get; init; } = "";
        public TextBlock Tip => ChapterHeading.Tip(Caption);
        public override string ToString() => Caption;
    }

    private Choice ChapterChoice(J owner, J section, string prefix = "", string suffix = "")
    {
        string id = S(section, "id");
        var (labels, index) = chapterLabels.Locate(owner, id);
        if (labels == ChapterLabels.Empty || labels.Title(index) != ChapterLabels.Normalize(S(section, "title")))
            throw new InvalidOperationException("章節目錄已變更，請重新整理後再核對。");
        return new Choice(id, prefix + labels.Get(index) + suffix, section)
        {
            MainText = prefix + labels.Title(index) + suffix,
            Hint = labels.PositionHint(index)
        };
    }

    private static Choice Pick(Selector box) => box.SelectedItem as Choice
        ?? throw new InvalidOperationException("請先選擇項目。");
    private static void Fill(Selector box, IEnumerable<Choice> items, string? selected = null)
    {
        var list = items.ToArray();
        box.ItemsSource = list;
        box.SelectedItem = list.FirstOrDefault(x => x.Id == selected) ?? list.FirstOrDefault();
    }
    private static J Field(J j, string key) => j.ValueKind == JsonValueKind.Object && j.TryGetProperty(key, out var p) ? p : default;
    private static string S(J j, string key) => Field(j, key).ToString();
    private static bool Yes(J j, string key) => Field(j, key).ValueKind == JsonValueKind.True;
    private static int N(J j, string key) => Field(j, key) is { ValueKind: JsonValueKind.Number } n ? n.GetInt32() : 0;
    private static J[] A(J j, string key) => Field(j, key) is { ValueKind: JsonValueKind.Array } a ? a.EnumerateArray().ToArray() : [];
    private static string[] Strings(J j, string key) => A(j, key).Select(t => t.GetString()!).ToArray();
    private static object Pin(J j) => new { id = j.GetProperty("id").GetString(), revision = j.GetProperty("revision").GetInt32() };
    private static Visibility Show(bool on) => on ? Visibility.Visible : Visibility.Collapsed;
    private static string Status(string state) => state switch
    {
        "candidate" => "待核准", "approved" => "已核准", "withdrawn" => "已撤回", "all" => "全部",
        "inactive" => "已失效", "rejected" => "已駁回", "confirmed" => "已確認", "skipped" => "已略過",
        "pending" => "待核對", "unknown" => "結果不明", "sent" => "已派送", "running" => "處理中",
        "queued" => "排隊中", "completed" => "已完成", "cancelled" => "已取消", "failed" => "失敗",
        "ready" => "待提取", "limit" => "已達上限", "blocked" => "受阻", _ => state
    };
    private static string SourceLanguage(string lang) => lang switch
    {
        "ja" => "日文", "zh-Hans" => "簡中", "zh-Hant" => "繁中", "mixed" => "混合", _ => "未指定"
    };
    private static string Position(J page) => $"{N(page, "offset") + (N(page, "total") > 0 ? 1 : 0)}–{N(page, "offset") + A(page, "items").Length} / {N(page, "total")}";
    private bool Confirm(string label, string body) =>
        MessageBox.Show(this, body, label, MessageBoxButton.YesNo, MessageBoxImage.Question, MessageBoxResult.No) == MessageBoxResult.Yes;

    private async Task<J> Read(string suffix, object? body)
    {
        var json = await host.CallAsync(body == null ? "GET" : "POST", path + suffix, body, lifetime.Token);
        lifetime.Token.ThrowIfCancellationRequested();
        return json;
    }
    private Task<J> Reference(string name, object data) => Read("/reference/" + name, data);

    // Never replay a mutation after a transport failure. Browsing and checking runs remain available.
    private async Task<J> Write(string suffix, object request)
    {
        if (uncertain) throw new InvalidOperationException("有未查明的操作，請先查閱紀錄並重新開啟視窗。");
        writing = true;
        try
        {
            var saved = await Read(suffix, request);
            if (suffix == "" && S(saved, "series") != series || string.IsNullOrEmpty(S(saved, "id")))
                throw new JsonException();
            Changed = true;
            return saved;
        }
        catch (CoreRefusal) { throw; }
        catch
        {
            uncertain = Changed = true;
            throw new InvalidOperationException("操作結果不明，未重送。請先重新整理並查核紀錄，本視窗已停止寫入。");
        }
        finally { writing = false; }
    }
    private Task<J> Save(string action, object data) => Write("", new { action, data, request_key = Guid.NewGuid().ToString("N") });

    private async Task Run(Func<Task> work)
    {
        if (busy || lifetime.IsCancellationRequested) return;
        busy = true;
        Refresh.IsEnabled = false;
        // Descendants inherit this temporary disabled state. Use the actual
        // selection and verified response data for all decisions inside work.
        Pages.IsEnabled = false;
        Notice.Text = "正在核對系列資料…";
        try
        {
            await work();
            if (Notice.Text == "正在核對系列資料…") Notice.Text = "";
        }
        catch (OperationCanceledException) when (lifetime.IsCancellationRequested) { }
        catch (Exception ex)
        {
            Notice.Text = ex is InvalidOperationException ? ex.Message : "無法讀取系列資料，請重新整理，先查核紀錄再操作。";
        }
        finally
        {
            Refresh.IsEnabled = Pages.IsEnabled = true;
            busy = false;
        }
    }
    private void BeforeClose(object? sender, CancelEventArgs e)
    {
        if (writing) { e.Cancel = true; Notice.Text = "正在等候提交結果。"; }
    }
    private void Return(object sender, RoutedEventArgs e) => Close();
    private void Keys(object sender, KeyEventArgs e)
    {
        if (e.Key == Key.Escape && !e.Handled) Close();
    }
    private async void Start(object sender, RoutedEventArgs e) => await Run(LoadAll);
    private async void Reload(object sender, RoutedEventArgs e) => await Run(LoadAll);
    private async Task LoadAll()
    {
        await Catalog();
        if (RunTab.IsSelected) await LoadRuns();
        else if (ClaimTab.IsSelected) await LoadClaims(0);
        else Notice.Text = Pairs.Items.Count == 0 ? "請先在批次整理建立配對，或到「提取知識」選擇已授權的單語來源。" : "讀取配對後，請核對左右兩側的章節與段落。";
    }
    private async void PageChanged(object sender, SelectionChangedEventArgs e)
    {
        if (e.Source != Pages || !IsLoaded || busy) return;
        Notice.Text = "";
        if (RunTab.IsSelected) await Run(() => LoadRuns());
        if (ClaimTab.IsSelected) await Run(() => LoadClaims(0));
    }
    private string SourceName(J reference)
    {
        if (S(reference, "book") != "") return WorkName(S(reference, "book"));
        var source = A(catalog, "sources").FirstOrDefault(x => S(x, "source") == S(reference, "source"));
        var area = A(source, "areas").FirstOrDefault(x => S(x, "id") == S(reference, "area"));
        return $"{S(source, "edition")} · 卷{S(area, "volume")} {SourceLanguage(S(area, "language"))} · {S(source, "filename")}";
    }
    private string WorkName(string id)
    {
        var work = A(catalog, "works").FirstOrDefault(x => S(x, "book") == id);
        return $"卷{S(work, "volume")} {S(work, "title")} · {S(work, "edition")}";
    }
    private async Task Catalog(string? scope = null)
    {
        string? pair = (Pairs.SelectedItem as Choice)?.Id;
        catalog = await Read("", null);
        if (S(catalog, "series") != series) throw new JsonException();
        chapterLabels = SeriesChapters.From(catalog);
        var pairs = A(catalog, "rules").Where(x => S(x, "kind") == "pair" && Yes(x, "valid"))
            .Select(x => new Choice(S(x, "id"), $"{SourceName(Field(x, "origin"))} ↔ {SourceName(Field(x, "target"))}", x)).ToArray();
        Fill(Pairs, pairs, pair);
        PairChangedCore();
        Fill(Scopes, AvailableScopes(pairs), scope);
        ScopeChangedCore();
    }
    private IEnumerable<Choice> AvailableScopes(Choice[] pairs)
    {
        foreach (var p in pairs)
        foreach (var d in A(p.Data, "alignments").Where(x => N(x, "confirmed") > 0))
        {
            string left = chapterLabels.Section(Field(p.Data, "origin"), S(d, "left"));
            string right = chapterLabels.Section(Field(p.Data, "target"), S(d, "right"));
            yield return new(S(d, "id"), $"雙語 · {left} ↔ {right} · {N(d, "confirmed")} 組 · {p}",
                JsonSerializer.SerializeToElement(new { alignment = Pin(d) }));
        }
        foreach (var source in A(catalog, "sources").Where(x => Yes(x, "enabled")))
        foreach (var area in A(source, "areas").Where(x => N(x, "available") > 0))
        {
            var sections = A(source, "sections");
            int start = Array.FindIndex(sections, x => S(x, "id") == S(area, "first"));
            int last = Array.FindIndex(sections, x => S(x, "id") == S(area, "last"));
            if (start < 0 || last < start) continue;
            foreach (var s in sections[start..(last+1)].Where(x => !Yes(x, "placeholder") && N(x, "blocks") > 0
                      && S(x, "role") is not ("illustration" or "contents" or "publication")))
            {
                var spec = JsonSerializer.SerializeToElement(new { source = S(source, "source"), revision = N(source, "revision"), area = S(area, "id"), section = S(s, "id") });
                yield return new(S(area, "id") + S(s, "id"), $"單語 · {chapterLabels.Section(source, S(s, "id"))} · {SourceName(spec)}", spec);
            }
        }
    }

    private IEnumerable<(J Meta, string Title)> SourceChapters(J packet)
    {
        var refs = A(packet, "refs");
        return A(packet, "meta").Select((meta, i) => (meta, i < refs.Length
            ? chapterLabels.Section(refs[i], S(refs[i], "section"), S(meta, "chapter"))
            : S(meta, "chapter")));
    }
}
