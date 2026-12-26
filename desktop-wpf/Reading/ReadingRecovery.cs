using System;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using Microsoft.Win32;

namespace Workshop.Desktop;

internal sealed partial class ReaderWindow
{
    private ReaderRecovery? PreviousDraft()
    {
        if (edition) return null;
        try { return ReaderRecovery.Read(statePath); }
        catch (IOException)
        {
            storageBlocked = true;
            Notice("無法核對先前的閱讀器暫存。已保留原檔，本次只供閱讀。");
            return null;
        }
    }

    private void Suspend(ReaderRecovery draft, string reason, bool retry = true)
    {
        stalled = draft;
        closeRequested = false;
        OptionsCard.Visibility = Visibility.Collapsed;
        RestoreChrome.IsEnabled = false;
        RecoveryBar.Visibility = Visibility.Visible;
        RecoveryReason.Text = reason;
        bool unknown = draft.Command.Length != 0;
        ReaderRetry.Content = unknown ? "查詢儲存結果" : "接回並儲存";
        ReaderRetry.Visibility = Visible(unknown || retry);
        ReaderReload.Visibility = Visible(!unknown);
        ReaderAdjust.Visibility = Visible(!unknown && retry && Inline && batches.Count == 1 &&
            document!.Version == draft.Expected && Surface.EditorText == draft.Text);
        UpdateSaveState();
        // Disabling the TSF store in the middle of a conversion can force an
        // unrequested commit. Leave it available until the IME has finished.
        if (!Surface.IsComposing) ViewArea.IsEnabled = false;
        else RecoveryBar.IsEnabled = false;
    }

    private async Task PreserveComposition(ReaderRecovery draft)
    {
        try { await StoreDraft(draft); }
        catch (IOException) { RecoveryReason.Text += " 無法寫入暫存，請先另存文字。"; }
    }

    private async Task CheckRecovery(ReaderRecovery draft, bool retry)
    {
        RecoveryBar.IsEnabled = false;
        Suspend(draft, "正在核對先前的修改…");
        try
        {
            bool receipt = draft.Command.Length != 0;
            var current = receipt ? await data.Document(draft.Chapter, "receipt", command: draft.Command)
                : await data.Document(draft.Chapter);
            if (receipt && current.Status is "saved" or "superseded")
            {
                Changed = true;
                if (draft.Edits.Length == draft.Submitted)
                {
                    await FinishRecovery(draft, current.Status == "saved"
                        ? "已核對上次儲存的結果，未重送修改。" : "上次修改已儲存，現稿另有變更。");
                    return;
                }
                // Only the prefix has a receipt. Later edits must be checked
                // verbatim against that version before they may be restored.
                draft = draft with
                {
                    Command = "", Edits = draft.Edits[draft.Submitted..], Submitted = 0,
                    Expected = current.Status == "saved" ? current.Version : draft.Expected
                };
            }
            else if (receipt)
            {
                if (current.Status != "missing") throw new InvalidDataException();
                draft = draft with { Command = "", Submitted = 0 };
            }
            if (draft.Operation != "commit" || draft.Edits.Length == 0)
            {
                await FinishRecovery(draft, "未查到復原或重做的回執，已重新讀取工作稿。");
                return;
            }
            if (current.Version != draft.Expected || draft.Edits.Length > 1024 ||
                Patched(current.Text, draft.Edits) != draft.Text)
            {
                Suspend(draft, "目前的工作稿與暫存版本不同。請先另存文字，再核對現稿。", false);
                return;
            }
            if (!retry || receipt)
            {
                var name = toc?.Chapters.Any(c => c.Id == draft.Chapter) == true ? labels.Get(draft.Chapter) : "先前章節";
                Suspend(draft, $"「{name}」有 {draft.Edits.Length} 筆未存修改。可接回儲存、另存文字或放棄修改。");
                return;
            }
            var request = draft with { Command = Guid.NewGuid().ToString("N"), Submitted = draft.Edits.Length };
            await StoreDraft(request);
            stalled = request;
            ReaderDocument result;
            try
            {
                result = await data.Document(request.Chapter, "commit", request.Expected, request.Command, request.Edits);
            }
            catch (CoreRefusal ex)
            {
                Suspend(draft, ex.Message);
                await StoreDraft(draft);
                return;
            }
            if (result.Status != "saved" || result.Text != request.Text) throw new InvalidDataException();
            Changed = true;
            await FinishRecovery(draft, "已接回暫存並儲存至工作稿。");
        }
        catch (Exception ex)
        {
            if (shut || stalled == null) return;
            Suspend(stalled, stalled.Command != "" ? "仍無法確認儲存結果，請稍後再查詢。暫存仍保留。" :
                ex is IOException or InvalidOperationException or InvalidDataException ? ex.Message :
                "目前無法核對工作稿，請保留暫存。");
        }
        finally { RecoveryBar.IsEnabled = true; }
    }

    private async Task FinishRecovery(ReaderRecovery draft, string message, bool discard = false)
    {
        await StoreDraft(null);
        bool refresh = document?.Chapter == draft.Chapter && (Unsaved || Changed || discard);
        var place = discard && batches.Count != 0 ? batches[0].Before : draft.Position;
        batches.Clear();
        stalled = submitted = null;
        RecoveryBar.Visibility = Visibility.Collapsed;
        ViewArea.IsEnabled = RestoreChrome.IsEnabled = true;
        if (refresh)
        {
            if (!await LoadPage(draft.Chapter))
            {
                // The old screen may still show edits the user abandoned.
                // Never let those offsets become the basis of a new write.
                if (document != null)
                {
                    document = null;
                    Draw(null);
                }
                Notice("目前無法重讀工作稿，這一頁暫停編輯。請從目錄重開本章。");
                return;
            }
            if (Inline && (discard || document!.Text == draft.Text)) Surface.RestorePosition(place);
        }
        UpdateSaveState();
        Notice(message);
        FocusPage();
    }

    private async void RetryDocument(object sender, RoutedEventArgs e)
    {
        if (stalled is { } draft && !Surface.IsComposing && RecoveryBar.IsEnabled) await CheckRecovery(draft, true);
    }

    private void AdjustDocument(object sender, RoutedEventArgs e)
    {
        if (stalled is not { Command.Length: 0 } draft || batches.Count != 1 || !Inline ||
            Surface.IsComposing || Surface.EditorText != draft.Text || document!.Version != draft.Expected) return;
        // Leave the rejected replacement selected in place. Its next edit
        // amends that same patch. No request is made just by resuming input.
        batches[0] = batches[0] with { Typing = true };
        var patch = batches[0].Patch;
        stalled = null;
        RecoveryBar.Visibility = Visibility.Collapsed;
        ViewArea.IsEnabled = RestoreChrome.IsEnabled = true;
        Surface.SelectOffsets(patch.Start, patch.Start + patch.Replacement.Length);
        ReaderSaveStatus.Text = "請調整選文後再儲存";
        FocusPage();
    }

    private async void BackupDocument(object sender, RoutedEventArgs e)
    {
        if (stalled is not { } draft || Surface.IsComposing) return;
        var picker = new SaveFileDialog { FileName = "尚未確認的譯文.txt", Filter = "純文字|*.txt", DefaultExt = ".txt" };
        if (picker.ShowDialog(this) != true) return;
        if (!Path.GetExtension(picker.FileName).Equals(".txt", StringComparison.OrdinalIgnoreCase))
        {
            RecoveryReason.Text = "請使用 .txt 副檔名另存文字。";
            return;
        }
        RecoveryBar.IsEnabled = false;
        try
        {
            await File.WriteAllTextAsync(picker.FileName, draft.Text.Replace('\u2028', '\n'));
            RecoveryReason.Text = "已另存整章文字。工作稿的儲存結果仍需核對。";
        }
        catch (Exception) { RecoveryReason.Text = "無法另存文字，請選擇可寫入的資料夾。"; }
        finally { RecoveryBar.IsEnabled = true; }
    }

    private async void AbandonDocument(object sender, RoutedEventArgs e)
    {
        if (stalled is not { Command.Length: 0 } draft || Surface.IsComposing) return;
        if (MessageBox.Show(this, "要放棄尚未儲存的輸入嗎？已存入工作稿的修改仍會保留。",
            "放棄未存修改", MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) != MessageBoxResult.Yes)
            return;
        RecoveryBar.IsEnabled = false;
        try { await FinishRecovery(draft, "已放棄未存的輸入。", true); }
        catch (Exception) { RecoveryReason.Text = "目前無法清除暫存，請稍後再試。"; }
        finally { RecoveryBar.IsEnabled = true; }
    }

    private async void KeepDocument(object sender, RoutedEventArgs e)
    {
        if (stalled is not { } draft || Surface.IsComposing) return;
        RecoveryBar.IsEnabled = false;
        try
        {
            await StoreDraft(draft);
            keepOnClose = true;
            Close();
        }
        catch (IOException) { RecoveryReason.Text = "無法寫入暫存，請先另存文字。"; }
        finally { RecoveryBar.IsEnabled = true; }
    }
}
