using System;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;

namespace Workshop.Desktop;

public partial class MainWindow
{
    private (bool Edition,string Id)? returnReader;
    private void ShowReaderRecovery()
    {
        bool pending = host != null && model.Selected is { Project: true } row &&
            System.IO.File.Exists(System.IO.Path.Combine(host.LibraryRoot, "desktop-reading",
                $"work-{row.Book.Id}.reader-pending"));
        ReadingRecoveryNotice.Visibility = pending ? Visibility.Visible : Visibility.Collapsed;
        ReadWork.Content = pending ? "試讀工作稿　·　核對修改" : "試讀工作稿";
    }

    private bool openingStudio, returningFromReader, closeOnReturn;
    private void SetReadingAvailability(bool busy)
    {
        ReadStudio.IsEnabled = PublishBook.IsEnabled = !busy && !openingStudio;
        if (openingStudio)
        {
            ReadStudio.ToolTip = PublishBook.ToolTip = "正在載入章段與工作狀態…";
            return;
        }
        const string wait = "工作還在處理或保存中，完成或安全暫停後即可使用。";
        ReadStudio.ToolTip = busy ? wait : "從目前段落試讀工作稿（Ctrl＋R）";
        PublishBook.ToolTip = busy ? wait : "預檢選卷範圍並建立唯讀成品";
        if (!busy && StudioHint.Text.StartsWith("請先等候工作完成或暫停，",StringComparison.Ordinal)) Hint("");
    }
    private void ReaderBack((bool Edition,string Id)? source)
    {
        returnReader = source;
        string text = source == null ? "返回書目" : source.Value.Edition ? "回到成品" : "回到試讀";
        StudioBackLabel.Text = text;
        StudioBack.ToolTip = text + "（Alt＋←）";
        AutomationProperties.SetName(StudioBack,text);
    }
    private void ReaderMessage(string message)
    {
        if (editor != null) Hint(message);
        else
        {
            LibraryNotice.Text = message;
            LibraryNotice.Visibility = message.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
        }
    }
    private async void SaveEditionCopy(object sender,RoutedEventArgs e)
    {
        if (!connected || navigating || host == null || model.Selected is not {ReadableEdition:true} row) return;
        navigating = true;
        try
        {
            ReaderMessage("");
            if (await PublishWindow.SaveCopyAsync(this,host,row.Book.Id,row.Title))
                ReaderMessage("已另存 EPUB，書庫中的成品仍保留。");
        }
        catch (Exception) { ReaderMessage("無法另存 EPUB，請選擇書庫以外的新檔案。"); }
        finally { navigating = false; }
    }

    private async void Publish(object sender,RoutedEventArgs e)
    {
        if (!ToolReady() || model.Selected is not {Project:true} row || host == null || editor == null) return;
        ShowReaderRecovery();
        if (ReadingRecoveryNotice.Visibility == Visibility.Visible)
        {
            Hint("尚有閱讀中的修改，請先按「試讀」核對，再預覽匯出。");
            return;
        }
        if (workflow?.Busy == true || suggesting)
        {
            Hint("請先等候工作完成或暫停，再檢查匯出範圍。");
            return;
        }
        navigating = true;
        try
        {
            var box = new PublishWindow(host,row.Book.Id,row.Title,editor.Anchor.Chapter,editor.Labels) {Owner=this};
            box.ShowDialog();
            if (box.Destination is {} d)
            {
                if (compact) SetPanel(false);
                if (!await editor.GoToAsync(d.Chapter,d.Paragraph,d.Unit))
                    Hint("此段的位置已變更，請重新檢查範圍。");
            }
            if (box.CreatedEditionId is {} eid)
            {
                model.Load(await LibraryCatalog.LoadAsync(host,lifetime.Token));
                Hint("成品已保存。之後可從「書庫」的「成品」分頁閱讀或另存 EPUB。");
                if (box.ReadCreated && model.FindBook(true,eid) is { ReadableEdition:true } edition)
                {
                    navigating = false;
                    await OpenReaderAsync(edition,null);
                }
            }
        }
        catch (Exception) { Hint("無法核對匯出狀態。請先回書庫查看成品，再決定是否重新匯出。"); }
        finally { navigating = false; }
    }

    private async void StartReading(object sender,RoutedEventArgs e)
    {
        if (model.Selected is not {} row || editor != null && !ToolReady()) return;
        ReadingTarget? from = null;
        if (editor != null)
        {
            if (workflow?.Busy == true)
            {
                Hint("請先等候工作完成或暫停，再從目前段落試讀。");
                return;
            }
            var a = editor.Anchor;
            var basis = editor.SelectionBasis;
            if (a.Paragraph.Length != 0)
                from = new(row.Book.Id,a.Chapter,a.Paragraph,a.Unit,a.Start,a.Length,basis.Selected,basis.Version);
        }
        await OpenReaderAsync(row,from);
    }

    private async Task OpenReaderAsync(BookRow row,ReadingTarget? start,ReaderChapter? startChapter = null)
    {
        if (!connected || navigating || host == null || settings == null || row.Edition && !row.ReadableEdition) return;
        navigating = true;
        try
        {
            ReaderMessage("");
            bool studio = editor != null;
            var reader = new ReaderWindow(host,row,settings,start,studio) { Owner=this, StartChapter=startChapter };
            reader.ShowDialog();
            returningFromReader = true;
            ShowReaderRecovery();
            if (!connected || exiting) return;
            if (reader.Changed)
            {
                if (editor != null)
                {
                    workflow?.ModelsChanged();
                    await editor.RefreshAsync();
                    if (workflow != null) await workflow.RefreshAsync();
                    RefreshTools();
                }
                else model.Load(await LibraryCatalog.LoadAsync(host,lifetime.Token));
            }
            if (editor != null && (reader.SentSuggestion || reader.Changed)) await ReadSuggestionAsync();
            if (reader.Destination is not {} d)
            {
                if (studio) ReadStudio.Focus();
                else (row.Edition ? ReadEdition : ReadWork).Focus();
                return;
            }
            if (model.FindBook(false,d.Book) is not {} book || studio && model.Selected?.Book.Id != d.Book)
            {
                ReaderMessage("找不到可核對的工作稿，書庫中的成品仍可閱讀。");
                return;
            }
            if (!studio)
            {
                model.Open(book);
                navigating = false;
                await EnterStudioAsync();
                navigating = true;
                if (editor == null) return;
            }
            if (!studio || row.Edition) ReaderBack((row.Edition,row.Book.Id));
            if (compact) SetPanel(false);
            if (!await editor!.GoToAsync(d.Chapter,d.Id,d.Unit,d.Start,d.Length,d.Selected,d.Version))
                Hint("原位置或稿件已變更，請核對目前的章段。");
        }
        catch (Exception) { ReaderMessage("無法開啟閱讀位置。請重新整理書目，核對來源及版本。"); }
        finally
        {
            navigating = returningFromReader = false;
            if (closeOnReturn)
            {
                closeOnReturn = false;
                if (!exiting && IsLoaded) _ = Dispatcher.InvokeAsync(Close);
            }
        }
    }
}
