using System;
using System.IO;
using System.Linq;
using System.Windows;
using System.Windows.Controls;

namespace Workshop.Desktop;

public partial class MainWindow
{
    // Load only the chosen table of contents. A published edition has its own
    // frozen titles, order and anchors, even if its project no longer exists.
    private sealed record ContentsItem(BookRow Owner, ReaderChapter Chapter, string Title,
        string Detail, string SearchKey, string Readout)
    {
        public bool CanEdit => Owner.Project && Chapter.Total > 0;
        public string ReadText => Owner.Edition ? "閱讀" : "試讀";
        public string ReadName => ReadText + "　" + Readout;
        public string EditName => "開啟翻譯　" + Readout;
    }

    private BookRow? contentsOwner;
    private ContentsItem[] contents = [];
    private int contentsRequest;

    private void CloseContents()
    {
        contentsRequest++;
        contentsOwner = null;
        contents = [];
        ShelfPanel.Visibility = Visibility.Collapsed;
        ShelfToggle.Content = "展開章節目錄";
        ShelfChapters.ItemsSource = null;
        ShelfQuery.Clear();
    }

    private async void ToggleContents(object sender, RoutedEventArgs e)
    {
        if (contentsOwner != null) { CloseContents(); return; }
        if (navigating || !connected || exiting || host == null || model.Selected is not { } owner ||
            (owner.Edition && !owner.ReadableEdition)) return;
        ReaderMessage("");
        int request = ++contentsRequest;
        contentsOwner = owner;
        ShelfToggle.Content = "收起章節目錄";
        ShelfPanel.Visibility = Visibility.Visible;
        ShelfQuery.IsEnabled = false;
        ShelfCount.Text = "正在讀取目錄…";
        try
        {
            var data = new ReadingData(host, owner.Book.Id, owner.Edition, lifetime.Token);
            var toc = await data.Get<ReaderToc>(new { action = "toc" });
            if (request != contentsRequest || exiting || !connected || model.Selected != owner) return;
            if (toc.Chapters is not { Length: > 0 } ||
                toc.Chapters.Any(c => string.IsNullOrWhiteSpace(c.ChapterId)))
                throw new InvalidDataException();
            var labels = ChapterLabels.From(toc.Chapters.Select(c => (c.Id, c.Title)));
            contents = toc.Chapters.Select(c =>
            {
                string title = labels.Title(c.Id);
                string detail = string.Join("　·　", new[] { c.Volume, labels.PositionHint(c.Id) }
                    .Where(s => !string.IsNullOrWhiteSpace(s) && s != "全卷"));
                return new ContentsItem(owner, c, title, detail, LibraryItem.Key(title) + "\n" + LibraryItem.Key(c.Volume ?? ""),
                    detail.Length == 0 ? title : title + "　" + detail);
            }).ToArray();
            ShelfQuery.IsEnabled = true;
            FilterContents();
            ShelfPanel.BringIntoView();
            if (Workspace.IsVisible && !navigating) ShelfQuery.Focus();
        }
        catch (Exception)
        {
            if (request != contentsRequest || exiting || !connected) return;
            CloseContents();
            ReaderMessage("無法讀取這份目錄，請確認檔案仍在書庫，再展開目錄。");
        }
    }

    private void FilterContents()
    {
        if (contentsOwner == null || contents.Length == 0) return;
        string key = LibraryItem.Key(ShelfQuery.Text);
        var matches = key.Length == 0 ? contents : contents.Where(c =>
            c.SearchKey.Contains(key, StringComparison.OrdinalIgnoreCase)).ToArray();
        ShelfChapters.ItemsSource = matches;
        ShelfCount.Text = matches.Length == 0 ? "找不到符合的章節" :
            key.Length == 0 ? $"共 {contents.Length} 章" : $"找到 {matches.Length} 章";
        if (matches.Length > 0) ShelfChapters.ScrollIntoView(matches[0]);
    }

    private void SearchChapters(object sender, TextChangedEventArgs e) => FilterContents();

    private async void ReadShelfChapter(object sender, RoutedEventArgs e)
    {
        if (sender is Button { DataContext: ContentsItem row } &&
            row.Owner == contentsOwner && row.Owner == model.Selected)
            await OpenReaderAsync(row.Owner, null, row.Chapter);
    }

    private async void EditShelfChapter(object sender, RoutedEventArgs e)
    {
        if (sender is Button { DataContext: ContentsItem { CanEdit: true } row } &&
            row.Owner == contentsOwner && row.Owner == model.Selected)
            await EnterStudioAsync(row.Chapter);
    }
}
