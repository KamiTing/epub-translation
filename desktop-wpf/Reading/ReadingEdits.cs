using System;
using System.Linq;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;

namespace Workshop.Desktop;

internal sealed partial class ReaderWindow
{
    private bool composing, editing, exitAfterDiscard;
    private string before = "";
    private ReaderAnchor? editRange;
    private sealed record UndoInfo(string Command, int Chapter, string Paragraph, string Unit);
    private UndoInfo? undo;
    private string? pending;
    private bool pendingUndo;
    private bool Dirty => editing && (pending != null || ReaderInput.Text != before);

    private void WatchInput()
    {
        TextCompositionEventHandler begin = (_,_) => composing = true;
        ReaderInput.AddHandler(TextCompositionManager.PreviewTextInputStartEvent,begin,true);
        ReaderInput.AddHandler(TextCompositionManager.PreviewTextInputUpdateEvent,begin,true);
        ReaderInput.AddHandler(TextCompositionManager.PreviewTextInputEvent,
            new TextCompositionEventHandler((_,_) => composing = false),true);
        ReaderInput.LostKeyboardFocus += (_,_) => composing = false;
    }

    private void AskDiscard(bool exit)
    {
        exitAfterDiscard = exit;
        DiscardText.Text = pending != null ? "尚未確認儲存結果，離開前可先查詢回執。" : "還有未儲存的修改。";
        DiscardChoice.Visibility = Visibility.Visible;
        ReaderStay.Focus();
    }
    private void Stay(object sender, RoutedEventArgs e)
    {
        DiscardChoice.Visibility = Visibility.Collapsed;
        ReaderInput.Focus();
    }
    private void Discard(object sender, RoutedEventArgs e)
    {
        if (writing || composing) return;
        HideSide();
        if (exitAfterDiscard) Close();
    }
    private void CloseSide(object sender, RoutedEventArgs e)
    {
        if (writing || composing) return;
        if (Dirty) AskDiscard(false);
        else HideSide();
    }

    private void Correct(object sender, RoutedEventArgs e)
    {
        if (edition || loading || writing || editing || document == null) return;
        if (Inline) { FocusPage(); return; }
        if (!canEdit || Surface.Selection is not {} a || LineAt(a) is not { Target:not null } row)
        {
            Notice("請先在同一段的已選譯文中，框選要手改的文字。");
            return;
        }
        if (!ShowOriginal()) return;
        editing = true;
        origin = row;
        editRange = a;
        before = row.Target.Substring(a.Start,a.Length);
        SideTitle.Text = "手改選文";
        SideHeading.Text = "只更換下方選取的文字。儲存後鎖定人工稿，仍可復原。";
        BeginEdit.Visibility = Visibility.Collapsed;
        InputArea.Visibility = ReaderSave.Visibility = ReaderCancel.Visibility = Visibility.Visible;
        ReaderInput.IsReadOnly = false;
        ReaderSave.Content = "儲存並回原句";
        ReaderInput.Text = before;
        ReaderInput.SelectAll();
        ReaderInput.Focus();
        ReaderInput.BringIntoView();
    }

    private void InputChanged(object sender, TextChangedEventArgs e)
    {
        if (!editing) return;
        ReaderSave.IsEnabled = !writing && (pending != null || Dirty && !string.IsNullOrWhiteSpace(ReaderInput.Text));
        EditDiff.Text = before == ReaderInput.Text ? "請輸入替換文字，按 Ctrl＋Enter 儲存。" :
            $"{before}　→　{ReaderInput.Text}";
    }

    private JsonObject Query(int chapter,string paragraph)
    {
        var key = toc!.Chapters.Single(c=>c.Id == chapter).ChapterId;
        return new JsonObject { ["chapter"]=chapter, ["selection"]=new JsonObject
        {
            ["revision"]=toc.Revision, ["paragraphs"]=new JsonObject { [key]=new JsonArray(paragraph) }
        }};
    }
    private JsonObject SpanSpec(ReaderLine row,ReaderAnchor a) => new()
    {
        ["query"]=Query(row.Chapter,row.Id), ["paragraph_id"]=row.Id,
        ["selected"]=row.Selected, ["version"]=row.Version, ["draft_version"]=row.DraftVersion,
        ["range_utf16"]=new JsonArray(a.Start,a.Start+a.Length), ["before"]=row.Target!.Substring(a.Start,a.Length)
    };

    private async void Save(object sender, RoutedEventArgs e) => await Commit(false);
    private async void Undo(object sender, RoutedEventArgs e) => await Commit(true);
    private async Task Commit(bool reverse)
    {
        if (edition || writing || composing || loading || pending != null && pendingUndo != reverse ||
            (reverse ? undo == null : !editing || !ReaderSave.IsEnabled || origin == null || editRange == null)) return;
        var record = reverse ? undo! : new UndoInfo("",origin!.Chapter,origin.Id,origin.Unit);
        string action = reverse ? "undo" : "edit";
        writing = true;
        ReaderInput.IsReadOnly = true;
        Side.IsEnabled = ViewArea.IsEnabled = false;
        DiscardChoice.Visibility = Visibility.Collapsed;
        Task<JsonObject> Call(string name,object request) => SuggestionWindow.CallAsync(host,id,name,request,session.Token);
        try
        {
            JsonObject receipt;
            if (pending != null)
                receipt = await Call("receipt",new {api_version=1,command_id=pending});
            else
            {
                var spec = reverse ? new JsonObject { ["query"]=Query(record.Chapter,record.Paragraph),
                    ["undo_of"]=record.Command } : SpanSpec(origin!,editRange!);
                if (!reverse)
                {
                    spec["after"]=ReaderInput.Text;
                    spec["direction"]=state.Vertical ? "vertical" : "horizontal";
                }
                var preview = await Call("correction", new {api_version=1,spec});
                string stamp = preview["preview_revision"]!.ToString();
                pending = Guid.NewGuid().ToString("N");
                pendingUndo = reverse;
                try
                {
                    receipt = await Call("confirm",new {api_version=1,spec,action,command_id=pending,preview_revision=stamp});
                }
                catch (CoreRefusal) { pending = null; throw; }
                catch (Exception) when (!shut)
                {
                    receipt = await Call("receipt",new {api_version=1,command_id=pending});
                }
            }
            if (receipt["state"]?.ToString()!="saved" || receipt["command_id"]?.ToString()!=pending ||
                receipt["action"]?.ToString()!=action || receipt["paragraph_id"]?.ToString()!=record.Paragraph ||
                receipt["anchor"]?["unit_id"]?.ToString()!=record.Unit ||
                receipt["anchor"]?["chapter"]?.GetValue<int>()!=record.Chapter)
                throw new InvalidOperationException("未收到可核對的回執。");
            await Applied(receipt,reverse);
        }
        catch (Exception ex)
        {
            string message = pending != null ? "尚未確認結果，請查詢回執。程式不會重送修改。" :
                ex is InvalidOperationException ? ex.Message : "無法確認修改，請重新核對目前版本。";
            if (reverse)
            {
                if (pending != null) ReaderUndo.Content = "查詢復原結果";
                Notice(message);
            }
            else if (editing)
            {
                if (pending != null) ReaderSave.Content = "查詢儲存結果";
                EditFeedback.Text = message;
            }
            else Notice(message);
        }
        finally
        {
            writing = false;
            ReaderInput.IsReadOnly = pending != null;
            Side.IsEnabled = true;
            ViewArea.IsEnabled = !Shade.IsVisible;
            if (editing) ReaderInput.Focus();
        }
    }

    private async Task Applied(JsonObject receipt,bool reverse)
    {
        var anchor = receipt["anchor"]!;
        int chapter = anchor["chapter"]!.GetValue<int>();
        string paragraph = anchor["paragraph_id"]!.ToString();
        var range = anchor["range_utf16"]!;
        int start = range[0]!.GetValue<int>(), end = range[1]!.GetValue<int>();
        var mark = new ReadingMark(chapter,anchor["chapter_id"]!.ToString(),paragraph,0,false,start,end-start,
            receipt["selected"]!.ToString(),receipt["version"]!.GetValue<int>(),receipt["draft_version"]!.GetValue<int>());
        Changed = true;
        SetJoinUndo(null);
        undo = reverse ? null : new UndoInfo(receipt["command_id"]!.ToString(),chapter,paragraph,anchor["unit_id"]!.ToString());
        ReaderUndo.Content = "復原此次訂正";
        ReaderUndo.Visibility = Visible(undo != null);
        HideSide();
        if (state.View == ReaderView.Source) state.View = ReaderView.Translation;
        bool ok = await LoadPage(chapter,0,mark.Anchor,mark);
        Notice(!ok || !mark.Matches(LineAt(mark.Anchor)) ? "已收到回執，目前版本或位置有變，請重新核對。" :
            reverse ? "已復原此次訂正，版本紀錄已保留。" : "已儲存人工稿並鎖定此區塊，尚未定案。");
    }
}
