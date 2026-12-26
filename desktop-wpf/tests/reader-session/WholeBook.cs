using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Threading;

namespace Workshop.Desktop;

internal partial class SessionWindow
{
    private sealed record ChapterCheck(int Index, string Title, int Version, int Originals, int Paragraphs,
        bool Finalized, bool CanFinalize, string[] FinalizeBlockers, string[] Blockers);
    private sealed record BookPlan(string Token, bool Bilingual, bool Formal, bool CanExport,
        int Finalized, ChapterCheck[] Chapters, string[] Blockers, string[] Warnings);
    private sealed record ChapterApproval(bool Ok, string Receipt);
    private sealed record EditionResult(string Path, string Sha256, string Token, bool Formal);

    private Button ActionRow(string title, Func<Task> action, string? detail = null, bool highlighted = false)
    {
        var button = Option(title, action, detail);
        AutomationProperties.SetName(button, title);
        if (highlighted) button.Background = new SolidColorBrush(Color.FromRgb(35, 65, 61));
        return button;
    }

    private void FocusDrawer()
    {
        if (!ShowActivated) return;
        _ = Dispatcher.BeginInvoke(DispatcherPriority.ContextIdle, () =>
        {
            if (Drawer.IsVisible && !busy && !closing)
                Items.Children.OfType<Control>().FirstOrDefault(c => c.IsEnabled && c.Focusable)?.Focus();
        });
    }

    private Task BackToPage()
    {
        Collapse();
        return Task.CompletedTask;
    }

    private static void CheckBookScope(BookPlan plan, Chapter[] chapters, int chapter, int version,
        bool bilingual, bool formal)
    {
        if (plan.Formal != formal || plan.Bilingual != bilingual || plan.Chapters.Length != chapters.Length ||
            !plan.Chapters.Select(c => (c.Index, c.Title)).SequenceEqual(chapters.Select(c => (c.Index, c.Title))) ||
            !plan.Chapters.Any(c => c.Index == chapter && c.Version == version) ||
            plan.Chapters.Any(c => c.Originals < 0 || c.Paragraphs < 0 || c.Version < 0) ||
            plan.Chapters.Count(c => c.Finalized) != plan.Finalized ||
            (plan.CanExport || formal && plan.Chapters.Any(c => c.CanFinalize)) && string.IsNullOrWhiteSpace(plan.Token) ||
            plan.CanExport && (plan.Blockers.Length > 0 || plan.Chapters.Any(c => c.Blockers.Length > 0) ||
                formal && plan.Finalized != chapters.Length))
            throw new InvalidDataException("章節、版次或核對結果不符。請重新開啟這份試讀副本。");
    }

    private async Task WholeBook(bool bilingual, bool formal)
    {
        int chapter = ChapterIndex, expected = Version;
        string mode = bilingual ? "雙語" : "單語";
        Panel(formal ? "出版檢查" : "整書試閱");
        Label("正在核對全書各章的現稿和資源…");
        BookPlan plan;
        try
        {
            plan = await host.Call<BookPlan>(new { op = "bookPreview", chapter, expected, bilingual, formal });
            CheckBookScope(plan, chapters, chapter, expected, bilingual, formal);
        }
        catch (Exception ex)
        {
            BookFailure(ex.Message, bilingual, formal);
            return;
        }

        Items.Children.Clear();
        var current = plan.Chapters.Single(c => c.Index == chapter);
        int paragraphs = plan.Chapters.Sum(c => c.Paragraphs), originals = plan.Chapters.Sum(c => c.Originals);
        string counts = bilingual ? $"原文 {originals} 段，現稿 {paragraphs} 段" : $"現稿 {paragraphs} 段";
        Label($"{mode} EPUB　·　全書 {chapters.Length} 章", "Mint", 17);
        Label(formal ? $"{counts}　·　已定案 {plan.Finalized}／{chapters.Length} 章" : counts, "Ink", 15);
        Label(formal ? "正式成品只登記在已交接的隔離庫。普通試讀副本可練習定案。"
            : "僅另存試閱本，保留先前的檔案，不登記為正式成品。");
        ActionRow(bilingual ? "改為單語譯文" : "改為雙語對照", () => WholeBook(!bilingual, formal));
        ActionRow(formal ? "回到整書試閱" : "出版檢查", () => WholeBook(bilingual, !formal),
            formal ? null : "核對每章的定案與匯出條件");

        var located = plan.Chapters.SelectMany(c => c.Blockers.Select(b => $"{labels.Get(c.Index)} · {b}"));
        foreach (string note in plan.Warnings.Distinct()) Label(note, "Gold");
        if (plan.CanExport)
            ActionRow(formal ? $"匯出正式{mode} EPUB" : $"另存整書{mode}試閱 EPUB",
                () => WriteEdition(plan, chapter, expected), formal ? "在已交接的隔離庫登記新成品。" : null, true);
        else
            Label(formal ? "尚不能正式匯出" : "暫時無法另存試閱本", "Gold", 16);

        foreach (string reason in plan.Blockers.Except(located)) Label(reason, "Gold");
        if (formal && !current.Finalized)
        {
            if (current.CanFinalize && current.FinalizeBlockers.Length == 0)
                ActionRow($"核對本章並定案　·　第 {expected} 版", () => CheckChapter(plan, current), labels.Get(current.Index), true);
        }
        Label("各章現稿", "Mint", 15);
        foreach (var c in plan.Chapters)
        {
            string progress = formal ? c.Finalized ? "　·　已定案" : "　·　待核對" : "";
            string caption = (c.Index == chapter ? "目前　" : "前往　") + labels.Get(c.Index);
            string detail = $"第 {c.Version} 版　·　{c.Paragraphs} 段譯文" + progress;
            if (c.Index == chapter) Label(caption + "\n" + detail, "Ink");
            else ActionRow(caption, async () =>
            {
                await Navigate(c.Index);
                if (queue.Recovery) return;
                tool = Editions;
                await WholeBook(bilingual, formal);
            }, detail);
            foreach (string reason in c.Blockers.Except(plan.Blockers)) Label(reason, "Gold");
        }
        ActionRow("繼續閱讀", BackToPage);
        FocusDrawer();
    }

    private void BookFailure(string message, bool bilingual, bool formal)
    {
        Panel(formal ? "出版檢查" : "整書試閱");
        Label(message, "Gold", 15);
        ActionRow("重新核對全書", () => WholeBook(bilingual, formal));
        if (formal) ActionRow("回到整書試閱", () => WholeBook(bilingual, false));
        ActionRow("繼續閱讀", BackToPage);
        FocusDrawer();
    }

    private void RequireCurrent(int chapter, int expected)
    {
        if (chapter != ChapterIndex || expected != Version || tool != Editions)
            throw new InvalidDataException("現稿已變更，請重新核對全書。");
    }

    private async Task CheckChapter(BookPlan plan, ChapterCheck current)
    {
        int chapter = current.Index, expected = current.Version;
        RequireCurrent(chapter, expected);
        var rows = await host.Call<Row[]>(new { op = "workspace", chapter, expected });
        if (rows.Length != current.Paragraphs || string.Join("\n", rows.Select(r => r.Text)) != Paper.EditorText)
            throw new InvalidDataException("本章對照與現稿不符，請重新核對全書。");
        Panel("核對本章");
        Label($"{labels.Get(current.Index)}　·　第 {expected} 版", "Mint", 17);
        Label($"原文 {current.Originals} 段，現稿 {current.Paragraphs} 段。改動文字後，這次定案會失效。", "Ink");
        ActionRow("返回出版檢查", () => WholeBook(plan.Bilingual, true));
        foreach (var row in rows)
        {
            string originals = string.Join("\n", row.Sources.Select(s => s.Text));
            Label((row.Precision == "group" ? "整組原文　" : "原文　") + originals);
            Label(row.Text.Length == 0 ? "（空段）" : row.Text, "Ink", 16);
        }
        ActionRow("確認這版全章的譯文與原文已核對", async () =>
        {
            RequireCurrent(chapter, expected);
            Panel("儲存本章定案");
            try
            {
                var result = await host.Call<ChapterApproval>(new { op = "chapterFinalize", chapter, expected,
                    bilingual = plan.Bilingual, formal = true, token = plan.Token, confirmed = true });
                if (!result.Ok || string.IsNullOrWhiteSpace(result.Receipt)) throw new IOException("未收到本章定案結果。");
            }
            catch (Exception ex)
            {
                BookFailure(ex.Message + " 請重新核對全書，確認這次定案的結果。", plan.Bilingual, true);
                return;
            }
            await WholeBook(plan.Bilingual, true);
        }, $"只定案本章第 {expected} 版。後續改動文字須重新核對。", true);
        ActionRow("取消定案", () => WholeBook(plan.Bilingual, true));
        FocusDrawer();
    }

    private async Task WriteEdition(BookPlan plan, int chapter, int expected)
    {
        RequireCurrent(chapter, expected);
        bool formal = plan.Formal, bilingual = plan.Bilingual;
        Panel(formal ? "匯出正式成品" : "另存整書試閱");
        Label("正在重新核對全書並建立 EPUB…");
        try
        {
            var result = await host.Call<EditionResult>(new { op = "bookExport", chapter, expected, bilingual,
                formal, token = plan.Token });
            string path = Path.GetFullPath(result.Path);
            if (result.Token != plan.Token || result.Formal != formal ||
                !Path.GetExtension(path).Equals(".epub", StringComparison.OrdinalIgnoreCase) ||
                !Path.Combine(project, "editions").Equals(Path.GetDirectoryName(path), StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("匯出位置不符，請核對這份試讀副本。");
            await using var file = File.OpenRead(path);
            var hash = Convert.ToHexString(await SHA256.HashDataAsync(file));
            if (!hash.Equals(result.Sha256, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("EPUB 與匯出紀錄不符，請檢查已存檔案。");
            exported = path;
        }
        catch (Exception ex)
        {
            BookFailure(ex.Message + " 若曾中斷，請先查看已存的檔案。", bilingual, formal);
            return;
        }
        Collapse();
        string what = formal ? "已在隔離庫登記正式成品" : "已另存整書試閱本";
        Say($"{what}　·　{(bilingual ? "雙語" : "單語")} EPUB　·　共 {chapters.Length} 章");
        hide.Stop();
        Folder.Visibility = Visibility.Visible;
    }
}
