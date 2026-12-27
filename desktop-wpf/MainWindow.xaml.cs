using System;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Threading;

namespace Workshop.Desktop;

public partial class MainWindow : Window
{
    private readonly LibraryViewModel model = new();
    private readonly CancellationTokenSource lifetime = new();
    private CoreHost? host;
    private bool exiting, stopped, connected;
    private bool openingImport, closeAfterLoad;

    public MainWindow()
    {
        InitializeComponent();
        DataContext = model;
        model.PropertyChanged += (_, _) =>
        {
            if (contentsOwner != null && model.Selected != contentsOwner) CloseContents();
            ShowReaderRecovery();
        };
        var work = SystemParameters.WorkArea;
        Height = Math.Min(Height, work.Height - 20);
        Width = Math.Min(Width, work.Width - 20);
    }

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(nint window, int key, ref int value, int size);
    protected override void OnSourceInitialized(EventArgs e)
    {
        base.OnSourceInitialized(e);
        int useDarkMode = 1;
        _ = DwmSetWindowAttribute(new WindowInteropHelper(this).Handle, 20, ref useDarkMode, sizeof(int));
    }

    private async void Start(object sender, RoutedEventArgs e)
    {
        Loaded -= Start;
        try
        {
            var preview = await Task.Run(() => Preview.Resolve(Environment.GetCommandLineArgs()[1..]));
            if (exiting) return;
            Title = preview.Installed ? "譯本工房" : "譯本工房　·　獨立書庫";
            ContextLabel.Text = preview.Installed ? "正式書庫" : preview.Sample ? "範例書庫" : "獨立書庫";
            host = new CoreHost(preview.Python, preview.Engine, preview.Library, Preview.Version);
            host.Disconnected += LostConnection;
            await host.StartAsync(lifetime.Token);
            connected = true;
            var catalog = await LibraryCatalog.LoadAsync(host, lifetime.Token);
            if (exiting || !connected) return;
            model.Load(catalog);
            settings = new ModelSettings(host, preview.Library);
            ConfigureModels.ToolTip = settings.Summary;
            ConfigureModels.Visibility = Visibility.Visible;
            ContextLabel.ToolTip = $"桌面 {Preview.Version}　核心 {host.CoreVersion}　API {CoreHost.ApiVersion}　書庫 {CoreHost.LibraryVersion}";
            Message.Visibility = Visibility.Collapsed;
            Workspace.Visibility = Navigation.Visibility = Visibility.Visible;
            FocusSearch();
        }
        catch (OperationCanceledException) when (exiting) { }
        catch (CoreHostException failure)
        {
            if (!exiting)
                ShowError(failure.Code == "library_busy" ? "這份書庫已在使用中" : "無法開啟書庫",
                    failure.Code == "library_busy" ? "請回到已開啟的視窗，或關閉該視窗後再試。" : failure.Message);
        }
        catch (Exception)
        {
            if (!exiting) ShowError("無法開啟譯本工房", connected
                ? "書目資料不完整，請關閉視窗並檢查書庫。"
                : "請檢查程式與書庫位置。正式版請從原啟動檔開啟，獨立版僅接受已驗證的副本。");
        }
        if (host != null && !Workspace.IsVisible && !exiting)
            await host.DisposeAsync();
    }

    private void LostConnection() => Dispatcher.InvokeAsync(() =>
    {
        if (exiting) return;
        connected = false;
        if (editor is { Dirty: true })
        {
            ShowError("書庫連線已中斷", "無法確認修改是否已儲存。請先複製下方文字，重開後核對譯稿。");
            RecoveryText.Text = editor.UnsavedText;
            RecoveryText.Visibility = Visibility.Visible;
            CloseNotice.Content = "關閉並捨棄視窗內的文字";
            RecoveryText.Focus();
            RecoveryText.SelectAll();
            return;
        }
        ShowError("書庫連線已中斷", "請關閉視窗後重新啟動譯本工房。");
    });

    private void ShowError(string title, string description)
    {
        Workspace.Visibility = Navigation.Visibility = Studio.Visibility = StudioBack.Visibility =
            ConfigureModels.Visibility = Visibility.Collapsed;
        Headline.Text = title;
        Explanation.Text = description;
        Message.Visibility = CloseNotice.Visibility = Visibility.Visible;
        CloseNotice.Focus();
    }

    private void Dismiss(object sender, RoutedEventArgs e) => Close();

    private void FinishDeferredClose()
    {
        // EnterStudioAsync can be nested inside an import or a return from
        // the reader. Only the outermost navigation may replay the close.
        if (!closeAfterLoad || openingImport || openingStudio || returningFromReader) return;
        closeAfterLoad = false;
        if (!exiting && IsLoaded) _ = Dispatcher.InvokeAsync(Close);
    }

    private async void ClosingWindow(object? sender, CancelEventArgs e)
    {
        if (stopped) return;
        e.Cancel = true;
        if (exiting) return;
        if (navigating)
        {
            // Finish binding first. The replay still goes through MayLeaveAsync,
            // including any draft, IME, or active-work confirmation.
            if (openingImport || openingStudio || returningFromReader) closeAfterLoad = true;
            return;
        }
        if (connected && editor != null && !await MayLeaveAsync(true)) return;
        exiting = true;
        ReleaseStudio();
        lifetime.Cancel();
        Studio.Visibility = StudioBack.Visibility = ConfigureModels.Visibility =
            Workspace.Visibility = Navigation.Visibility = CloseNotice.Visibility = Visibility.Collapsed;
        Headline.Text = "正在關閉書庫…";
        Explanation.Text = "";
        Message.Visibility = Visibility.Visible;
        // WPF disallows a second Close within the same Closing callback.
        await Task.Yield();
        if (host != null)
        {
            host.Disconnected -= LostConnection;
            await host.DisposeAsync();
        }
        lifetime.Dispose();
        stopped = true;
        Application.Current.Shutdown(connected && host?.GracefulShutdown != true ? 2 : 0);
    }

    private static T? Find<T>(DependencyObject view) where T : FrameworkElement
    {
        if (view is T match) return match;
        for (int i = 0; i < VisualTreeHelper.GetChildrenCount(view); i++)
            if (Find<T>(VisualTreeHelper.GetChild(view, i)) is T found) return found;
        return null;
    }

    private void FocusSearch() => Dispatcher.InvokeAsync(() =>
    {
        var editor = Find<TextBox>(model.Home ? HomeSearch : LibrarySearch);
        if (editor?.IsVisible == true) { editor.Focus(); editor.SelectAll(); }
    }, DispatcherPriority.Input);

    private void FocusRow(ListBox list, BookRow row) => Dispatcher.InvokeAsync(() =>
    {
        if (!list.IsVisible || !list.Items.Contains(row)) return;
        list.ScrollIntoView(row);
        list.UpdateLayout();
        if (list.ItemContainerGenerator.ContainerFromItem(row) is ListBoxItem entry)
            Find<Button>(entry)?.Focus();
    }, DispatcherPriority.Input);

    private void RowKey(object sender, KeyEventArgs e)
    {
        if (e.Key is not (Key.Up or Key.Down) || sender is not ListBox list ||
            e.OriginalSource is not Button { DataContext: BookRow row }) return;
        int to = list.Items.IndexOf(row) + (e.Key == Key.Up ? -1 : 1);
        if (to < 0 && model.Browsing) FocusSearch();
        else if (to >= 0 && to < list.Items.Count) FocusRow(list, (BookRow)list.Items[to]);
        e.Handled = true;
    }

    private void GoHome(object sender, RoutedEventArgs e) { model.Navigate(false); FocusSearch(); }
    private void GoLibrary(object sender, RoutedEventArgs e) { model.Navigate(true); FocusSearch(); }
    private void ShowPending(object sender, RoutedEventArgs e) { model.Navigate(true, pendingOnly: true); FocusSearch(); }
    private void ShowProjects(object sender, RoutedEventArgs e) => model.ShowEditions(false);
    private void ShowEditions(object sender, RoutedEventArgs e) => model.ShowEditions(true);
    private void ClearFilters(object sender, RoutedEventArgs e) { model.Clear(); FocusSearch(); }
    private void ClearSearch(object sender, RoutedEventArgs e) { model.SearchText = ""; FocusSearch(); }
    private void SearchKey(object sender, KeyEventArgs e)
    {
        if (e.Key is not (Key.Return or Key.Down)) return;
        e.Handled = true;
        Search(sender, e);
    }

    private void Search(object sender, RoutedEventArgs e)
    {
        if (model.Home) model.Navigate(true, keepQuery: true);
        if (model.HasResults) FocusRow(Results, model.Results[0]);
        else FocusSearch();
    }

    private void Open(object sender, RoutedEventArgs e)
    {
        if (sender is not Button { DataContext: BookRow row }) return;
        LibraryNotice.Visibility = Visibility.Collapsed;
        model.Open(row);
        DetailView.ScrollToHome();
        BackButton.Focus();
    }

    private void GoBack(object sender, RoutedEventArgs e)
    {
        if (!model.Detail) return;
        LibraryNotice.Visibility = Visibility.Collapsed;
        var row = model.Back();
        FocusRow(model.Detail ? Related : Results, row);
    }

    private void Shortcuts(object sender, KeyEventArgs e)
    {
        if (Studio.IsVisible && e.Key == Key.F && Keyboard.Modifiers == ModifierKeys.Control)
        {
            e.Handled = true;
            SearchVolumeClick(sender, e);
            return;
        }
        if (Studio.IsVisible && e.Key == Key.R && Keyboard.Modifiers == ModifierKeys.Control)
        {
            e.Handled = true;
            StartReading(sender,e);
            return;
        }
        if (Studio.IsVisible && e.SystemKey == Key.Left && Keyboard.Modifiers == ModifierKeys.Alt)
        {
            e.Handled = true;
            BackFromStudio(sender, e);
            return;
        }
        if (!Workspace.IsVisible) return;
        if (e.Key == Key.Escape && contentsOwner != null)
        {
            if (ShelfQuery.Text.Length > 0) { ShelfQuery.Clear(); ShelfQuery.Focus(); }
            else { CloseContents(); ShelfToggle.Focus(); }
            e.Handled = true;
            return;
        }
        if (e.Key == Key.F && Keyboard.Modifiers == ModifierKeys.Control)
        {
            if (model.Detail) model.BackToSearch();
            FocusSearch();
        }
        else if (e.Key == Key.Escape || (e.SystemKey == Key.Left && Keyboard.Modifiers == ModifierKeys.Alt))
        {
            if (model.Detail) GoBack(sender, e);
            else if (e.Key == Key.Escape && model.Filtered) ClearFilters(sender, e);
            else if (model.Library) GoHome(sender, e);
            else return;
        }
        else return;
        e.Handled = true;
    }
}
