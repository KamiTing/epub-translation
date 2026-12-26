using System;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Threading;

namespace Workshop.Desktop;

internal sealed partial class ReaderWindow
{
    private readonly DispatcherTimer suggestions = new() { Interval = TimeSpan.FromMilliseconds(1100) };
    private JsonObject? suggestion;
    private int suggestionRequest;

    private async void Rename(object sender, RoutedEventArgs e)
    {
        if (edition || loading || writing || !await FlushDocument() || !canEdit || !RenameText.IsEnabled ||
            SelectedRange is not {} a || LineAt(a) is not {} row) return;
        try
        {
            var box = new KnowledgeWindow(host,id,row.Chapter,row.Id,row.Unit,
                row.Target!.Substring(a.Start,a.Length),a.Start,a.Length,labels) { Owner=this };
            box.ShowDialog();
            if (box.Changed)
            {
                Changed = true;
                await ReloadToc();
            }
            var place = box.Destination;
            if (place?.Paragraph != null)
                await LoadPage(place.Value.Chapter,0,new ReaderAnchor(place.Value.Paragraph,false,0));
            else if (box.Changed)
            {
                var target = box.SelectionAfter is {} p ? new ReaderAnchor(row.Id,false,p.Start,p.Length) :
                    new ReaderAnchor(row.Id,false,0);
                await LoadPage(row.Chapter,0,target);
            }
            else FocusPage();
        }
        catch (Exception ex) { Failure(ex); }
    }

    private async void CheckSuggestion(object? sender,EventArgs e)
    {
        if (!shut && !writing && !loading && !Shade.IsVisible && !Paused) await ReadSuggestion();
    }
    private async Task<bool> ReadSuggestion()
    {
        if (edition || shut) return false;
        int serial = ++suggestionRequest;
        suggestions.Stop();
        try
        {
            var latest = await SuggestionWindow.ReadAsync(host,id,session.Token);
            if (shut || serial != suggestionRequest) return false;
            string status = latest["state"]!.ToString();
            suggestion = status == "none" ? null : latest;
            ReaderSuggestion.Content = status switch
            {
                "running" => "局部重譯中…",
                "ready" => "比較重譯建議",
                "stale" => "重譯已過期",
                _ => "查看重譯結果"
            };
            ReaderSuggestion.Visibility = Visible(suggestion != null);
            suggestions.IsEnabled = status == "running";
            return true;
        }
        catch (Exception)
        {
            if (!shut && serial == suggestionRequest)
            {
                ReaderSuggestion.Content = "重新查詢局部重譯";
                ReaderSuggestion.Visibility = Visibility.Visible;
            }
            return false;
        }
    }
    private async void Rewrite(object sender,RoutedEventArgs e) => await Suggest(true);
    private async void ShowSuggestion(object sender,RoutedEventArgs e) => await Suggest(false);
    private async Task Suggest(bool create)
    {
        if (edition || loading || writing || document == null || !await FlushDocument() || create && !canSuggest) return;
        writing = true;
        ViewArea.IsEnabled = false;
        try
        {
            if (!await ReadSuggestion())
            {
                Notice("無法核對局部重譯狀態，請先查詢結果。");
                return;
            }
            bool existing = !create || suggestion?["state"]?.ToString() is "running" or "ready";
            if (existing && suggestion == null) return;
            JsonObject? spec = null;
            if (!existing)
            {
                var a = SelectedRange!;
                spec = SpanSpec(LineAt(a)!,a);
                spec["profile"]=profiles.Profiles()["understanding"]!.DeepClone();
                spec["instruction"]="";
            }
            suggestions.Stop();
            var box = new SuggestionWindow(host,id,profiles,spec,existing ? suggestion : null,labels) { Owner=this };
            box.ShowDialog();
            SentSuggestion = true;
            if (box.Applied is {} receipt) await Applied(receipt,false);
            await ReadSuggestion();
        }
        catch (Exception ex) { Failure(ex); }
        finally { writing = false; ViewArea.IsEnabled = true; FocusPage(); }
    }
}
