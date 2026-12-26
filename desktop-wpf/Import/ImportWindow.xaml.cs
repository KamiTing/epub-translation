using System;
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

internal partial class ImportWindow : Window
{
    private readonly CoreHost host;
    private string route = "", entry = "", requestKey = "", discardReason = "";
    private bool text, staged, busy, committing, discard, leave, uncertain, finished;
    private CleanupPlan? cleanup;
    private string Format => text ? "TXT" : "EPUB";
    internal string BookId { get; private set; } = "";

    internal ImportWindow(CoreHost host)
    {
        this.host = host;
        InitializeComponent();
        Width = Math.Min(Width, SystemParameters.WorkArea.Width);
        Height = Math.Min(Height, SystemParameters.WorkArea.Height);
        Loaded += (_, _) => ImportPath.Focus();
    }

    private string SourceLanguage => ImportChinese.IsChecked == true ? "zh-Hans" : "ja";
    private string Input => ImportPath.Text.Trim().Trim('"');
    private static Visibility Show(bool value) => value ? Visibility.Visible : Visibility.Collapsed;

    internal static string ValidatePath(string input)
    {
        if (!Regex.IsMatch(input, @"\A[A-Za-z]:[\\/]") || input.AsSpan(2).Contains(':') || input.Any(char.IsControl))
            throw new InvalidOperationException("請選擇本機磁碟的完整檔案路徑，不支援網址或網路共用。");
        var path = Path.GetFullPath(input);
        var extension = Path.GetExtension(path).ToLowerInvariant();
        if (extension is not (".epub" or ".txt"))
            throw new InvalidOperationException("只支援 EPUB 或 TXT 檔案。");
        var drive = new DriveInfo(path[..3]);
        if (drive.DriveType is not (DriveType.Fixed or DriveType.Removable or DriveType.Ram or DriveType.CDRom))
            throw new InvalidOperationException("不支援網路磁碟，請選擇本機檔案。");
        // Check each parent before touching its children. Junctions and symbolic
        // links can turn an apparently local path into a network request.
        var file = new FileInfo(path);
        var parents = new System.Collections.Generic.Stack<DirectoryInfo>();
        for (var dir = file.Directory; dir != null; dir = dir.Parent) parents.Push(dir);
        foreach (var parent in parents)
            if (parent.LinkTarget != null) throw new InvalidOperationException("請直接選擇本機檔案，不經過連結目錄。");
        if (file.LinkTarget != null || !file.Exists || (file.Attributes & FileAttributes.Offline) != 0)
            throw new InvalidOperationException("請確認檔案已存於本機，可供讀取且不是連結。");
        int limit = extension == ".txt" ? 16 : 128;
        if (file.Length == 0 || file.Length > limit * 1024 * 1024)
            throw new InvalidOperationException($"請選擇非空白且不超過 {limit} MiB 的 {extension[1..].ToUpperInvariant()}。");
        return path;
    }

    private void Browse(object sender, RoutedEventArgs e)
    {
        var picker = new OpenFileDialog
        {
            Title = "選擇本機書籍", Filter = "電子書與文字檔|*.epub;*.txt|EPUB|*.epub|文字檔|*.txt",
            CheckFileExists = true, Multiselect = false, DereferenceLinks = false, AddToRecent = false
        };
        if (picker.ShowDialog(this) == true) ImportPath.Text = picker.FileName;
    }

    private void PathChanged(object sender, TextChangedEventArgs e)
    {
        if (!IsInitialized || busy) return;
        text = Input.EndsWith(".txt", StringComparison.OrdinalIgnoreCase);
        TextFields.Visibility = Show(text);
        EpubFields.Visibility = Show(!text);
        ImportStart.Content = text ? "預覽 TXT" : "匯入 EPUB";
        ImportStatus.Text = "請確認原文語言。匯入不會開始翻譯。";
    }

    private static string Read(JsonElement value, string key) =>
        value.ValueKind == JsonValueKind.Object && value.TryGetProperty(key, out var field)
            && field.ValueKind == JsonValueKind.String ? field.GetString()! : "";

    private static int Count(JsonElement value, string key) =>
        value.TryGetProperty(key, out var field) && field.TryGetInt32(out int number) ? number : 0;

    private static string Id(JsonElement value, string field = "id")
    {
        string id = Read(value, field);
        return Regex.IsMatch(id, @"\A[0-9a-f]{32}\z") ? id : throw new JsonException();
    }

    private static JsonElement OnlyEntry(JsonElement state)
    {
        var entries = state.GetProperty("entries");
        return entries.GetArrayLength() == 1 ? entries[0] : throw new JsonException();
    }

    private async Task<JsonElement> Call(string path, object? body = null)
    {
        using var timeout = new CancellationTokenSource(TimeSpan.FromMinutes(2));
        return await host.CallAsync(body == null ? "GET" : "POST", path, body, timeout.Token);
    }

    private void Controls()
    {
        var hasJob = route != "";
        var preview = Preview.Visibility == Visibility.Visible;
        Setup.IsEnabled = !busy && !hasJob && !uncertain;
        ImportStart.Visibility = Show(!hasJob && !uncertain);
        ImportStart.IsEnabled = !busy;
        ImportCheck.Visibility = Show(hasJob && uncertain && !busy);
        ImportPublish.Visibility = Show(preview && !uncertain && !discard);
        ImportPublish.IsEnabled = !busy;
        ImportSeries.IsEnabled = !busy && requestKey == "";
        ImportCleanup.IsEnabled = !busy && !uncertain && requestKey == "";
        ImportBack.Visibility = Show(preview && !busy && !uncertain && !discard);
        ImportCancel.Content = committing ? "正在儲存" : busy && discard ? "取消中…" : busy ? "取消匯入" : "取消";
        ImportCancel.IsEnabled = !committing && !(busy && discard);
    }

    private async Task Run(Func<Task> work)
    {
        if (busy) return;
        busy = true;
        uncertain = false;
        Controls();
        try { await work(); }
        catch (Exception ex)
        {
            string error = ex is CoreHostException or InvalidOperationException ? ex.Message :
                ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException
                ? "無法開啟原檔，請確認檔案位置與讀取權限。" : "未取得完整匯入結果。";
            ImportStatus.Text = error + (route.Length > 0 ? " 請重新查詢，避免重複匯入。" :
                uncertain ? " 請先回書庫核對，避免重複匯入。" : "");
            uncertain |= route.Length > 0;
            leave = false;
        }
        finally
        {
            busy = committing = false;
            if (!finished) Controls();
        }
    }

    private async void Start(object sender, RoutedEventArgs e)
    {
        if (route.Length > 0 || uncertain) return;
        await Run(async () =>
        {
            var path = ValidatePath(Input);
            text = path.EndsWith(".txt", StringComparison.OrdinalIgnoreCase);
            staged = text || sender == ImportEpubPreview;
            string target = staged ? "/imports/batches" : "/imports";
            object body = staged
                ? new { paths = new[] { path }, encoding = text ? Encodings.Children.OfType<RadioButton>().Single(b => b.IsChecked == true).Tag : "auto" }
                : new { path, language = SourceLanguage, grouping = ImportSource.IsChecked == true ? "source" : "context" };
            ImportStatus.Text = text ? "正在掃描 TXT…" : "正在檢查 EPUB…";
            // A lost response may still mean that the core accepted the file.
            uncertain = true;
            var result = await Call(target, body);
            route = target + "/" + Id(result);
            uncertain = false;
            await Monitor(result);
        });
    }

    private async void Check(object sender, RoutedEventArgs e) =>
        await Run(async () => await Monitor(await Call(route)));

    private async Task Monitor(JsonElement state)
    {
        bool sentCancel = false;
        while (true)
        {
            if (!route.EndsWith("/" + Id(state), StringComparison.Ordinal)) throw new JsonException();
            string stage = Read(state, "stage");
            var item = staged ? OnlyEntry(state) : state;
            switch (stage)
            {
                case "completed" when !staged:
                    Complete(Id(state, "book"));
                    return;
                case "cancelled":
                    if (BookId != "") Complete(BookId);
                    else Reset(discardReason.Length > 0 ? discardReason : "已取消匯入。");
                    return;
                case "failed":
                    Reset("匯入失敗。" + Read(item, "error"));
                    return;
                case "ready" when staged:
                    if (Read(item, "stage") == "published") { Complete(Id(item, "book")); return; }
                    if (Read(item, "stage") == "failed")
                    {
                        discard = true;
                        discardReason = $"無法讀取 {Format}。" + Read(item, "error") + (text ? " 請檢查檔案或改選編碼。" : "");
                    }
                    if (!discard)
                    {
                        if (Read(item, "stage") != "ready") throw new JsonException();
                        await ShowPreview(item);
                        if (!discard) return;
                    }
                    break;
                case "committing" or "publishing":
                    committing = true;
                    break;
                case "queued" or "inspecting" or "parsing" or "scanning" or "cancelling":
                    break;
                default: throw new JsonException();
            }
            Controls();
            if (discard && !committing && !sentCancel && stage != "cancelling")
            {
                sentCancel = true;
                ImportStatus.Text = "正在取消，等候核心確認…";
                state = await Call(route + "/cancel", new { });
                continue;
            }
            int total = Count(item, "total");
            string progress = total > 0 ? $"　文件 {Count(item, "done")}／{total}" : "";
            ImportStatus.Text = committing ? "正在儲存，完成前請勿關閉視窗。" :
                discard || stage == "cancelling" ? "等候取消完成…" :
                (text ? "正在掃描 TXT" : stage == "parsing" ? "正在讀取 EPUB" : "正在檢查 EPUB") + progress;
            await Task.Delay(250);
            state = await Call(route);
        }
    }

    private async Task ShowPreview(JsonElement row)
    {
        var current = Id(row);
        string basePath = route + "/entries/" + current;
        ImportStatus.Text = "正在讀取解碼後的原文…";
        var detail = await Call(basePath);
        if (discard) return;
        if (Id(detail) != current) throw new JsonException();
        var chapters = detail.GetProperty("scan").GetProperty("chapters");
        var labels = ChapterLabels.From(chapters.EnumerateArray().Select((s, i) => (i, Read(s, "title"))));
        var sample = "本章無可預覽文字。";
        if (chapters.GetArrayLength() > 0)
        {
            var page = await Call(basePath + "/paragraphs?section=" + Id(chapters[0]));
            if (discard) return;
            string excerpt = string.Join("\n", page.GetProperty("items").EnumerateArray().Take(4).Select(p => Read(p, "text")));
            if (excerpt.Length > 0) sample = excerpt;
        }
        bool duplicate = row.TryGetProperty("duplicate", out var existing) && existing.ValueKind == JsonValueKind.Object;
        string label = SourceLanguage == "ja" ? "日文" : "簡體中文";
        ImportPreviewTitle.Text = $"{Format} 匯入預覽";
        var format = text ? Read(row, "encoding") : "連續上下文分組";
        ImportSummary.Text = $"{Read(row, "title")}　·　{label}　·　{format}　·　{chapters.GetArrayLength()} 章" +
            (chapters.GetArrayLength() == 0 ? "" : $"　·　原檔節錄　{labels.Get(0)}");
        ImportExcerpt.Text = sample;
        if (entry != current)
        {
            cleanup = CleanupPlan.Read(detail);
            entry = current;
            var group = Read(row, "group");
            ImportSeries.Text = string.IsNullOrWhiteSpace(group) ? Read(row, "title") : group;
        }
        ImportCleanup.Visibility = Show(cleanup?.HasChanges == true);
        ImportCleanupSummary.Text = cleanup?.Summary ?? "";
        SeriesFields.Visibility = Show(!duplicate);
        Duplicate.Visibility = Show(duplicate);
        Duplicate.Text = $"書庫已有相同來源《{Read(existing, "title")}》。將保留既有內容與語言設定。";
        ImportPublish.Content = duplicate ? "略過並開啟既有卷冊" : "建立系列並匯入";
        Setup.Visibility = Visibility.Collapsed;
        Preview.Visibility = Visibility.Visible;
        ImportPane.ScrollToTop();
        ImportStatus.Text = requestKey != "" ? "尚未確認建立。重試會使用同一筆提交識別碼。" :
            "請核對原文與語言。" + (text ? "若出現亂碼，可回上一步改選編碼。" : "");
    }

    private void ReviewCleanup(object sender, RoutedEventArgs e)
    {
        if (busy || uncertain || requestKey != "" || cleanup == null || SeriesFields.Visibility != Visibility.Visible) return;
        var dialog = new CleanupWindow(Path.GetFileName(Input), cleanup) { Owner = this };
        if (dialog.ShowDialog() != true) return;
        cleanup = dialog.Draft;
        ImportCleanupSummary.Text = cleanup.Summary;
        ImportStatus.Text = "清理設定已套用到預覽。上方仍顯示原檔節錄，確認匯入才建立新稿。";
    }

    private async void Publish(object sender, RoutedEventArgs e)
    {
        var title = ImportSeries.Text.Trim();
        if (title.Length is < 1 or > 300 || title.Any(char.IsControl))
        {
            ImportStatus.Text = "請輸入 1 至 300 字的系列名稱。";
            ImportSeries.Focus();
            return;
        }
        await Run(async () =>
        {
            committing = true;
            Controls();
            ImportStatus.Text = "正在確認重複來源並儲存…";
            var plan = cleanup ?? throw new JsonException();
            if (requestKey == "") requestKey = Guid.NewGuid().ToString("N");
            var body = new
            {
                title, request_key = requestKey,
                entries = new[] { new
                {
                    id = entry, order = 1, kind = "main", duplicate = "skip", language = SourceLanguage,
                    clean_extras = plan.Extras, clean_spacing = plan.Spacing, keep_groups = plan.Kept
                } }
            };
            var result = OnlyEntry(await Call(route + "/publish", body));
            if (Id(result) != entry) throw new JsonException();
            switch (Read(result, "status"))
            {
                case "published":
                    Complete(Id(result, "book"));
                    break;
                case "skipped":
                    // The duplicate was never published. Release its staged copy.
                    BookId = Id(result, "book");
                    discard = true;
                    await Monitor(await Call(route + "/cancel", new { }));
                    break;
                case "failed":
                    ImportStatus.Text = "未建立卷冊。" + Read(result, "error") + " 重試會使用同一筆提交識別碼。";
                    break;
                default: throw new JsonException();
            }
        });
    }

    private void Complete(string book)
    {
        BookId = book;
        finished = true;
        DialogResult = true;
    }

    private void Reset(string message)
    {
        route = entry = requestKey = discardReason = "";
        cleanup = null;
        discard = uncertain = false;
        Preview.Visibility = Visibility.Collapsed;
        Setup.Visibility = Visibility.Visible;
        ImportStatus.Text = message;
        ImportPane.ScrollToTop();
        if (leave) { finished = true; DialogResult = false; }
    }

    private async void Back(object sender, RoutedEventArgs e) => await Stop(false);
    private async void Cancel(object sender, RoutedEventArgs e) => await Stop(true);

    private async Task Stop(bool close)
    {
        if (committing || busy && discard) return;
        if (uncertain && !busy && close &&
            MessageBox.Show(this, "無法確認匯入是否已完成。關閉後請先核對書庫，避免重複匯入。仍要關閉嗎？",
                "匯入狀態未確認", MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) == MessageBoxResult.Yes)
        {
            finished = true;
            DialogResult = false;
            return;
        }
        if (uncertain && !busy) return;
        if (route.Length == 0 && !busy) { finished = true; DialogResult = false; return; }
        leave = close;
        discard = true;
        Controls();
        if (!busy) await Run(async () => await Monitor(await Call(route + "/cancel", new { })));
    }

    private void GuardClose(object? sender, CancelEventArgs e)
    {
        if (finished || !busy && route == "" && !uncertain) return;
        e.Cancel = true;
        if (committing) ImportStatus.Text = "正在儲存，請等候核心確認。";
        else Dispatcher.InvokeAsync(async () => await Stop(true));
    }

    private async void OnShortcut(object sender, KeyEventArgs e)
    {
        if (e.Key != Key.Escape) return;
        e.Handled = true;
        await Stop(true);
    }
}
