using System;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;

namespace Workshop.Desktop;

internal sealed partial class ReaderWindow
{
    private sealed record JoinPlan(bool Join, ReaderLine[] Rows, string Revision, string? Pending = null)
    {
        internal int Chapter => Rows[0].Chapter;
        internal string Action => Join ? "join" : "split";
        internal bool HiddenBoundary => !Join && Rows.Skip(1).Any(r => !r.JoinPrevious);
    }
    private sealed record JoinReceipt(string State, string Action, int Chapter, string[] Paragraphs,
        string CommandId, string JoinsRevision, int Changed);
    private JoinPlan? joinPreview, joinUndo;

    private string? UpdateJoinButtons()
    {
        if (Inline || document == null)
        {
            ReaderJoin.Visibility = ReaderSplit.Visibility = ReaderUndoJoin.Visibility = Visibility.Collapsed;
            return null;
        }
        ReaderUndoJoin.Visibility = Visible(joinUndo != null && state.View == ReaderView.Translation);
        string? message = GroupSelection(out var plan);
        bool merge = plan is { Join:true }, split = plan is { Join:false };
        ReaderJoin.Visibility = Visible(merge || !edition && state.View == ReaderView.Translation &&
            Surface.CrossParagraph && !split);
        ReaderSplit.Visibility = Visible(split);
        ReaderJoin.IsEnabled = merge;
        ReaderSplit.IsEnabled = split;
        return message;
    }

    private string? GroupSelection(out JoinPlan? plan)
    {
        plan = null;
        if (edition || page == null || state.View != ReaderView.Translation ||
            Surface.SelectionStart is not {} start || Surface.SelectionEnd is not {} end) return null;
        var rows = page.Items;
        int first = Array.FindIndex(rows,r => r.Id == start.Id);
        int last = Array.FindIndex(rows,r => r.Id == end.Id);
        if (first < 0 || last < first) return null;
        // A selection starting at the end of a paragraph may contain only
        // the separator from that row. Never include it in a whole-row merge.
        if (first < last && start.Length == 0) first++;
        if (first == last && !rows[first].LinkedBefore && !rows[first].LinkedAfter)
            return Surface.CrossParagraph ? "請選取至少兩段譯文" : null;
        if (pending != null) return "請先查詢訂正結果";
        if (string.IsNullOrEmpty(page.JoinsRevision)) return "請重新載入工作稿";
        if (first == last || rows[(first+1)..(last+1)].All(r => r.LinkedBefore))
        {
            while (first > 0 && rows[first].LinkedBefore) first--;
            while (last+1 < rows.Length && rows[last].LinkedAfter) last++;
            if (rows[first].LinkedBefore || rows[last].LinkedAfter) return "請重新載入完整段落";
            plan = new(false,rows[first..(last+1)],page.JoinsRevision);
            return plan.HiddenBoundary ? "插圖或排版分隔，可拆回原段" : $"已合併 {plan.Rows.Length} 段";
        }
        for (int i = first; i <= last; i++)
        {
            var row = rows[i];
            if (row.Tag != "p") return "請避開標題，選取相鄰正文";
            if (row.Status != "selected" || row.Selected == null || string.IsNullOrWhiteSpace(row.Target))
                return $"第 {row.Order} 段尚無完整譯文";
            if (row.LinkedBefore || row.LinkedAfter) return "請先拆回已合併的段落";
            if (i > first && row.BlankLinesBefore > 0) return "段落之間有空行，請縮小範圍";
            if (i > first && (paragraphs[i].Before is {Count:>0} || paragraphs[i-1].After is {Count:>0}))
                return "段落之間有插圖，請縮小範圍";
        }
        plan = new(true,rows[first..(last+1)],page.JoinsRevision);
        return $"已選取 {plan.Rows.Length} 段譯文";
    }

    private void PreviewJoin(object sender,RoutedEventArgs e)
    {
        if (loading || writing || Shade.IsVisible) return;
        GroupSelection(out var plan);
        if (plan == null || plan.Join != (sender == ReaderJoin)) return;
        var rows = plan.Rows;
        static string Text(ReaderLine r) => (r.Target ?? r.Label).TrimEnd('\r','\n');
        var separated = string.Join("\n",rows.Select(Text));
        var joined = string.Concat(rows.Select(Text));
        if (plan.HiddenBoundary)
            joined = string.Concat(rows.Select((r,i) => (i == 0 || r.JoinPrevious ? "" : "\n") + Text(r)));
        ShowSide(plan.Join ? "合併段落" : "拆回原段","目前譯文",plan.Join ? separated : joined,
            plan.Join ? "合併後" : "拆回後",plan.Join ? joined : separated,
            plan.HiddenBoundary ? "部分合併因插圖或排版分隔而暫停顯示，拆回後會清除這組合併設定。" : "");
        SideHeading.Text = $"第 {rows[0].Order} 至 {rows[^1].Order} 段" +
            (plan.Join ? $"會整段合併，共 {rows.Length} 段。" : $"會拆回原來的 {rows.Length} 段。") +
            "只調整譯文排版，保留原文及選稿。";
        joinPreview = plan;
        JoinConfirm.Content = plan.Join ? "確認合併" : "確認拆回";
        JoinConfirm.Visibility = ReaderCancel.Visibility = Visibility.Visible;
        JoinConfirm.Focus();
    }

    private void SetJoinUndo(JoinPlan? plan)
    {
        joinUndo = plan;
        ReaderUndoJoin.Content = plan?.Join == true ? "復原拆段" : "復原合併";
        ReaderUndoJoin.Visibility = Visible(plan != null);
    }
    private async void ConfirmJoin(object sender,RoutedEventArgs e)
    {
        if (joinPreview is {} plan && Shade.IsVisible) await ChangeGrouping(plan,false);
    }
    private async void UndoJoin(object sender,RoutedEventArgs e)
    {
        if (joinUndo is {} plan && !Shade.IsVisible && state.View == ReaderView.Translation) await ChangeGrouping(plan,true);
    }

    private async Task ChangeGrouping(JoinPlan plan,bool reverse)
    {
        if (edition || loading || writing || composing || pending != null || page == null) return;
        writing = true;
        ViewArea.IsEnabled = Side.IsEnabled = false;
        var command = plan.Pending ?? Guid.NewGuid().ToString("N");
        var anchor = new ReaderAnchor(plan.Rows[0].Id,false,0);
        async Task<JoinReceipt?> Receipt()
        {
            var receipt = await SuggestionWindow.CallAsync(host,id,"receipt",
                new { api_version=1,command_id=command },session.Token);
            return receipt.Deserialize<JoinReceipt>(ReadingData.Json);
        }
        try
        {
            JoinReceipt? saved;
            try
            {
                saved = plan.Pending != null ? await Receipt() : await data.Get<JoinReceipt>(new
                {
                    action=plan.Action, chapter=plan.Chapter, joins_revision=plan.Revision, command_id=command,
                    paragraphs=plan.Rows.Select(r => new { id=r.Id, selected=r.Selected, version=r.Version }).ToArray()
                });
            }
            catch (CoreRefusal) { throw; }
            catch (Exception) when (!shut && plan.Pending == null)
            {
                saved = await Receipt();
            }
            if (saved == null || saved.State != "saved" || saved.CommandId != command ||
                saved.Action != plan.Action || saved.Chapter != plan.Chapter ||
                string.IsNullOrEmpty(saved.JoinsRevision) || saved.Changed != plan.Rows.Length-1 ||
                saved.Paragraphs == null || !saved.Paragraphs.SequenceEqual(plan.Rows.Select(r => r.Id)))
                throw new InvalidOperationException();
            Changed = true;
            SetJoinUndo(reverse || plan.HiddenBoundary ? null :
                plan with { Join=!plan.Join,Revision=saved.JoinsRevision,Pending=null });
            HideSide();
            if (!await LoadPage(plan.Chapter,0,anchor) || page.JoinsRevision != saved.JoinsRevision)
                Notice("已儲存分段，但目前頁面有變，請重新核對。");
            else Notice(reverse ? "已復原此次分段變更。" :
                plan.Join ? $"已將 {plan.Rows.Length} 段合併為一段。" : $"已拆回原來的 {plan.Rows.Length} 段。");
        }
        catch (CoreRefusal ex) when (plan.Pending == null)
        {
            if (reverse) Notice(ex.Message);
            else EditFeedback.Text = ex.Message;
        }
        catch (Exception)
        {
            Changed = true;
            // Preserve the selection. A retry can only query this command,
            // never submit the layout change a second time.
            const string message = "尚未確認分段結果，請查詢回執。程式不會重送。";
            if (reverse)
            {
                joinUndo = plan with { Pending=command };
                ReaderUndoJoin.Content = "查詢復原結果";
                Notice(message);
            }
            else
            {
                joinPreview = plan with { Pending=command };
                JoinConfirm.Content = "查詢分段結果";
                EditFeedback.Text = message;
            }
        }
        finally
        {
            writing = false;
            Side.IsEnabled = true;
            ViewArea.IsEnabled = !Shade.IsVisible;
        }
    }
}
