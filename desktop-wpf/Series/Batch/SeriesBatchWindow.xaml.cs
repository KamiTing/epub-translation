using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.ComponentModel;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using Microsoft.Win32;

namespace Workshop.Desktop;

internal sealed partial class SeriesBatchWindow : Window
{
    private const string Batches = "/imports/batches";
    private const string Series = "/library/series";
    private static readonly string[] EncodingKeys = ["auto", "utf-8", "utf-16", "big5", "gb18030", "cp932"];
    private readonly CoreHost host;
    private readonly ObservableCollection<Row> rows = [];
    private readonly List<Row> existing = [];
    private readonly List<Destination> destinations = [new("new", "新建系列")];
    private string batch = "", target = "new", title = "", draftTitle = "";
    private bool busy, scanning, stopping, leave, ready, updating, uncertain, committing;
    private enum Page { Pick, Arrange, Preview, Done }
    private Page page;
    private string BatchRoute => $"{Batches}/{batch}";
    private string Catalog => $"{Series}/{target}/sources";
    private Destination Choice => (Destination)BatchSeries.SelectedItem;
    private sealed record Destination(string Id, string Title)
    {
        public override string ToString() => Id == "new" ? "＋ 新建系列" : $"{Title}　·　{Id[..6]}";
    }

    internal bool Changed { get; private set; }
    internal string? PublishedSeriesId { get; private set; }

    internal SeriesBatchWindow(CoreHost host, string? seriesId, string? seriesTitle)
    {
        this.host = host;
        InitializeComponent();
        Width = Math.Min(Width, SystemParameters.WorkArea.Width);
        Height = Math.Min(Height, SystemParameters.WorkArea.Height);
        BatchRows.ItemsSource = rows;
        BatchEncoding.ItemsSource = new[] { "自動辨識", "UTF-8", "UTF-16（需 BOM）", "Big5", "GB18030", "CP932（日文）" };
        BatchEncoding.SelectedIndex = 0;
        BatchRole.ItemsSource = RoleLabels;
        BatchLanguage.ItemsSource = LanguageLabels;
        BatchKind.ItemsSource = new[] { "本篇", "短篇" };
        Controls();
        Loaded += async (_, _) => await Run(async () =>
        {
            Status("正在讀取系列清單…");
            var list = await Call(Series);
            foreach (var item in list.EnumerateArray())
                destinations.Add(new(Id(item), Text(item, "title")));
            BatchSeries.ItemsSource = destinations;
            var match = destinations.Find(d => d.Id == seriesId);
            BatchSeries.SelectedItem = match ?? destinations[0];
            ready = true;
            if (!string.IsNullOrEmpty(seriesId) && seriesId != "new" && match == null)
                Status($"找不到「{seriesTitle}」，請重新選擇目的系列。", true);
            else Status("選擇系列與本機檔案，掃描後再指定每卷的用途。");
        });
    }

    private static Visibility Show(bool flag) => flag ? Visibility.Visible : Visibility.Collapsed;

    private void Controls()
    {
        Step.Text = page switch
        {
            Page.Pick => "01　選擇系列與檔案",
            Page.Arrange => "02　核對卷次與用途　／　" + title,
            Page.Preview => "03　確認影響　／　" + title,
            _ => "整理紀錄　／　" + title
        };
        Setup.Visibility = BatchScan.Visibility = Show(page == Page.Pick);
        Edit.Visibility = BatchPreview.Visibility = Show(page == Page.Arrange);
        Review.Visibility = Show(page is Page.Preview or Page.Done);
        BatchSave.Visibility = Show(page == Page.Preview);
        BatchBack.Visibility = Show(page is Page.Arrange or Page.Preview);
        BatchBack.Content = page == Page.Arrange ? "重新選檔" : "返回調整";
        Pages.IsEnabled = !busy;
        BatchBack.IsEnabled = BatchScan.IsEnabled = BatchPreview.IsEnabled = BatchSave.IsEnabled = !busy && ready && !uncertain;
        BatchCancel.Content = scanning ? "停止掃描" : page == Page.Done || uncertain ? "關閉" : "取消";
        BatchCancel.IsEnabled = !busy || (scanning && !stopping);
    }

    private void Status(string message, bool warning = false)
    {
        BatchStatus.Text = message;
        BatchStatus.Foreground = (System.Windows.Media.Brush)FindResource(warning ? "Gold" : "Muted");
    }

    private static string Text(JsonElement value, string key) =>
        value.TryGetProperty(key, out var f) && f.ValueKind == JsonValueKind.String ? f.GetString()! : "";
    private static bool Flag(JsonElement value, string key) =>
        value.TryGetProperty(key, out var f) && f.ValueKind == JsonValueKind.True;
    private static string Id(JsonElement value, string key = "id") =>
        Text(value, key) is string id && Regex.IsMatch(id, @"\A[0-9a-f]{32}\z") ? id : throw new JsonException();

    private async Task<JsonElement> Call(string path, object? data = null)
    {
        using var timeout = new CancellationTokenSource(TimeSpan.FromMinutes(2));
        return await host.CallAsync(data == null ? "GET" : "POST", path, data, timeout.Token);
    }

    private static string Reason(Exception ex) => ex switch
    {
        CoreHostException or InvalidOperationException => ex.Message,
        IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException => "請檢查檔案路徑和讀取權限。",
        _ => "未收到完整資料，請先核對書庫狀態。"
    };

    private async Task Run(Func<Task> work)
    {
        if (busy) return;
        busy = true;
        Controls();
        try { await work(); }
        catch (Exception ex)
        {
            if (committing) ReportFailure(ex);
            else Status(Reason(ex) + (uncertain ? " 請先回書庫核對，勿重複送出。" : ""), true);
        }
        finally
        {
            busy = scanning = stopping = committing = false;
            Controls();
        }
    }

    private void SeriesSelected(object sender, SelectionChangedEventArgs e)
    {
        if (BatchSeries.SelectedIndex < 0) return;
        if (e.RemovedItems.Count > 0 && e.RemovedItems[0] is Destination { Id: "new" })
            draftTitle = BatchTitle.Text;
        BatchTitle.IsReadOnly = Choice.Id != "new";
        BatchTitle.Text = BatchTitle.IsReadOnly ? Choice.Title : draftTitle;
    }

    private void Browse(object sender, RoutedEventArgs e)
    {
        var picker = new OpenFileDialog
        {
            Title = "加入本機書籍", Filter = "電子書與文字檔|*.epub;*.txt|EPUB|*.epub|文字檔|*.txt",
            CheckFileExists = true, Multiselect = true, DereferenceLinks = false, AddToRecent = false
        };
        if (picker.ShowDialog(this) != true) return;
        BatchPaths.Text = string.Join(Environment.NewLine, Inputs().Concat(picker.FileNames).Distinct(StringComparer.OrdinalIgnoreCase));
    }

    private IEnumerable<string> Inputs() =>
        BatchPaths.Text.Split(['\r','\n'], StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries)
            .Select(p => p.Trim('"'));

    private async void Scan(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        if (!ready || uncertain || page != Page.Pick) return;
        title = BatchTitle.Text.Trim();
        target = Choice.Id;
        if (title.Length == 0) { Status("請先輸入新系列名稱。", true); return; }
        var inputs = Inputs().ToList();
        if (inputs.Count is < 1 or > 128) { Status("請選擇 1 至 128 份檔案。", true); return; }
        var paths = inputs.Select(ImportWindow.ValidatePath).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
        if (batch != "") await Discard();
        existing.Clear();
        if (target != "new") ReadExisting(await Call(Catalog));
        scanning = true;
        Controls();
        Status("正在建立本機掃描副本…");
        var encoding = EncodingKeys[BatchEncoding.SelectedIndex];
        uncertain = true;
        JsonElement state;
        try { state = await Call(Batches, new { paths, encoding }); }
        catch (CoreRefusal) { uncertain = false; throw; }
        batch = Id(state);
        uncertain = false;
        while (!stopping && Text(state, "stage") == "scanning")
        {
            var count = state.GetProperty("entries").EnumerateArray().Count(x => Text(x, "stage") is "failed" or "ready");
            Status($"掃描中　{count}／{paths.Length} 份已完成");
            await Task.Delay(300);
            if (!stopping) state = await Call(BatchRoute);
        }
        if (!stopping)
        {
            if (Id(state) != batch || Text(state, "stage") != "ready") throw new JsonException();
            rows.Clear();
            foreach (var entry in state.GetProperty("entries").EnumerateArray())
            {
                if (stopping) break;
                Status("正在讀取章節範圍　" + Text(entry, "filename"));
                await AddRanges(entry);
            }
        }
        if (stopping)
        {
            await Discard();
            Status("已取消掃描。可更換檔案或編碼後再掃描。");
            return;
        }
        if (rows.Count == 0) throw new JsonException();
        page = Page.Arrange;
        BatchRows.SelectedIndex = 0;
        int failed = rows.Count(r => r.Error != "");
        Status(failed > 0 ? $"已排除 {failed} 個無法使用的範圍。可點選查看原因，或重新選檔調整編碼。" :
            "逐列核對用途與語言。上移、下移可調整處理順序，按「依序編卷」才會重編卷號。", failed > 0);
    });

    private async Task Discard()
    {
        if (batch == "") return;
        Status("正在清除本批尚未保存的暫存副本…");
        var state = await Call(BatchRoute + "/cancel", new { });
        while (Text(state, "stage") == "cancelling")
        {
            await Task.Delay(250);
            state = await Call(BatchRoute);
        }
        if (Id(state) != batch || Text(state, "stage") != "cancelled") throw new JsonException();
        batch = "";
        rows.Clear();
    }

    private bool Confirm(string message) => MessageBox.Show(this, message, "批次整理",
        MessageBoxButton.YesNo, MessageBoxImage.Question, MessageBoxResult.No) == MessageBoxResult.Yes;

    private async void Back(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        if (page == Page.Preview)
        {
            page = Page.Arrange;
            Status("調整後請重新預覽。");
        }
        else if (page == Page.Arrange && Confirm("捨棄本批設定與掃描副本，返回選檔？原檔會保留。"))
        {
            await Discard();
            page = Page.Pick;
            Status("可修改檔案清單與 TXT 編碼。");
        }
    });

    private void Shortcut(object sender, KeyEventArgs e)
    {
        if (e.Key != Key.Escape || e.OriginalSource is ComboBox { IsDropDownOpen: true }) return;
        e.Handled = true;
        Close();
    }

    private void Cancel(object sender, RoutedEventArgs e) => Close();

    private void GuardClose(object? sender, CancelEventArgs e)
    {
        if (leave) return;
        e.Cancel = true;
        if (busy)
        {
            if (scanning && !stopping)
            {
                stopping = true;
                Controls();
                Status("正在停止掃描，請稍候…");
            }
            return;
        }
        if (page == Page.Done || uncertain || batch == "") { e.Cancel = false; return; }
        if (!Confirm("捨棄本批尚未保存的設定與暫存副本？原檔會保留。")) return;
        Dispatcher.InvokeAsync(async () => await Run(async () =>
        {
            try { await Discard(); }
            catch (Exception ex)
            {
                if (!Confirm(Reason(ex) + " 尚未確認已清除暫存，仍要關閉？")) return;
            }
            leave = true;
            Close();
        }));
    }
}
