using System;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Media;
using System.Windows.Threading;

namespace Workshop.Desktop;

internal partial class SessionWindow
{
    private sealed record Alternative(string Id, string Source, string Author);
    private sealed record Offer(string Id, string Actor, int Base, int Version, string Status, Patch[] Targets,
        string[] Blocked, string[]? Reply, Patch[] Edits, TermLocation[]? Current = null, TermLocation[]? Exceptions = null);
    private sealed record Decision(string Stage, int Start, int End, string Status,
        string Precision, string Reason, bool SourceOnly);
    private sealed record Gap(string Id, string Status, string Deleted, int Start, string Reason, string SourceText);
    private sealed record ReviewState(int Version, Decision[] Checks, Gap[] Gaps, int[][] Protected,
        int[][] Layout, Group[] Groups);
    private sealed record Group(int Start, int End);
    private sealed record Write(string Command, int Chapter, int Expected, string? Id);
    private Write? unconfirmed;
    private Patch? draftEdit;
    private string? revisionId;

    private void BeginRevision(ReaderEdit edit)
    {
        HideLookup();
        Collapse();
        draftEdit = new(edit.Start, edit.End, edit.Old, edit.Replacement);
        revisionId = Guid.NewGuid().ToString("N");
        RevisionHint.Text = "這裡已人工定案。先另存草稿，採用前保留原稿。原選文「" +
            Short(edit.Old, 45) + "」";
        Replacement.Text = edit.Replacement.Replace("\n", "\r\n");
        Replacement.CaretIndex = Replacement.Text.Length;
        queue.Pause();
        State();
        _ = Dispatcher.BeginInvoke(DispatcherPriority.Input, () =>
        {
            if (draftEdit != null && ShowActivated) Replacement.Focus();
        });
    }

    private void FinishRevision()
    {
        draftEdit = null;
        revisionId = null;
        Replacement.Clear();
        State();
        if (ShowActivated) Paper.FocusEditor();
    }

    private void CancelRevision(object sender, RoutedEventArgs e)
    {
        if (busy) return;
        FinishRevision();
        Say("保留原定案稿。");
    }

    private async void StoreRevision(object sender, RoutedEventArgs e)
    {
        if (busy || draftEdit == null || revisionId == null) return;
        busy = true;
        State();
        try
        {
            await queue.Flush();
            if (queue.Dirty) return;
            string value = Replacement.Text.Replace("\r\n", "\n").Replace('\r','\n');
            if (value == draftEdit.Old) { RevisionHint.Text = "文字相同，若要保留定案請按「放棄」。"; return; }
            var edit = draftEdit with { Replacement = value };
            string id = await host.Call<string>(new { op = "revision", chapter = ChapterIndex, expected = Version,
                id = revisionId, edit });
            if (id != revisionId) throw new InvalidDataException("尚未確認修訂結果。");
            FinishRevision();
            Say("已另存修訂草稿。原定案未變，可從「⋯ → 修訂與候選」比較。");
        }
        catch (Exception ex) { RevisionHint.Text = ex.Message + " 修訂文字仍保留在下方。"; }
        finally
        {
            busy = false;
            State();
            if (draftEdit == null && ShowActivated) Paper.FocusEditor();
            ResumeClose();
        }
    }

    private static string Actor(string actor) => actor switch
    {
        "revision" => "定案修訂", "model" => "重譯建議", "terms" => "稱呼與術語",
        "workspace" => "工作區備選稿", _ => "候選"
    };

    private async Task Candidates()
    {
        Panel("修訂與候選");
        var list = await host.Call<Offer[]>(new { op = "offers", chapter = ChapterIndex, expected = Version });
        foreach (var offer in list)
        {
            string state = offer.Status switch
            {
                "ready" => "可比較", "waiting" => "等待回覆", "confirm" => "待確認", _ => "需要重新核對"
            };
            string text = offer.Targets.Length == 0 ? "沒有可修改的位置" :
                offer.Reply?.FirstOrDefault() ?? offer.Targets[0].Replacement ?? offer.Targets[0].Old;
            Option(Actor(offer.Actor) + "　·　" + state, () => Compare(offer.Id), Short(text, 46));
        }
        if (list.Length == 0) Label("目前沒有待處理的修訂。");
        var choices = await host.Call<Alternative[]>(new { op = "alternatives", chapter = ChapterIndex,
            expected = Version });
        if (choices.Length > 0) Label("原工作區的其他譯稿", "Mint");
        foreach (var item in choices)
        {
            Option("比較備選稿　·　" + item.Author, async () =>
            {
                string id = await host.Call<string>(new { op = "choose", chapter = ChapterIndex, expected = Version,
                    revision = item.Id, id = Guid.NewGuid().ToString("N") });
                await Compare(id);
            }, Short(item.Source, 50));
        }
    }

    private async Task Compare(string id)
    {
        var offer = await host.Call<Offer>(new { op = "inspect", chapter = ChapterIndex, expected = Version, id });
        if (offer.Actor == "terms") { CompareTerms(offer); return; }
        if (offer.Actor == "model") { CompareSuggestion(offer); return; }
        Panel(Actor(offer.Actor));
        bool available = offer.Status == "ready" && offer.Version == Version;
        Label($"提出時第 {offer.Base} 版　·　現稿第 {Version} 版", "Mint");
        if (available && offer.Edits is [var current])
        {
            // 只在核心核對過現稿後才定位，避免用舊座標指向同名的另一句。
            string text = Paper.EditorText;
            int a = current.Start, b = current.End;
            if (a < 0 || b < a || b > text.Length || text[a..b] != current.Old)
                throw new InvalidDataException("選文已改變，請重新開啟這份候選。");
            Paper.SelectOffsets(a, b);
            int left = a == 0 ? 0 : text.LastIndexOf('\n', a-1)+1;
            int end = text.IndexOf('\n', b);
            int right = end < 0 ? text.Length : end;
            // 保留整段異動，僅縮短太長的前後文，不切開字素。
            if (a-left > 64) left = a;
            if (right-b > 64) right = b;
            void ShowChange(string title, string value, string empty, string color)
            {
                Label(title, "Muted", 13);
                var line = Label("", "Ink", 16);
                line.Inlines.Add(new Run(text[left..a]));
                line.Inlines.Add(new Run(value.Length == 0 ? empty : value) {
                    Foreground = (Brush)FindResource(color), FontWeight = FontWeights.SemiBold });
                line.Inlines.Add(new Run(text[b..right]));
            }
            ShowChange("目前譯文", current.Old, "〔插入位置〕", "Gold");
            ShowChange("建議改為", current.Replacement, "〔刪除〕", "Mint");
        }
        else for (int i=0; i<offer.Targets.Length; i++)
        {
            var patch = offer.Targets[i];
            var next = offer.Reply?.ElementAtOrDefault(i) ?? patch.Replacement;
            Label("原選文", "Muted", 13);
            Label(patch.Old.Length > 0 ? patch.Old : "（插入位置）", "Ink", 16);
            if (next != null)
            {
                Label("建議改為", "Muted", 13);
                Label(next.Length > 0 ? next : "（刪除）", "Mint", 16);
            }
        }
        foreach (string reason in offer.Blocked) Label(reason, "Gold");
        if (available)
        {
            bool revision = offer.Actor == "revision";
            Option(revision ? "採用修訂，替換原定案" : "採用這份譯稿", () => WriteDecision(id),
                revision ? "原決定留在舊版，新稿需要重新核對。" : "僅套用已核對的範圍，可從修改紀錄復原。");
        }
        if (offer.Status != "waiting")
            Option("保留現稿，收起這份候選", async () =>
            {
                await host.Call<object?>(new { op = "dismiss", chapter = ChapterIndex, expected = Version, id });
                await Candidates();
            });
        Option("稍後處理", () => { Collapse(); return Task.CompletedTask; });
    }

    private static string Stage(string s) => s switch
    {
        "understanding" => "長篇理解", "audit" => "審核", "recheck" => "複查",
        "machine" => "機器裁決", "human" => "人工定案", _ => "其他"
    };

    private async Task Review()
    {
        Panel("審核與沿用");
        var result = await host.Call<ReviewState>(new { op = "resume", chapter = ChapterIndex, expected = Version });
        int reuse = result.Checks.Count(x => x.Status == "reuse");
        Label($"第 {result.Version} 版　·　沿用 {reuse} 項判定，待核對 {result.Checks.Length-reuse} 項", "Mint");
        Label($"人工修改保護 {result.Protected.Length} 處　·　排版異動 {result.Layout.Length} 處");
        if (result.Checks.Length == 0) Label("本章沒有可驗證的舊判定。");
        if (result.Gaps.Length > 0) Label("刪除紀錄", "Gold");
        foreach (var g in result.Gaps)
        {
            string state = g.Status switch { "merged" => "已註記合譯", "omitted" => "刻意刪節", _ => "可能缺譯" };
            Option(state + "　" + Short(g.Deleted, 20), () => { GapDetail(g); return Task.CompletedTask; }, g.Reason);
        }
        foreach (var group in result.Groups)
            Option("成組改寫　·　待核對", () => SelectText(group.Start,group.End),
                Short(Paper.EditorText[group.Start..group.End]));
        foreach (var check in result.Checks.OrderBy(c => c.Status == "reuse"))
        {
            string status = check.Status == "reuse" ? "沿用" : "待核對";
            string scope = check.SourceOnly ? "原文" : check.Precision switch
                { "block" => "整個區塊", "group" => "整組", _ => "受驗文字" };
            Option($"{Stage(check.Stage)}　·　{status}", () => SelectText(check.Start, check.End),
                scope + "　" + (check.Reason.Length > 0 ? check.Reason :
                    Short(Paper.EditorText[check.Start..check.End])));
        }
        Label("只列有證據的判定。手改和查閱不會啟動模型。");
    }

    private void GapDetail(Gap gap)
    {
        int a = Paper.EditStart, b = Paper.EditEnd;
        Panel("核對刪除紀錄");
        Label("相關原文", "Mint");
        Label(gap.SourceText, "Ink", 16);
        Label("已刪除的文字", "Gold");
        Label(gap.Deleted, "Ink", 16);
        Option("回到刪除位置", () => SelectText(gap.Start, gap.Start));
        Label("處理依據");
        var reason = new TextBox { AcceptsReturn = true, TextWrapping = TextWrapping.Wrap, MinHeight = 55 };
        Items.Children.Add(reason);
        if (b > a && a >= 0)
            Option("已合譯到目前選文", () => WriteDecision(gap.Id, "merged", reason.Text, a, b),
                Short(Paper.EditorText[a..b], 50));
        else Label("若是合譯，先選取承接這段語意的正文，再開啟這筆紀錄。");
        Option("確認刻意刪節", () => WriteDecision(gap.Id, "omitted", reason.Text));
        if (gap.Status != "missing")
            Option("改回待核對", () => WriteDecision(gap.Id, "missing", reason.Text));
        Option("回到審核與沿用", Review);
    }

    private async Task WriteDecision(string id, string? status = null, string? reason = null,
        int? start = null, int? end = null)
    {
        if (status == null) await SaveView(readingReturn);
        var write = new Write(Guid.NewGuid().ToString("N"), ChapterIndex, Version, status == null ? id : null);
        object request = status == null
            ? new { op = "adopt", id, expected = Version, chapter = ChapterIndex, command = write.Command, confirmed = true }
            : new { op = "coverage", id, expected = Version, chapter = ChapterIndex, command = write.Command,
                status, reason, start, end };
        await CommitDecision(write, request);
    }

    private async Task CommitDecision(Write write, object request)
    {
        unconfirmed = write;
        try
        {
            var receipt = await host.Call<Receipt>(request);
            await LoadDecision(write, receipt);
        }
        catch (InvalidDataException)
        {
            await ReadDecision(write);
            throw;
        }
        catch { await ReadDecision(write); }
    }

    private async Task LoadDecision(Write write, Receipt receipt)
    {
        if (write.Chapter != receipt.Chapter || write.Expected + 1 != receipt.Version ||
            write.Id != receipt.Offer || receipt.Command != write.Command)
            throw new IOException("存檔結果待確認。");
        var page = await ReadPage(write.Chapter);
        if (write.Id != null) ClearSuggestion(write.Chapter, write.Id);
        ShowPage(page);
        unconfirmed = null;
        Say($"已存入副本　·　第 {receipt.Version} 版");
    }

    private async Task ReadDecision(Write write)
    {
        var receipt = await host.Call<Receipt?>(new { op = "receipt", chapter = write.Chapter, command = write.Command });
        if (receipt == null)
        {
            unconfirmed = null;
            Say("這次操作沒有存入副本，仍保留原稿。", true);
            return;
        }
        await LoadDecision(write, receipt);
    }

    private async Task ConfirmWrite()
    {
        busy = true;
        State();
        try { await ReadDecision(unconfirmed!); }
        catch (Exception e) { Say(e.Message, true); }
        finally { busy = false; State(); }
    }
}
