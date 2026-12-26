using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Threading;

namespace Workshop.Desktop;

internal partial class SessionWindow
{
    private sealed record TermLocation(int Start, int End, string Old, string Context,
        string? Reason = null, bool Selected = false, string? Replacement = null);
    private sealed record TermPreview(string Old, string Scope, TermLocation[] Rows, string? Person = null);
    private sealed record TermSelection(int Chapter, int Version, int Start, int End, string Text);

    private TermSelection SelectedTerm() =>
        new(ChapterIndex, Version, Paper.EditStart, Paper.EditEnd, Paper.SelectedText);

    private Task Terms() => EditTerm(SelectedTerm(), "here", "");

    private void CheckSelection(TermSelection selection)
    {
        if (SelectedTerm() != selection)
            throw new InvalidDataException("選文或現稿已變更，請重新選取稱呼。");
    }

    private async Task EditTerm(TermSelection selection, string scope, string value)
    {
        CheckSelection(selection);
        if (string.IsNullOrWhiteSpace(selection.Text) || selection.Text.IndexOfAny(['\n', '\u2028']) >= 0)
            throw new InvalidDataException("請在同一行選取完整的稱呼或術語。");
        var preview = await host.Call<TermPreview>(new { op = "termPreview", chapter = selection.Chapter,
            expected = selection.Version, start = selection.Start, end = selection.End, scope });
        CheckSelection(selection);
        bool Here(TermLocation item) => item.Start == selection.Start && item.End == selection.End;
        bool batch = scope == "chapter";
        if (preview.Old != selection.Text || preview.Scope != scope ||
            !preview.Rows.Any(Here) || !batch && preview.Rows.Length != 1)
            throw new InvalidDataException("無法核對這處稱呼，請重新選取。");

        tool = More;
        Panel("稱呼與術語");
        Label(batch ? "本章　·　逐處勾選" : "只改這裡", "Mint");
        Label($"「{preview.Old}」", "Ink", 18);
        Label(string.IsNullOrWhiteSpace(preview.Person) ? "尚無資料可確認人物身分。同字可能指不同人。" :
            "所選位置對應人物　" + preview.Person);
        var here = preview.Rows.First(Here);
        if (!batch) Label(here.Context, "Ink", 15);
        Label("改為");
        var input = new TextBox { Text = value, Margin = new(5, 0, 5, 8) };
        AutomationProperties.SetName(input, "新的稱呼或術語");
        Items.Children.Add(input);

        var choices = new List<(TermLocation Row, CheckBox Box)>();
        if (batch)
        {
            int blocked = preview.Rows.Count(row => !string.IsNullOrEmpty(row.Reason));
            Label($"找到 {preview.Rows.Length} 處　·　例外 {blocked} 處", "Mint");
            foreach (var row in preview.Rows)
            {
                bool allowed = string.IsNullOrEmpty(row.Reason);
                string caption = (Here(row) ? "這裡　" : "") + row.Context;
                if (!allowed) caption += "\n保留　·　" + row.Reason;
                var box = new CheckBox { IsEnabled = allowed, IsChecked = allowed && Here(row) && row.Selected,
                    Content = new TextBlock { Text = caption, MaxWidth = 210, FontSize = 14, LineHeight = 23,
                        Foreground = (Brush)FindResource(allowed ? "Ink" : "Gold"), TextWrapping = TextWrapping.Wrap } };
                AutomationProperties.SetName(box, caption);
                Items.Children.Add(box);
                choices.Add((row, box));
            }
        }
        else if (!string.IsNullOrEmpty(here.Reason)) Label("保留這裡　·　" + here.Reason, "Gold");

        // Saved temporarily disables the entire drawer during a write.
        TermLocation[] Chosen() => batch ?
            choices.Where(c => string.IsNullOrEmpty(c.Row.Reason) && c.Box.IsChecked == true).Select(c => c.Row).ToArray() :
            string.IsNullOrEmpty(here.Reason) ? [here] : [];
        var impact = Label("", "Mint");
        var apply = Option(batch ? "核對勾選的修改" : "只改這裡",
            () => PrepareTerm(selection, scope, input.Text, Chosen()),
            batch ? "下一步逐處確認，尚不改稿。" : "僅替換原選文，可按 Ctrl＋Z 復原。");
        void Refresh()
        {
            int count = Chosen().Length;
            bool valid = !string.IsNullOrWhiteSpace(input.Text) && input.Text != selection.Text &&
                input.Text.IndexOfAny(['\r', '\n', '\u2028']) < 0;
            apply.IsEnabled = valid && count > 0;
            impact.Text = count == 0 ? "尚無可套用的選取處。" : !valid ? "請輸入不同的稱呼或術語。" :
                $"「{preview.Old}」→「{input.Text}」　·　{count} 處";
        }
        input.TextChanged += (_, _) => Refresh();
        foreach (var (_, box) in choices)
        {
            box.Checked += (_, _) => Refresh();
            box.Unchecked += (_, _) => Refresh();
        }
        Refresh();
        Option(batch ? "回到只改這裡" : "查看本章其他位置",
            () => EditTerm(selection, batch ? "here" : "chapter", input.Text));
        Label("試讀副本只支援本章，不會改動全卷、系列或後續翻譯規則。");
        _ = Dispatcher.BeginInvoke(DispatcherPriority.ContextIdle, () =>
        {
            if (ShowActivated && input.IsVisible) { input.Focus(); input.SelectAll(); }
        });
    }

    private async Task PrepareTerm(TermSelection selection, string scope, string replacement, TermLocation[] chosen)
    {
        CheckSelection(selection);
        if (chosen.Length == 0) throw new InvalidDataException("請先勾選要修改的位置。");
        var id = Guid.NewGuid().ToString("N");
        var saved = await host.Call<string>(new { op = "termOffer", chapter = selection.Chapter,
            expected = selection.Version, start = selection.Start, end = selection.End, scope,
            selected = chosen.Select(row => row.Start).ToArray(), replacement, id });
        if (saved != id) throw new InvalidDataException("尚未確認這份稱呼候選，請從「修訂與候選」查看。");
        var offer = await host.Call<Offer>(new { op = "inspect", chapter = selection.Chapter,
            expected = selection.Version, id });
        var approved = chosen.Select(row => new Patch(row.Start, row.End, row.Old, replacement));
        if (offer.Id != id || offer.Actor != "terms" || offer.Base != selection.Version ||
            !offer.Targets.SequenceEqual(approved))
            throw new InvalidDataException("這份候選與勾選內容不符，未套用修改。");
        if (scope == "here" && CanApplyTerm(offer)) await ApplyTerm(offer, selection);
        else CompareTerms(offer, selection);
    }

    // Only the engine's checked locations belong to today's text. Offsets from
    // the original proposal are for comparison and must never be searched anew.
    private bool CanApplyTerm(Offer offer) => offer.Status == "confirm" && offer.Version == Version &&
        offer.Current is { Length: > 0 } current && current.Length == offer.Targets.Length &&
        current.Zip(offer.Targets).All(pair =>
        {
            var (row, patch) = pair;
            return row.Start >= 0 && row.End > row.Start && row.End <= Paper.EditorText.Length &&
                Paper.EditorText[row.Start..row.End] == row.Old && row.Old == patch.Old &&
                row.Replacement == patch.Replacement && !string.IsNullOrWhiteSpace(row.Replacement);
        });

    private async Task ApplyTerm(Offer offer, TermSelection? selection)
    {
        if (selection != null) CheckSelection(selection);
        if (!CanApplyTerm(offer)) throw new InvalidDataException("稱呼候選已過期，請重新核對。");
        await WriteDecision(offer.Id);
        if (Version == offer.Version + 1 && unconfirmed == null)
            Say($"已修改 {offer.Targets.Length} 處　·　按 Ctrl＋Z 可一次復原");
    }

    private void CompareTerms(Offer offer, TermSelection? selection = null)
    {
        Panel("確認稱呼與術語");
        bool valid = CanApplyTerm(offer);
        Label($"提出時第 {offer.Base} 版　·　現稿第 {Version} 版");
        if (valid)
        {
            Label($"本章將修改 {offer.Targets.Length} 處", "Mint", 16);
            foreach (var row in offer.Current!)
            {
                Label(row.Context, "Ink", 15);
                Label($"「{row.Old}」→「{row.Replacement}」", "Mint");
            }
        }
        else
        {
            Label("無法套用這份候選。請在現稿重新選取稱呼。", "Gold");
            foreach (string reason in offer.Blocked) Label(reason, "Gold");
            foreach (var patch in offer.Targets)
                Label($"原提案　「{patch.Old}」→「{patch.Replacement}」");
        }
        if (offer.Exceptions is { Length: > 0 } exceptions)
        {
            Label($"原提案保留 {exceptions.Length} 處", "Gold");
            foreach (var row in exceptions)
                Label(row.Context + "　·　" + (row.Reason == "未授權" ? "未勾選" : row.Reason));
        }
        if (valid)
            Option($"確認套用 {offer.Targets.Length} 處", () => ApplyTerm(offer, selection),
                "只改以上位置。按 Ctrl＋Z 可一次復原。");
        Option("取消這份修改，保留現稿", async () =>
        {
            await host.Call<object?>(new { op = "dismiss", chapter = ChapterIndex, expected = Version, id = offer.Id });
            Collapse();
            Say("已取消稱呼修改，現稿未變。");
        });
        Option("稍後處理", () => { Collapse(); return Task.CompletedTask; }, "可從「修訂與候選」再次查看。");
    }
}
