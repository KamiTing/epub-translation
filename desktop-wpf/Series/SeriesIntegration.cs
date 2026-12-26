using System;
using System.Threading.Tasks;
using System.Windows;

namespace Workshop.Desktop;

public partial class MainWindow
{
    private async void ShowSeries(object sender, RoutedEventArgs e)
    {
        if (navigating || host == null || settings == null || !connected || editor != null) return;
        var hub = new SeriesHubWindow(host, settings, model.Selected?.Book) { Owner = this };
        hub.ShowDialog();
        if (hub.Catalog == null || !connected) return;
        model.Load(hub.Catalog);
        ConfigureModels.ToolTip = settings.Summary;
        if (hub.BookId == null || model.FindBook(false, hub.BookId) is not { } row) return;
        model.Navigate(true);
        model.Open(row);
        DetailView.ScrollToHome();
        await EnterStudioAsync();
        if (hub.Destination is { } point && editor != null) await GoToResult(point);
    }

    private async void SearchVolumeClick(object sender, RoutedEventArgs e)
    {
        if (!ToolReady() || model.Selected is not { } row || editor == null || host == null) return;
        var here = editor.Anchor;
        var panel = new SeriesLookupWindow(host, row.Book.Id, row.Title,
            here.Chapter < 0 ? null : here.Chapter, here.Paragraph == "" ? null : here.Paragraph,
            editor.Labels) { Owner = this };
        panel.ShowDialog();
        if (panel.Destination is { } point && ToolReady()) await GoToResult(point);
    }

    private async Task GoToResult((int Chapter,string Paragraph,string Unit) point)
    {
        if (editor == null || navigating) return;
        navigating = true;
        try
        {
            if (!await editor.GoToAsync(point.Chapter, point.Paragraph, point.Unit))
                Hint("段落位置已變更，請重新搜尋。");
        }
        catch (Exception) { Hint("無法開啟這一段，請重新搜尋。"); }
        finally { navigating = false; }
    }
}
