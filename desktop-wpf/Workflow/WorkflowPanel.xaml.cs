using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Threading;

namespace Workshop.Desktop;

internal sealed partial class WorkflowPanel : UserControl, IDisposable
{
    private readonly DispatcherTimer poll = new() { Interval = TimeSpan.FromMilliseconds(950) };
    private readonly CancellationTokenSource lifetime = new();
    private readonly Dictionary<int, string> languages = new();
    private CoreHost host = null!;
    private ModelSettings models = null!;
    private Func<bool> mayStart = null!;
    private string book = "";
    private JsonObject? selection;
    private ChapterLabels selectionLabels = ChapterLabels.Empty;
    private int chapter = -1;
    private string detected = "";
    private bool changing, sending, closing, disposed, failedRead, missingReceipt;
    private Task? reading;
    private JsonObject? work;
    private string? awaiting;
    private int revision;
    private Preview? proposed;
    private string repairRevision = "";

    internal event Action? StateChanged;
    internal event Action<bool>? BusyChanged;
    internal ChapterLabels Labels { get; set; } = ChapterLabels.Empty;
    private bool ReceiptPending => awaiting != null && !missingReceipt && awaiting != Text(work, "unknown_command_id");
    internal bool Busy => !disposed && book.Length > 0 && (sending || closing || failedRead || ReceiptPending ||
        !Flag(work, "safe_to_close") || State is "running" or "queued" or "pausing");
    private string State => Text(work, "state");
    private bool PipelineRun => Text(work, "mode") == "pipeline";
    private bool Running => State is "running" or "queued";
    private bool Locked => sending || closing || disposed;
    private string? Unknown => awaiting ?? work?["unknown_command_id"]?.GetValue<string>();
    private string Route => languages.GetValueOrDefault(chapter, "");
    private string CurrentLanguage => Route.Length > 0 ? Route : detected;
    private bool All => Flag(selection, "all");
    private bool LocalChapter => !All && CurrentLanguage is "zh-Hans" or "zh-Hant";
    private string BookPath => $"/books/{book}";
    private string ActionPath => PipelineRun ? $"{BookPath}/pipeline/{Text(work, "id")}/action"
                                             : $"/jobs/{Text(work, "id")}/action";

    public WorkflowPanel()
    {
        InitializeComponent();
        poll.Tick += PollTick;
        Options.AddHandler(ToggleButton.CheckedEvent, new RoutedEventHandler(OptionChanged));
        Options.AddHandler(ToggleButton.UncheckedEvent, new RoutedEventHandler(OptionChanged));
    }

    internal void Bind(CoreHost host, string bookId, ModelSettings settings, Func<bool> mayStart)
    {
        if (book.Length != 0) throw new InvalidOperationException("請為每本書建立獨立的工作面板。");
        this.host = host;
        book = bookId;
        models = settings;
        this.mayStart = mayStart;
        _ = RefreshAsync();
    }

    internal void SetSelection(JsonObject selection, int chapter, string language)
    {
        if (disposed || (selectionLabels == Labels && this.chapter == chapter &&
            detected == language && JsonNode.DeepEquals(this.selection, selection))) return;
        selectionLabels = Labels;
        this.chapter = chapter;
        detected = language;
        this.selection = selection.DeepClone().AsObject();
        var recordName = $"{ReviewRecord.Content}　·　{Labels.Get(chapter)}";
        AutomationProperties.SetName(ReviewRecord, recordName);
        ReviewRecord.ToolTip = ChapterHeading.Tip(recordName);
        changing = true;
        (Route switch { "ja" => Japanese, "zh-Hans" => Simplified, "zh-Hant" => Traditional, _ => Automatic }).IsChecked = true;
        changing = false;
        InvalidatePlan();
    }

    internal void ModelsChanged() => InvalidatePlan();

    private void OptionChanged(object sender, RoutedEventArgs e)
    {
        if (changing || disposed) return;
        if (e.OriginalSource is RadioButton radio)
        {
            if (radio.IsChecked != true) return;
            if (radio.GroupName == "Route")
            {
                if (radio == Automatic) languages.Remove(chapter);
                else languages[chapter] = radio == Japanese ? "ja" : radio == Simplified ? "zh-Hans" : "zh-Hant";
            }
        }
        InvalidatePlan();
    }

    private void InvalidatePlan()
    {
        revision++;
        if (proposed != null) Note("內容已變更，請重新預覽。");
        proposed = null;
        Render();
    }

    private void Note(string message)
    {
        Notice.Text = models.SafeMessage(message);
        Show(Notice, message.Length != 0);
    }

    private static void Show(UIElement element, bool visible) =>
        element.Visibility = visible ? Visibility.Visible : Visibility.Collapsed;

    private void Render()
    {
        BusyChanged?.Invoke(Busy);
        if (disposed || book.Length == 0) return;
        bool known = work != null && !failedRead;
        bool ready = known && !Busy && string.IsNullOrEmpty(Unknown) && Number(work, "unresolved") == 0;
        bool paused = State == "paused";
        bool resume = paused || (PipelineRun && State == "failed") ||
            (!PipelineRun && State == "interrupted" && work?["restart_spec"] is JsonObject);
        bool previewing = proposed != null;
        Reload.IsEnabled = !Locked;
        Reload.Content = string.IsNullOrEmpty(Unknown) ? "更新進度" : "查詢結果";
        Status.Text = !known ? (failedRead ? "尚未取得最新工作，請更新進度。" : "正在查詢工作…")
            : Text(work, "id").Length == 0 ? "尚未開始工作"
            : paused && !Flag(work, "safe_to_close") ? "正在暫停，等待目前請求完成…"
            : $"{(PipelineRun ? "完整流程" : "只翻譯")}　·　{StateLabel(State)}";
        Progress.Text = known ? ProgressText() : "";
        Details.Text = known && Text(work, "id").Length > 0 ? CurrentDetails() : "";
        if (Details.Text.Length == 0) Details.ToolTip = null;
        Problem.Text = !string.IsNullOrEmpty(Unknown) ? "尚未核對啟動回執，請查詢結果，勿重送。"
            : !known ? ""
            : Number(work, "unresolved") > 0 && !Busy ? $"尚有 {Number(work,"unresolved")} 筆派送待核對，已停止接續。"
            : State == "pausing" ? "請等待目前階段保存結果後再離開。"
            : State == "completed" ? "" : models.SafeMessage(Text(work, "error"));
        Show(Current, !previewing);
        Show(RecoverCodex, known && !Busy && string.IsNullOrEmpty(Unknown) &&
            !Flag(work, "worker_active") && Text(work, "codex_lookup").Length > 0);
        Show(Pause, known && Running);
        Show(Resume, ready && resume);
        Show(ChangePolicy, ready && paused && PipelineRun && !IsChinese(work?["config"]?["chapter_languages"]));
        var savedPolicy = work?["config"]?["workflow"];
        Show(RepairSettings, ChangePolicy.Visibility == Visibility.Visible &&
            Text(savedPolicy, "review_mode") == "machine" && (Flag(savedPolicy, "audit") || Flag(savedPolicy, "recheck")));
        var repairKey = Text(work, "id") + "/" + savedPolicy?.ToJsonString();
        if (repairRevision != repairKey)
        {
            repairRevision = repairKey;
            SecondRound.IsChecked = Number(savedPolicy, "max_repair_rounds") == 2;
            RetryUnresolved.IsChecked = Flag(savedPolicy, "retry_unresolved");
        }
        Show(Finish, ready && paused);
        Resume.Content = State == "interrupted" ? "依原設定預覽補譯" : "依原設定預覽續跑";
        ChangePolicy.Content = Text(work?["config"]?["workflow"], "review_mode") == "machine"
            ? "預覽改為由我確認" : "預覽改為機器處理";
        Current.IsEnabled = !Locked;
        Show(PlanBox, previewing);
        Show(Options, ready && !paused && !previewing && selection != null);
        Options.IsEnabled = !Locked;
        PlanBox.IsEnabled = !Locked;
        if (selection == null || previewing) return;
        var count = (selection["paragraphs"] as JsonObject)?.Sum(p => (p.Value as JsonArray)?.Count ?? 0) ?? 0;
        var label = Labels.Get(chapter);
        Scope.Text = (All ? "全書" : label + "　·　" + (count == 0 ? "整章" : $"已選 {count} 段")) +
            "　·　沿用已有稿，保護人工定案";
        RouteLabel.Text = $"{label}　·　原文　{LanguageName(detected)}" +
            (All ? $"（另指定 {languages.Keys.Count(n => n != chapter)} 章）" : "");
        Show(Review, Pipeline.IsChecked == true);
        Show(HumanScope, Human.IsChecked == true);
        Show(StopAtDraft, Human.IsChecked == true);
        Show(NewSecondRound, Machine.IsChecked == true && !LocalChapter);
        PolicyHint.Text = LocalChapter ? "中文在本機處理，不做例行審核或複查。"
            : Machine.IsChecked == true ? $"日文啟用審核、複查與自動採用，疑點最多修正 {(NewSecondRound.IsChecked == true ? 2 : 1)} 輪。"
            : Every.IsChecked == true ? "人工精譯不做例行審核與複查，每段由你確認。"
            : "日文啟用審核與複查，保留人工定案。";
        ModelHint.Text = LocalChapter ? Conversion(models.Profiles()["translation"], CurrentLanguage)
            : Translate.IsChecked == true ? RoleName("初譯", models.Profiles()["translation"])
            : Every.IsChecked == true && Human.IsChecked == true ? "日文僅用初譯與長篇理解，派送前可核對模型。"
            : "設定中的模型　·　" + models.Summary;
    }

    private async void PollTick(object? sender, EventArgs e)
    {
        if (!Locked) await RefreshAsync();
    }

    private async void ReloadClick(object sender, RoutedEventArgs e)
    {
        if (Locked) return;
        InvalidatePlan();
        await RefreshAsync();
    }

    internal Task RefreshAsync()
    {
        if (disposed || book.Length == 0 || sending) return Task.CompletedTask;
        if (reading is { IsCompleted: false }) return reading;
        return reading = RefreshCoreAsync();
    }

    private async Task RefreshCoreAsync()
    {
        try
        {
            if (!string.IsNullOrEmpty(Unknown)) await LookupAsync(Unknown);
            await ReadWorkAsync();
        }
        catch (Exception ex) { ReadFailure(ex); }
    }

    private async Task<JsonObject> CallAsync(string path, object? body = null)
    {
        var response = await host.CallAsync(body == null ? "GET" : "POST", path, body, lifetime.Token);
        lifetime.Token.ThrowIfCancellationRequested();
        return JsonNode.Parse(response.GetRawText())!.AsObject();
    }

    private async Task<JsonObject> ContractAsync(string operation, object body)
    {
        var envelope = await CallAsync($"/desktop/v1{BookPath}/{operation}", body);
        if (Text(envelope, "book_id") != book || Text(envelope, "operation") != operation ||
            Number(envelope, "api_version") != 1 || envelope["data"] is not JsonObject data)
            throw new InvalidOperationException("核心回覆與本次操作不符，請重新查詢。");
        return data;
    }

    private async Task ReadWorkAsync(bool notify = true)
    {
        var next = await CallAsync($"{BookPath}/desktop-work");
        if (next["safe_to_close"] == null) throw new InvalidOperationException("無法確認工作是否已安全暫停。");
        var changed = work != null && !JsonNode.DeepEquals(work, next);
        if (changed) { proposed = null; revision++; }
        if (failedRead) Note("");
        work = next;
        failedRead = false;
        if ((Running || State == "pausing" || !Flag(work, "safe_to_close")) && !closing) poll.Start();
        else poll.Stop();
        Render();
        if (changed && notify) StateChanged?.Invoke();
    }

    private void ReadFailure(Exception ex)
    {
        if (disposed) return;
        failedRead = true;
        proposed = null;
        poll.Stop();
        Note(ex.Message);
        Render();
    }

    internal async Task<bool> PrepareCloseAsync()
    {
        if (disposed || book.Length == 0) return true;
        if (Locked)
        {
            Note("正在等候核心回覆，請稍後再離開。");
            return false;
        }
        closing = true;
        poll.Stop();
        Render();
        try
        {
            if (reading is { IsCompleted: false }) await reading;
            if (ReceiptPending && awaiting != null) await LookupAsync(awaiting);
            await ReadWorkAsync(false);
            if (Running)
            {
                try { await CallAsync(ActionPath, new { action = "pause" }); }
                catch (Exception ex) { Note(ex.Message); } // It may have just completed. Verify before leaving.
            }
            for (int i = 0; i < 25; i++)
            {
                await ReadWorkAsync(false);
                if (Flag(work, "safe_to_close") && !Running && State != "pausing" && !ReceiptPending) return true;
                if (Running || ReceiptPending) break;
                await Task.Delay(400, lifetime.Token);
            }
            Note("尚未確認安全停點，請等目前請求結束，再更新進度。");
            return false;
        }
        catch (Exception ex) { ReadFailure(ex); return false; }
        finally
        {
            closing = false;
            if (!disposed && Busy && !failedRead) poll.Start();
            Render();
        }
    }

    public void Dispose()
    {
        if (disposed) return;
        disposed = true;
        poll.Stop();
        poll.Tick -= PollTick;
        lifetime.Cancel();
        lifetime.Dispose();
        StateChanged = null;
        BusyChanged = null;
    }
}
