using System;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;

namespace Workshop.Desktop;

internal sealed partial class ReaderWindow
{
    private SourceMatch? link;
    private ReaderLine? origin;
    private int sideVersion;
    private bool canEdit, canSuggest;
    private void WireMenu()
    {
        var menu = Surface.ContextMenu = new ContextMenu();
        void Attach(Button b,string shortcut)
        {
            var item = new MenuItem { Header=b.Content, InputGestureText=shortcut };
            item.Click += (_,_) => b.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            menu.Opened += (_,_) => { item.IsEnabled = b.IsEnabled; item.Visibility = b.Visibility; };
            menu.Items.Add(item);
        }
        if (!edition)
        {
            Attach(InspectText,"Ctrl+K");
            Attach(ReaderJoin,"");
            Attach(ReaderSplit,"");
            Attach(CorrectText,"F2");
            Attach(RewriteText,"");
            Attach(RenameText,"");
        }
        Attach(ReaderCopy,"Ctrl+C");
        Attach(BookmarkButton,"Ctrl+D");
        Attach(ReaderStudio,"");
    }

    private void UpdateSelection()
    {
        if (redrawing) return;
        var a = SelectedRange;
        var r = LineAt(a);
        bool any = Surface.SelectedText.Length > 0;
        bool single = !edition && document != null && batches.Count == 0 &&
            a is { IsSource:false, Length: > 0 and <= 4000 } &&
            r is { Editable:true, Target:not null } && Valid(r.Target,a);
        canEdit = single;
        canSuggest = single && !r!.Locked;
        CorrectText.IsEnabled = single;
        RewriteText.IsEnabled = canSuggest;
        RenameText.IsEnabled = single && a!.Length <= 200;
        InspectText.IsEnabled = !edition && LineAt(Here) != null;
        InspectText.Visibility = RenameText.Visibility = RewriteText.Visibility = Visible(!edition);
        CorrectText.Visibility = Visible(!edition && !Inline && document != null);
        ReaderCopy.IsEnabled = any;
        var grouping = UpdateJoinButtons();
        SelectionLabel.Text = edition ? "唯讀成品" : grouping ?? (Inline && batches.Count > 0 ? "正在儲存…" :
            Multiple ? Inline ? "可直接輸入以改寫選文" : "已選取多段" :
            a?.IsSource == true ? "原文" : single ? r!.Locked ? "人工鎖定稿" : "已選取譯文" :
            Inline && a == null ? "已選取換段" : "請至工作區處理");
        SelectionBar.Visibility = Visible(any || ReaderSplit.Visibility == Visibility.Visible);
    }

    private void CopySelected(object sender, RoutedEventArgs e)
    {
        try { if (Surface.SelectedText.Length > 0) Clipboard.SetText(Surface.SelectedText); }
        catch (ExternalException) { Notice("剪貼簿正忙碌，請稍後再複製。"); }
    }

    private void ShowSide(string title, string first, string left, string second, string right, string context)
    {
        sideVersion++;
        JoinConfirm.Visibility = Visibility.Collapsed;
        joinPreview = null;
        OptionsCard.Visibility = Visibility.Collapsed;
        ViewArea.IsEnabled = RestoreChrome.IsEnabled = false;
        Shade.Visibility = Visibility.Visible;
        InputArea.Visibility = ReaderSave.Visibility = ReaderCancel.Visibility = BeginEdit.Visibility =
            ReaderGoWork.Visibility = DiscardChoice.Visibility = Visibility.Collapsed;
        EditFeedback.Text = "";
        SideTitle.Text = title;
        SideHeading.ToolTip = SideHeading.Text = labels.Get(Chapter.Id);
        LeftLabel.Text = first;
        ReferenceText.Text = left;
        RightLabel.Text = second;
        CurrentText.Text = right;
        NeighbourText.Text = context;
        ComparisonScroll.ScrollToTop();
        ReaderCloseSide.Focus();
    }
    private void HideSide()
    {
        sideVersion++;
        joinPreview = null;
        Shade.Visibility = Visibility.Collapsed;
        ViewArea.IsEnabled = RestoreChrome.IsEnabled = true;
        origin = null;
        link = null;
        editing = false;
        pending = null;
        ReaderInput.Clear();
        FocusPage();
    }

    private bool ShowOriginal()
    {
        if (edition || writing || page == null || loading) return false;
        var start = RangeStart ?? Here;
        var end = RangeEnd ?? start;
        int i = Array.FindIndex(page.Items,r => r.Id == start?.Id);
        int j = Array.FindIndex(page.Items,r => r.Id == end?.Id);
        if (i < 0 || j < i) return false;
        string Neighbour(int n) => n < 0 || n >= page.Items.Length ? "" :
            page.Items[n].Target ?? page.Items[n].Source;
        var rows = page.Items[i..(j+1)];
        var context = (i > 0 ? "前一段\n" + Neighbour(i-1) + "\n\n" : "") +
            (j+1 < page.Items.Length ? "後一段\n" + Neighbour(j+1) : "");
        ShowSide("對照原文","原文",string.Join("\n",rows.Select(r=>r.Source)),
            "目前譯文",string.Join("\n",rows.Select(r=>r.Target ?? r.Label)),context);
        if (i == 0 && page.Offset > 0 || j == page.Items.Length-1 && page.Offset+j+1 < page.Total)
            ReadNeighbours(page,i,j,sideVersion);
        BeginEdit.Visibility = Visible(canEdit && !Inline);
        return true;
    }

    // The 40-paragraph display window is not a chapter boundary. Fetch only
    // the one adjacent paragraph on each missing side on demand, without art.
    private async void ReadNeighbours(ReaderPage at,int first,int last,int version)
    {
        async System.Threading.Tasks.Task<string> Read(int index)
        {
            int offset = at.Offset + index;
            if (offset < 0 || offset >= at.Total) return "";
            ReaderLine? row = index >= 0 && index < at.Items.Length ? at.Items[index] :
                (await data.Get<ReaderPage>(new { action="page",chapter=at.Chapter,offset,limit=1 }))
                    .Items.SingleOrDefault(r => r.Order == offset+1);
            if (row?.Order != offset+1) return "";
            return row.Target ?? row.Source;
        }
        try
        {
            string previous = await Read(first-1), next = await Read(last+1);
            if (shut || version != sideVersion || page != at) return;
            NeighbourText.Text = (previous == "" ? "" : "前一段\n"+previous+"\n\n") +
                (next == "" ? "" : "後一段\n"+next);
        }
        catch (Exception)
        {
            if (!shut && version == sideVersion) NeighbourText.Text += "\n暫時無法讀取鄰頁。";
        }
    }

    private async void Inspect(object sender, RoutedEventArgs e)
    {
        if (await FlushDocument()) ShowOriginal();
    }
    private async void GoStudio(object sender, RoutedEventArgs e)
    {
        if (loading || writing || page == null || Shade.IsVisible || !await FlushDocument()) return;
        var a = Here;
        var row = LineAt(a) ?? page.Items.FirstOrDefault();
        if (row == null) return;
        if (!edition)
        {
            bool range = a is { IsSource:false } && row.Status == "selected" && !Multiple &&
                (!Inline || SelectedRange == a);
            Destination = new(id,row.Chapter,row.Id,row.Unit,range ? a!.Start : null,range ? a!.Length : 0,row.Selected,row.Version);
            Close();
            return;
        }
        try
        {
            origin = row;
            ShowSide("核對工作稿","成品原頁",row.Target ?? row.Source,"目前工作稿","正在比對章段…","");
            var result = await data.Get<SourceMatch>(new { action="locate",chapter=row.Chapter,anchor=row.Id });
            if (shut || origin != row || !Shade.IsVisible) return;
            if (!result.Available)
            {
                CurrentText.Text = result.Reason;
                return;
            }
            link = result;
            CurrentText.Text = result.Target ?? "這段目前沒有選稿";
            SideHeading.Text = result.Changed ? "工作稿已變更，請先比較這兩版" : "已核對來源及選稿";
            NeighbourText.Text = "只會開啟工作稿的對應段落。修改工作稿不會更動這本成品。";
            ReaderGoWork.Visibility = Visibility.Visible;
        }
        catch (Exception) { if (!shut && origin == row) CurrentText.Text = "無法核對來源，請由書庫開啟工作稿。"; }
    }

    private async void ConfirmSource(object sender, RoutedEventArgs e)
    {
        if (writing || !edition || link == null || origin == null) return;
        writing = true;
        ReaderGoWork.IsEnabled = false;
        try
        {
            var check = await data.Get<SourceMatch>(new { action="locate",chapter=origin.Chapter,anchor=origin.Id });
            if (check != link || !check.Available)
                throw new InvalidOperationException();
            Destination = new(check.Book,check.Chapter,check.Id,check.Unit,Selected:check.Selected,Version:check.Version);
        }
        catch (Exception)
        {
            ReaderGoWork.Visibility = Visibility.Collapsed;
            EditFeedback.Text = "工作稿可能已變更。請回原句再核對一次。";
        }
        finally { writing = false; ReaderGoWork.IsEnabled = true; }
        if (Destination != null) Close();
    }
}
