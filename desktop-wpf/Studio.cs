using System;
using System.Threading.Tasks;
using System.Windows;

namespace Workshop.Desktop;

public partial class MainWindow
{
    private ModelSettings? settings;
    private WorkflowPanel? workflow;
    private EditorPanel? editor;
    private bool navigating, compact, exitAfterPause, pauseConfirmed;

    private void Configure(object sender, RoutedEventArgs e)
    {
        if (navigating || settings == null || !connected) return;
        if (!settings.Edit(this)) return;
        ConfigureModels.ToolTip = settings.Summary;
        workflow?.ModelsChanged();
    }

    private async void Import(object sender, RoutedEventArgs e)
    {
        if (navigating || !connected || host == null) return;
        var dialog = new ImportWindow(host) { Owner = this };
        if (dialog.ShowDialog() != true) return;
        openingImport = true;
        try { await OpenImportedBookAsync(host, dialog.BookId); }
        finally
        {
            openingImport = false;
            FinishDeferredClose();
        }
    }

    private async Task OpenImportedBookAsync(CoreHost core, string bookId)
    {
        navigating = true;
        Workspace.IsEnabled = Navigation.IsEnabled = ConfigureModels.IsEnabled = false;
        try
        {
            model.Load(await LibraryCatalog.LoadAsync(core, lifetime.Token));
            model.Navigate(true);
            model.Open(model.Project(bookId));
            DetailView.ScrollToHome();
        }
        catch (Exception)
        {
            ShowError("無法更新書目", "請重新開啟書庫確認剛匯入的工作稿，避免重複匯入。");
            return;
        }
        finally
        {
            Workspace.IsEnabled = Navigation.IsEnabled = ConfigureModels.IsEnabled = true;
            navigating = false;
        }
        await EnterStudioAsync();
    }

    private async void OpenProject(object sender, RoutedEventArgs e) => await EnterStudioAsync();

    private async Task EnterStudioAsync(ReaderChapter? startChapter = null)
    {
        if (navigating || host == null || settings == null || !connected ||
            model.Selected is not { Project: true } row || editor != null) return;
        navigating = openingStudio = true;
        SetReadingAvailability(false);
        try
        {
            var view = editor = new EditorPanel();
            var panel = workflow = new WorkflowPanel();
            view.ContextOwner = panel;
            WorkSlot.Child = panel;
            EditorSlot.Content = view;
            StudioTitle.Text = row.Title;
            StudioTitle.ToolTip = row.Title;
            Workspace.Visibility = Navigation.Visibility = Visibility.Collapsed;
            Studio.Visibility = StudioBack.Visibility = Visibility.Visible;
            SetPanel(ActualWidth >= 1080);
            view.SelectionChanged += ForwardSelection;
            AttachTools(view, panel);
            view.Saved += AfterSave;
            panel.StateChanged += WorkChanged;
            panel.BusyChanged += SetReadingAvailability;
            panel.Bind(host, row.Book.Id, settings, () => !navigating && !view.Dirty && !view.Busy && !suggesting);
            await view.BindAsync(host, row.Book.Id, startChapter);
            await panel.RefreshAsync();
            await ReadSuggestionAsync();
        }
        catch (Exception)
        {
            ReleaseStudio();
            if (startChapter != null && connected)
            {
                Workspace.Visibility = Navigation.Visibility = Visibility.Visible;
                CloseContents();
                ReaderMessage("章節或工作稿已變更，請重新展開目錄選章。");
            }
            else ShowError("無法開啟工作區", "請重新啟動後核對工作稿及書庫版本。");
        }
        finally
        {
            navigating = openingStudio = false;
            SetReadingAvailability(workflow?.Busy == true);
            FinishDeferredClose();
        }
    }

    private void ForwardSelection(System.Text.Json.Nodes.JsonObject selection, int chapter, string language)
    {
        if (editor == null || workflow == null) return;
        workflow.Labels = editor.Labels;
        workflow.SetSelection(selection, chapter, language);
    }

    private void WorkChanged()
    {
        if (editor != null && !navigating) _ = UpdateEditorAsync(editor);
    }

    private void AfterSave()
    {
        workflow?.ModelsChanged(); // The previous confirmation is bound to the old draft.
        RefreshTools();
        if (workflow != null && !navigating) _ = workflow.RefreshAsync();
    }

    private void FitStudio(object sender, SizeChangedEventArgs e)
    {
        var small = ActualWidth < 1080;
        if (compact != small)
        {
            compact = small;
            SetPanel(!small || (workflow?.Busy ?? false));
        }
        WorkSlot.Width = PanelWidth;
    }

    private double PanelWidth => compact ? Math.Max(350, Studio.ActualWidth - 14) :
        Math.Clamp(Studio.ActualWidth * .305, 350, 430);

    private void SetPanel(bool show)
    {
        ToggleWork.Content = compact ? (show ? "返回章段編輯" : "開啟翻譯面板") :
            (show ? "收起翻譯面板" : "顯示翻譯面板");
        WorkSlot.Visibility = show ? Visibility.Visible : Visibility.Collapsed;
        // Narrow screens switch between the two panels. Never cover editable text.
        EditorSlot.Visibility = show && compact ? Visibility.Collapsed : Visibility.Visible;
        WorkSlot.Width = PanelWidth;
    }

    private void TogglePanel(object sender, RoutedEventArgs e) => SetPanel(!WorkSlot.IsVisible);

    private async Task<bool> MayLeaveAsync(bool exit)
    {
        if (navigating || workflow == null || editor == null) return false;
        if (suggesting)
        {
            Hint("局部重譯尚在執行。可等候結果，或在上方「局部重譯中」停止工作。");
            return false;
        }
        if (workflow.Busy && !pauseConfirmed)
        {
            exitAfterPause = exit;
            LeaveHint.Text = "工作尚未停妥。離開前會先要求暫停，確認進度已保存。";
            SafeLeave.Content = exit ? "暫停並關閉" : "暫停並返回";
            LeaveChoice.Visibility = Visibility.Visible;
            SetPanel(true);
            Stay.Focus();
            return false;
        }
        navigating = true;
        pauseConfirmed = false;
        LeaveChoice.Visibility = Visibility.Collapsed;
        try
        {
            if (compact && editor.Dirty) SetPanel(false);
            if (!await editor.PrepareCloseAsync()) return false;
            Studio.IsEnabled = ConfigureModels.IsEnabled = false;
            var ready = await workflow.PrepareCloseAsync();
            if (!ready) SetPanel(true);
            return ready;
        }
        finally
        {
            navigating = false;
            Studio.IsEnabled = ConfigureModels.IsEnabled = true;
        }
    }

    private void KeepWorking(object sender, RoutedEventArgs e) => LeaveChoice.Visibility = Visibility.Collapsed;

    private void PauseThenLeave(object sender, RoutedEventArgs e)
    {
        pauseConfirmed = true;
        if (exitAfterPause) Close();
        else BackFromStudio(sender, e);
    }

    private void ReleaseStudio()
    {
        if (editor != null && workflow != null)
        {
            DetachTools(editor,workflow);
            editor.SelectionChanged -= ForwardSelection;
            editor.Saved -= AfterSave;
            workflow.StateChanged -= WorkChanged;
            workflow.BusyChanged -= SetReadingAvailability;
        }
        workflow?.Dispose();
        editor?.Dispose();
        workflow = null;
        editor = null;
        WorkSlot.Child = null;
        EditorSlot.Content = null;
        Studio.Visibility = StudioBack.Visibility = LeaveChoice.Visibility = Visibility.Collapsed;
    }

    private async void BackFromStudio(object sender, RoutedEventArgs e)
    {
        if (!connected || host == null || !await MayLeaveAsync(false)) return;
        navigating = true;
        var source = returnReader;
        ReaderBack(null);
        ReleaseStudio();
        try
        {
            model.Load(await LibraryCatalog.LoadAsync(host, lifetime.Token));
            Workspace.Visibility = Navigation.Visibility = Visibility.Visible;
            if (source is {} prior && model.FindBook(prior.Edition,prior.Id) is {} row)
            {
                model.Open(row);
                navigating = false;
                await OpenReaderAsync(row,null);
                return;
            }
            OpenStudio.Focus();
        }
        catch (Exception)
        {
            ShowError("無法更新書目", "請關閉後再開啟，進度會從書庫重新讀取。");
        }
        finally { navigating = false; }
    }
}
