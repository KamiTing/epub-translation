using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;

namespace Workshop.Desktop;

internal sealed partial class SeriesHubWindow : Window
{
    private sealed record Group(string Id, string Title, int Sources, LibraryItem[] Books, int Total)
    {
        public string Note => (Books.Length == Total ? $"{Total} 卷工作稿" : $"符合 {Books.Length}／{Total} 卷") + $"　·　{Sources} 份來源";
        public override string ToString() => Title;
    }
    private sealed record Volume(LibraryItem Item)
    {
        public string Title => Item.Title;
        public string Note => string.Join("　·　", new[] { Item.VolumeLabel, Item.VolumeTitle, Item.Language,
            Item.Pending > 0 ? $"待人工驗證 {Item.Pending}" : "" }.Where(s => !string.IsNullOrWhiteSpace(s)));
        public override string ToString() => Title;
    }
    private readonly CoreHost host;
    private readonly ModelSettings settings;
    private readonly CancellationTokenSource life = new();
    private Group[] groups = [];
    private string? initial, initialBook;
    private bool ready;
    internal LibraryCatalog? Catalog { get; private set; }
    internal string? BookId { get; private set; }
    internal (int Chapter, string Paragraph, string Unit)? Destination { get; private set; }

    internal SeriesHubWindow(CoreHost host, ModelSettings settings, LibraryItem? book)
    {
        this.host = host;
        this.settings = settings;
        initial = book?.SeriesId;
        initialBook = book?.Id;
        InitializeComponent();
    }

    private async void LoadHub(object sender, RoutedEventArgs e) => await Refresh(initial);
    private void LeaveHub(object? sender, EventArgs e) => life.Cancel();

    private async Task Refresh(string? focus)
    {
        ready = NewBatch.IsEnabled = HubBody.IsEnabled = false;
        try
        {
            var summary = await host.CallAsync("GET", "/library/series", null, life.Token);
            var catalog = await LibraryCatalog.LoadAsync(host, life.Token);
            if (life.IsCancellationRequested) return;
            Catalog = catalog;
            var members = catalog.Projects.ToLookup(b => b.SeriesId);
            groups = summary.EnumerateArray().Select(s =>
            {
                string id = s.GetProperty("id").GetString()!;
                return new Group(id, s.GetProperty("title").GetString()!, s.GetProperty("sources").GetInt32(),
                    members[id].OrderBy(b => b.SeriesOrder).ToArray(), members[id].Count());
            }).ToArray();
            SeriesFilter.Clear();
            ready = NewBatch.IsEnabled = HubBody.IsEnabled = true;
            Populate(focus);
        }
        catch (Exception) { SeriesNote.Text = "無法重新載入系列，請關閉後重開核對已儲存的項目。"; }
    }

    private void Filter(object sender, TextChangedEventArgs e)
    {
        if (ready) Populate((SeriesList.SelectedItem as Group)?.Id);
    }
    private void Populate(string? focus)
    {
        var key = LibraryItem.Key(SeriesFilter.Text);
        var rows = groups.Select(g => LibraryItem.Key(g.Title).Contains(key, StringComparison.OrdinalIgnoreCase)
            ? g : g with { Books = g.Books.Where(b => b.SearchText.Contains(key, StringComparison.OrdinalIgnoreCase)).ToArray() })
            .Where(g => g.Books.Length != 0 || LibraryItem.Key(g.Title).Contains(key, StringComparison.OrdinalIgnoreCase)).ToArray();
        SeriesList.ItemsSource = rows;
        SeriesList.SelectedItem = rows.FirstOrDefault(g => g.Id == focus) ?? rows.FirstOrDefault();
        if (SeriesList.SelectedItem is Group current)
        {
            SeriesList.ScrollIntoView(current);
            Present(current);
        }
        else Present(null);
    }
    private void Pick(object sender, SelectionChangedEventArgs e) => Present(SeriesList.SelectedItem as Group);

    private void Present(Group? g)
    {
        SeriesName.Text = g?.Title ?? (groups.Length == 0 ? "建立第一個系列" : "找不到符合的系列");
        OrganizeSeries.IsEnabled = g != null;
        SeriesSources.IsEnabled = SeriesEvidence.IsEnabled = g is { Sources: > 0 };
        var books = g?.Books.Select(b => new Volume(b)).ToArray() ?? [];
        SeriesBooks.ItemsSource = books;
        var key = LibraryItem.Key(SeriesFilter.Text);
        SeriesBooks.SelectedItem = books.FirstOrDefault(v => v.Item.Id == initialBook && key.Length == 0)
            ?? books.FirstOrDefault(v => v.Item.SearchText.Contains(key, StringComparison.OrdinalIgnoreCase)) ?? books.FirstOrDefault();
        if (SeriesBooks.SelectedItem != null) SeriesBooks.ScrollIntoView(SeriesBooks.SelectedItem);
        SeriesLookup.IsEnabled = SeriesStudio.IsEnabled = books.Length > 0;
        SeriesNote.Text = g == null ? (groups.Length == 0 ? "按「新建系列」加入工作稿、日文原稿或正確譯本。" : "試試其他系列名或卷名。")
            : g.Sources == 0 ? "要對照原稿與正確譯本，請先用「批次整理」加入兩份來源。"
            : books.Length == 0 ? "來源可獨立保存。加入工作稿後，可指定稱呼的適用範圍。"
            : "選卷後可預覽哪些稱呼適用，或開啟工作區繼續翻譯。";
    }
    private void PickVolume(object sender, SelectionChangedEventArgs e)
    {
        if (SeriesBooks.SelectedItem is Volume v) initialBook = v.Item.Id;
    }
    private async void Batch(object sender, RoutedEventArgs e)
    {
        var g = sender == NewBatch ? null : SeriesList.SelectedItem as Group;
        var panel = new SeriesBatchWindow(host, g?.Id, g?.Title) { Owner = this };
        panel.ShowDialog();
        if (panel.Changed) await Refresh(panel.PublishedSeriesId ?? g?.Id);
    }
    private void Sources(object sender, RoutedEventArgs e)
    {
        if (SeriesList.SelectedItem is Group g)
            new SeriesSourcesWindow(host, g.Id, g.Title) { Owner = this }.ShowDialog();
    }
    private async void Evidence(object sender, RoutedEventArgs e)
    {
        if (SeriesList.SelectedItem is not Group g) return;
        var panel = new SeriesEvidenceWindow(host, g.Id, g.Title, settings) { Owner = this };
        panel.ShowDialog();
        if (panel.Changed) await Refresh(g.Id);
    }
    private async void Lookup(object sender, RoutedEventArgs e)
    {
        if (SeriesBooks.SelectedItem is not Volume v) return;
        // A result page may contain many hits from just one of two namesakes.
        // Always resolve duplicates against this work's full directory.
        NewBatch.IsEnabled = HubBody.IsEnabled = false;
        ChapterLabels labels;
        try
        {
            var data = new ReadingData(host, v.Item.Id, false, life.Token);
            var toc = await data.Get<ReaderToc>(new { action = "toc" });
            if (life.IsCancellationRequested || !ReferenceEquals(SeriesBooks.SelectedItem, v)) return;
            labels = ChapterLabels.From(toc.Chapters.Select(c => (c.Id, c.Title)));
        }
        catch (Exception) { SeriesNote.Text = "無法讀取本卷目錄，請重新開啟系列核對。"; return; }
        finally { NewBatch.IsEnabled = HubBody.IsEnabled = true; }
        var panel = new SeriesLookupWindow(host, v.Item.Id, v.Title, null, null, labels) { Owner = this };
        panel.ShowDialog();
        if (panel.Destination is not { } point) return;
        Destination = point;
        Open(sender, e);
    }
    private void Open(object sender, RoutedEventArgs e)
    {
        if (SeriesBooks.SelectedItem is not Volume v) return;
        BookId = v.Item.Id;
        DialogResult = true;
    }
}
