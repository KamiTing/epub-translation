using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Threading;

namespace Workshop.Desktop;

internal sealed partial class ReaderWindow
{
    // Input keeps flowing while an earlier, immutable group is in flight.
    // A group and its before/after selections represent one undo operation.
    private sealed record Batch(ReaderPatch Patch, ReaderPosition Before, ReaderPosition After, bool Typing);
    private readonly List<Batch> batches = [];
    private readonly DispatcherTimer pause = new() { Interval = TimeSpan.FromMilliseconds(550) };
    private readonly DispatcherTimer checkpoint = new() { Interval = TimeSpan.FromMilliseconds(150) };
    private readonly Dictionary<string, (ReaderPosition Before, ReaderPosition After)> positions = [];
    private Task storage = Task.CompletedTask;
    private Task? pump;
    private ReaderRecovery? submitted, stalled;
    private bool flushing, savingHistory, keepOnClose, storageBlocked, closeRequested;
    private bool Unsaved => batches.Count > 0 || submitted != null || pump is { IsCompleted: false };
    private bool Paused => stalled != null || flushing || savingHistory;

    private void WatchDocument()
    {
        Surface.Edited += RecordEdit;
        Surface.HistoryRequested += async reverse => await Travel(reverse);
        Surface.EditRejected += reason => Notice(reason);
        Surface.CanSplitAt = at => Inline && (batches.Count == 0
            ? document!.Spans.Any(r => r.Start == at && r.JoinPrevious)
            : batches[^1].Patch is { Old: "\n", Replacement: "" } p && p.Start == at);
        Surface.CompositionEnded += () =>
        {
            if (stalled == null) return;
            ViewArea.IsEnabled = false;
            RecoveryBar.IsEnabled = true;
        };
        pause.Tick += (_, _) => StartSaving();
        checkpoint.Tick += async (_, _) =>
        {
            checkpoint.Stop();
            if (batches.Count == 0 || stalled != null) return;
            try { await StoreDraft(CaptureDraft()); }
            catch (IOException) { if (!shut && Unsaved) Notice("暫存尚未寫入，請先不要關閉閱讀器。"); }
        };
    }

    private void RecordEdit(ReaderEdit edit)
    {
        pause.Stop();
        var patch = new ReaderPatch(edit.Start, edit.End, edit.Old, edit.Replacement);
        bool typing = edit.Kind is "typing" or "replace";
        // A replacement followed by ordinary typing is one whole selection
        // change. Don't send a single first letter as a cross-paragraph rewrite.
        if (batches.Count > (submitted == null ? 0 : 1) &&
            batches[^1] is { Typing: true } previous &&
            edit.Start >= previous.Patch.Start && edit.End <= previous.Patch.Start + previous.Patch.Replacement.Length &&
            (typing || edit.Kind == "delete" || previous.Patch.Old.Length > 0))
        {
            var prior = previous.Patch;
            string value = prior.Replacement.Remove(edit.Start - prior.Start, edit.End - edit.Start)
                .Insert(edit.Start - prior.Start, edit.Replacement);
            batches[^1] = previous with { Patch = prior with { Replacement = value }, After = edit.After };
        }
        else batches.Add(new(patch, edit.Before, edit.After, typing || edit.Kind == "delete" && edit.Old != "\n"));
        if (stalled != null)
        {
            stalled = CaptureDraft();
            _ = PreserveComposition(stalled);
            return;
        }
        checkpoint.Start();
        pause.Start();
        UpdateSaveState();
    }

    private void UpdateSaveState()
    {
        DocumentBar.Visibility = Visible(Inline && !immersive);
        if (!Inline) return;
        ReaderDocUndo.IsEnabled = batches.Count > 0 || document!.CanUndo;
        ReaderDocRedo.IsEnabled = batches.Count == 0 && document!.CanRedo;
        ReaderSaveStatus.Text = stalled != null ? "尚未確認儲存" : batches.Count != 0 || savingHistory ? "正在儲存…" :
            !document!.Spans.Any(r => r.Editable) ? "本章文字受保護" :
            "點一下或選取即可輸入 · " + (Changed ? "已自動儲存" : "自動儲存");
        ReaderSaveStatus.ToolTip = "刪除換段可合併，Enter 換段，Shift＋Enter 段內換行。";
    }

    // All local writes share one serial chain, including the clear after
    // acknowledgement. A slow checkpoint must not resurrect a saved edit.
    private Task StoreDraft(ReaderRecovery? draft)
    {
        async Task Store(Task prior)
        {
            try { await prior; }
            catch (IOException) { /* A later complete copy can repair it. */ }
            await Task.Run(() =>
            {
                if (draft != null) draft.Save(statePath);
                else ReaderRecovery.Clear(statePath);
            });
        }
        return storage = Store(storage);
    }

    private ReaderRecovery CaptureDraft()
    {
        var current = document!;
        return new(current.Chapter, current.Version, submitted?.Command ?? "", submitted?.Operation ?? "commit",
            batches.Select(b => b.Patch).ToArray(), Surface.EditorText, Surface.DocumentPosition,
            submitted?.Submitted ?? 0);
    }

    private static string Patched(string text, IEnumerable<ReaderPatch> edits)
    {
        foreach (var patch in edits)
        {
            if (patch.Start < 0 || patch.End < patch.Start || patch.End > text.Length ||
                !text.AsSpan(patch.Start, patch.End - patch.Start).SequenceEqual(patch.Old))
                throw new InvalidDataException("原選文與目前工作稿不同，已保留輸入。");
            text = string.Concat(text.AsSpan(0, patch.Start), patch.Replacement, text.AsSpan(patch.End));
        }
        return text;
    }

    private void StartSaving()
    {
        pause.Stop();
        if (batches.Count == 0 || stalled != null || pump is { IsCompleted: false }) return;
        pump = WriteGroups();
    }

    private async Task WriteGroups()
    {
        try
        {
            while (batches.Count > 0 && stalled == null)
            {
                var group = batches[0];
                var basis = document!;
                string expected = Patched(basis.Text, [group.Patch]);
                var result = await SendDocument("commit", [group.Patch]);
                if (result.Text != expected)
                    throw new InvalidDataException("核心回傳的譯文有變，請核對目前工作稿。");
                positions[result.Command!] = (group.Before, group.After);
                batches.RemoveAt(0);
                submitted = null;
                Adopt(result);
                checkpoint.Stop();
                await StoreDraft(batches.Count == 0 ? null : CaptureDraft());
                // A new typing group may still be growing after this reply.
                if (pause.IsEnabled && !flushing) break;
            }
            ScheduleSave();
        }
        catch (Exception ex) { await StopWriting(ex); }
        finally { UpdateSaveState(); }
    }

    private async Task<ReaderDocument> SendDocument(string op, ReaderPatch[]? edits = null)
    {
        var request = CaptureDraft() with
        {
            Command = Guid.NewGuid().ToString("N"), Operation = op, Submitted = edits?.Length ?? 0
        };
        submitted = request;
        try { await StoreDraft(request); }
        catch (IOException) { submitted = null; throw; }
        ReaderDocument result;
        try
        {
            result = await data.Document(request.Chapter, op, request.Expected, request.Command, edits);
        }
        catch (CoreRefusal)
        {
            submitted = null;
            throw;
        }
        catch (Exception) when (!shut)
        {
            // Never send the same mutation a second time, even after a timeout.
            result = await data.Document(request.Chapter, "receipt", command: request.Command);
        }
        if (result.Status == "missing")
        {
            submitted = null;
            throw new InvalidOperationException("查無這次儲存的回執，輸入仍保留在視窗。");
        }
        if (result.Status == "superseded")
            throw new InvalidOperationException("這次修改已儲存，但現稿又有變更。請先保留文字並核對。");
        if (result.Status != "saved") throw new InvalidDataException("無法核對這次儲存的回執。");
        return result;
    }

    private void Adopt(ReaderDocument result)
    {
        document = result;
        page = result.Page;
        paragraphs = Prepare(page);
        Changed = true;
        SetJoinUndo(null);
        undo = null;
        ReaderUndo.Visibility = Visibility.Collapsed;
        if (batches.Count == 0 && Surface.EditorText == result.Text)
            Surface.ConfirmProtections(result.Protections);
        UpdateSelection();
        UpdateSaveState();
        SectionEnd();
    }

    private async Task StopWriting(Exception ex)
    {
        pause.Stop();
        checkpoint.Stop();
        if (batches.Count == 0 && submitted == null)
        {
            // A refused history command changed no text. A failed clear
            // leaves an idempotent receipt to reconcile on the next open.
            try { await StoreDraft(null); }
            catch (IOException) { Notice("無法清除暫存，下次開啟將再次核對回執。"); return; }
            Failure(ex);
            return;
        }
        if (submitted != null) Changed = true;
        string reason = submitted != null ? "尚未確認儲存結果。查詢回執不會重送修改。" :
            ex is InvalidOperationException or IOException or InvalidDataException ? ex.Message :
            "暫時無法儲存，輸入仍保留在視窗。";
        var draft = CaptureDraft();
        RecoveryBar.IsEnabled = false;
        Suspend(draft, reason);
        await PreserveComposition(draft);
        RecoveryBar.IsEnabled = !Surface.IsComposing;
    }

    // All navigation, tools, view switches, bookmarks and close requests wait
    // for the same writer. Ordinary autosaves never disable keyboard input.
    private async Task<bool> FlushDocument()
    {
        if (shut || Paused) return false;
        if (Surface.IsComposing) { Notice("請先完成選字或取消組字。"); return false; }
        if (!Unsaved) return true;
        flushing = true;
        ViewArea.IsEnabled = false;
        OptionsCard.IsEnabled = false;
        try
        {
            do
            {
                StartSaving();
                if (pump != null) await pump;
            } while (batches.Count != 0 && stalled == null);
            return stalled == null && !shut;
        }
        finally
        {
            flushing = false;
            OptionsCard.IsEnabled = true;
            ViewArea.IsEnabled = stalled == null && !Shade.IsVisible;
            if (!shut && ViewArea.IsEnabled) FocusPage();
            ResumeClosing();
        }
    }

    private async void DocumentHistory(object sender, RoutedEventArgs e) => await Travel(sender == ReaderDocUndo);

    private async Task Travel(bool reverse)
    {
        if (!Inline || writing || loading || Shade.IsVisible || !await FlushDocument()) return;
        var before = document!;
        if (!(reverse ? before.CanUndo : before.CanRedo)) return;
        savingHistory = true;
        ViewArea.IsEnabled = false;
        UpdateSaveState();
        try
        {
            var result = await SendDocument(reverse ? "undo" : "redo");
            submitted = null;
            Adopt(result);
            ReaderPosition place;
            if (result.Origin != null && positions.TryGetValue(result.Origin, out var last))
                place = reverse ? last.Before : last.After;
            else
            {
                int at = before.Text.AsSpan().CommonPrefixLength(result.Text.AsSpan());
                place = new(at, at, at, .35);
            }
            Draw(null, place);
            await StoreDraft(null);
        }
        catch (Exception ex) { await StopWriting(ex); }
        finally
        {
            savingHistory = false;
            ViewArea.IsEnabled = stalled == null;
            UpdateSaveState();
            if (ViewArea.IsEnabled) FocusPage();
            ResumeClosing();
        }
    }

    private void ResumeClosing()
    {
        if (!closeRequested || Paused || writing || loading) return;
        closeRequested = false;
        _ = Dispatcher.InvokeAsync(Close);
    }
}
