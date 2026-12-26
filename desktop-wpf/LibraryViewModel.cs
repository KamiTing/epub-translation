using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Linq;

namespace Workshop.Desktop;

// Display counts refer to selected translation units, not translated paragraphs,
// completed reviews or human approvals. Reading editions have their own status.
internal sealed class BookRow(LibraryItem item)
{
    public LibraryItem Book { get; } = item;
    public string Title => Book.Title;
    public bool Pending => Book.Pending > 0;
    public bool Edition => Book.IsEdition;
    public bool ReadableEdition => Edition && Book.EditionState == "ready";
    public bool Project => !Edition;
    public bool HasContents => Project || ReadableEdition;
    public string Language => Book.Language switch
    {
        "ja" => "日文", "zh-Hans" => "簡體中文", "zh-Hant" => "繁體中文",
        "mixed" => "混合語言", _ => "語言未確認"
    };
    public string Series => string.Join("  ·  ", new[] { Book.SeriesTitle, Book.VolumeLabel }
        .Where(s => s.Length != 0));
    public string Subtitle => Edition ? "唯讀成品" + (Series == "" ? "" : $"  ·  {Series}")
        : (Series == "" ? "獨立作品" : Series) + $"  ·  {Language}";
    public string Progress => Edition ? Book.EditionState switch
    {
        "ready" => "已建立", "creating" => "建立中", "failed" => "建立失敗", _ => "狀態未知"
    } : $"已選稿  {Book.Done:N0} / {Book.Total:N0} 區塊";
    public string Alert => Pending ? $"待人工驗證 {Book.Pending:N0} 項" : "";
    public string Readout => string.Join("，", new[] { Title, Subtitle, Alert, Progress }.Where(s => s.Length > 0));
    public string Origin => Edition ? (Book.ProjectTitle == "" ? "找不到來源工作稿" : Book.ProjectTitle)
        : Series == "" ? "獨立作品" : Series;
    public string Scope => string.Join("  ·  ", new[] { Book.VolumeTitle, Book.EditionName }
        .Where(s => s.Length > 0 && s != Title).Distinct());
    public string Verification => Pending ? Alert : "目前沒有待人工驗證的項目";
    public string Added => Book.Created is > 0 and <= 253402214399
        ? DateTimeOffset.FromUnixTimeSeconds(Book.Created).ToLocalTime().ToString("yyyy / MM / dd") : "未知";

    // Stable decorative spines, never presented as the publisher's artwork.
    public int Tint => Title.Aggregate(0, (sum, ch) => (sum * 7 + ch) % 5);
}

internal sealed class LibraryViewModel : INotifyPropertyChanged
{
    private LibraryCatalog? catalog;
    private string query = "";
    private bool library, pending, editions;
    private readonly Dictionary<(bool, string), BookRow> rows = new();
    private IReadOnlyList<BookRow> recent = [];
    private readonly Stack<BookRow> path = new();

    public event PropertyChangedEventHandler? PropertyChanged;
    private void Notify() => PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(null));
    public bool Home => !library;
    public bool Library => library;
    public bool Browsing => Selected == null;
    public bool Detail => Selected != null;
    public BookRow? Selected => path.TryPeek(out var book) ? book : null;
    public string ReturnLabel => path.Count > 1 ? "返回上一筆" : Home ? "回首頁" : "返回書庫";
    public IReadOnlyList<BookRow> Related { get; private set; } = [];
    public bool HasRelated => Related.Count > 0;
    public string RelatedTitle => Selected?.Edition == true ? "來源工作稿" : "這本書的成品";
    public bool Projects => !editions;
    public bool Editions => editions;
    public string SearchText
    {
        get => query;
        set { if (query != value) { query = value; Refresh(); } }
    }
    public bool PendingOnly
    {
        get => pending;
        set { if (pending != value) { pending = value; Refresh(); } }
    }
    public bool HasInput => query.Length != 0;
    public bool Filtered => HasInput || (Projects && pending);
    public bool Empty => Results.Count == 0;
    public bool HasResults => !Empty;
    public string EmptyTitle => Home || (!Filtered && Projects && catalog?.Projects.Count == 0)
        ? "書庫裡還沒有工作稿" : Editions && !Filtered ? "還沒有成品" : "找不到符合條件的書";
    public string EmptyHelp => Filtered && Library
        ? (pending && Projects ? "取消待人工驗證篩選，或改用其他書名搜尋。" : "換個關鍵字，或清除搜尋查看全部。")
        : Editions ? "匯出後的成品會列在這裡。" : "從書庫匯入 EPUB 或 TXT，選好段落再開始翻譯。";
    public string Summary { get; private set; } = "";
    public string PendingSummary { get; private set; } = "";
    public bool HasPending { get; private set; }
    public string ProjectTab { get; private set; } = "工作稿";
    public string EditionTab { get; private set; } = "成品";
    public IReadOnlyList<BookRow> Results { get; private set; } = [];

    public void Load(LibraryCatalog value)
    {
        var location = path.Reverse().Select(row => (row.Edition, row.Book.Id)).ToArray();
        path.Clear();
        rows.Clear();
        catalog = value;
        foreach (var item in value.Projects.Concat(value.Editions))
            rows.Add((item.IsEdition, item.Id), new BookRow(item));
        recent = value.Projects.Take(4).Select(Row).ToArray();
        int needsReview = value.Projects.Count(b => b.Pending > 0);
        HasPending = needsReview > 0;
        Summary = $"{value.Projects.Count:N0} 本工作稿　·　{value.Editions.Count:N0} 份成品";
        PendingSummary = $"待人工驗證  {needsReview:N0} 本";
        foreach (var key in location)
            if (rows.TryGetValue(key, out var row)) path.Push(row);
        ShowDetail();
        Refresh();
    }

    public BookRow Project(string id) => rows[(false, id)];
    public BookRow? FindBook(bool edition, string id) => rows.GetValueOrDefault((edition, id));

    private BookRow Row(LibraryItem item) => rows[(item.IsEdition, item.Id)];

    private void Refresh(bool autoTab = false)
    {
        if (catalog == null) return;
        if (Home) Results = recent;
        else
        {
            var drafts = catalog.Search(query, pending, false);
            var published = catalog.Search(query, false, true);
            if (autoTab && drafts.Count == 0 && published.Count != 0) editions = true;
            ProjectTab = $"工作稿  {drafts.Count:N0}";
            EditionTab = $"成品  {published.Count:N0}";
            Results = (editions ? published : drafts).Select(Row).ToArray();
        }
        Notify();
    }

    public void Navigate(bool toLibrary, bool keepQuery = false, bool pendingOnly = false)
    {
        path.Clear();
        library = toLibrary;
        if (!keepQuery) query = "";
        pending = pendingOnly;
        editions = false;
        Refresh(keepQuery);
    }

    public void ShowEditions(bool value)
    {
        editions = value;
        Refresh();
    }

    public void Clear()
    {
        query = "";
        pending = false;
        Refresh();
    }

    public void Open(BookRow row)
    {
        if (row == Selected || catalog == null) return;
        // A source and its edition link to each other. Reuse the earlier
        // location instead of growing a navigation stack in a loop.
        if (path.Contains(row))
            while (path.Peek() != row) path.Pop();
        else path.Push(row);
        ShowDetail();
    }

    public BookRow Back()
    {
        var last = path.Pop();
        ShowDetail();
        return last;
    }

    public void BackToSearch()
    {
        path.Clear();
        ShowDetail();
    }

    private void ShowDetail()
    {
        var selected = Selected;
        Related = selected == null || catalog == null ? [] :
            (selected.Edition ? catalog.Projects : catalog.Editions)
                .Where(b => b.ProjectId == selected.Book.ProjectId && b.ProjectId.Length > 0)
                .Select(Row).ToArray();
        Notify();
    }
}
