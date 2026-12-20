#nullable enable

using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace Workshop.Desktop;

internal sealed record LibraryItem(
    string Id, string Title, string ProjectId, string ProjectTitle,
    string SeriesId, string SeriesTitle, string VolumeTitle, string VolumeLabel,
    string EditionName, string Language, bool IsEdition, string EditionState,
    int Pending, int Total, int Done, long Created, int SeriesOrder)
{
    // Keep field boundaries so a match cannot span unrelated names.
    internal string SearchText { get; } = string.Join('\n',
        Key(Title), Key(ProjectTitle), Key(SeriesTitle), Key(VolumeTitle), Key(VolumeLabel), Key(EditionName));

    internal static string Key(string value)
    {
        var text = new StringBuilder(value.Length);
        foreach (char c in value.Normalize(NormalizationForm.FormKC))
            if (!char.IsWhiteSpace(c)) text.Append(c);
        return text.ToString();
    }
}

internal sealed class LibraryCatalog
{
    public IReadOnlyList<LibraryItem> Projects { get; }
    public IReadOnlyList<LibraryItem> Editions { get; }

    private LibraryCatalog(List<LibraryItem> projects, List<LibraryItem> editions)
    {
        Projects = projects.AsReadOnly();
        Editions = editions.AsReadOnly();
    }

    public IReadOnlyList<LibraryItem> Search(string query, bool pendingOnly, bool editions)
    {
        var items = editions ? Editions : Projects;
        var key = LibraryItem.Key(query);
        bool filterPending = pendingOnly && !editions;
        if (!filterPending && key.Length == 0) return items;
        var matches = items.Where(item => (!filterPending || item.Pending > 0) &&
            item.SearchText.Contains(key, StringComparison.OrdinalIgnoreCase)).ToArray();
        // For a single series use its shelf order, not the date of the last import.
        if (key.Length > 0 && !editions && matches.Length > 1 && matches[0].SeriesId != "" &&
            matches.All(item => item.SeriesId == matches[0].SeriesId))
            return matches.OrderBy(item => item.SeriesOrder).ToArray();
        return matches;
    }

    public static async Task<LibraryCatalog> LoadAsync(CoreHost host, CancellationToken token)
    {
        // /library already includes every series book. Only this endpoint gives
        // the review counts. The series endpoint only enriches that same row.
        var series = await ReadSeriesAsync(host, token).ConfigureAwait(false);
        var projects = await ReadShelfAsync(host, series, editions: false, token).ConfigureAwait(false);
        var editions = await ReadShelfAsync(host, series, editions: true, token,
            projects.ToDictionary(item => item.Id, StringComparer.Ordinal)).ConfigureAwait(false);
        return new LibraryCatalog(projects, editions);
    }

    private static async Task<List<LibraryItem>> ReadShelfAsync(CoreHost host,
        Dictionary<string, Membership> series, bool editions, CancellationToken token,
        Dictionary<string, LibraryItem>? sources = null)
    {
        var items = new List<LibraryItem>();
        var seen = new HashSet<string>(StringComparer.Ordinal);
        string tab = editions ? "editions" : "projects";
        int offset = 0;
        while (true)
        {
            token.ThrowIfCancellationRequested();
            string path = FormattableString.Invariant($"/library?tab={tab}&offset={offset}&limit=50");
            var page = await host.GetAsync<Page>(path, token).ConfigureAwait(false);
            if (page.Items is null || page.Offset != offset || page.Total is null ||
                page.Total < offset + page.Items.Length || (page.Items.Length == 0 && offset < page.Total))
                throw new InvalidDataException("書庫分頁資料不完整，請重新載入。");

            foreach (var row in page.Items)
            {
                if (string.IsNullOrWhiteSpace(row?.Id))
                    throw new InvalidDataException("書庫項目缺少識別碼。");
                if (!seen.Add(row.Id)) throw new InvalidDataException("書庫分頁重複。");
                if (!editions && (row.Progress?.Pending is not >= 0 || row.Total is not >= 0 ||
                    row.Done is not >= 0 || row.Done > row.Total))
                    throw new InvalidDataException("工作稿缺少有效進度。");
                string projectId = editions ? row.Project ?? "" : row.Id;
                series.TryGetValue(projectId, out var membership);
                var source = sources?.GetValueOrDefault(projectId);
                string projectTitle = source?.Title ?? (editions ? null : row.Title) ?? membership?.Book.Title ?? "";
                items.Add(new LibraryItem(
                    row.Id, row.Title ?? projectTitle, projectId, projectTitle,
                    membership?.SeriesId ?? "", membership?.Title ?? "",
                    membership?.VolumeTitle ?? "", membership?.VolumeLabel ?? "",
                    membership?.Book.EditionName ?? "",
                    row.Language ?? source?.Language ?? membership?.Book.Language ?? "",
                    editions, row.State ?? "",
                    editions ? 0 : row.Progress?.Pending ?? 0,
                    editions ? 0 : row.Total ?? 0, editions ? 0 : row.Done ?? 0,
                    (long)(row.Created ?? 0), membership?.Book.Order ?? 0));
            }
            // The core can clamp an out-of-range offset back to the last page.
            // Stop at total, advancing by rows consumed, not unique ids.
            offset += page.Items.Length;
            if (offset >= page.Total) return items;
        }
    }

    private static async Task<Dictionary<string, Membership>> ReadSeriesAsync(
        CoreHost host, CancellationToken token)
    {
        var result = new Dictionary<string, Membership>(StringComparer.Ordinal);
        var summaries = await host.GetAsync<SeriesSummary[]>("/library/series", token).ConfigureAwait(false);
        foreach (var summary in summaries)
        {
            token.ThrowIfCancellationRequested();
            if (summary?.Volumes == 0) continue; // Reference sources only, no working book.
            if (summary?.Id is not { Length: 32 } id || !id.All(char.IsAsciiHexDigitLower))
                throw new InvalidDataException("系列識別碼無效。");
            var detail = await host.GetAsync<SeriesDetail>("/library/series/" + id, token).ConfigureAwait(false);
            if (detail.Id != id || detail.Books is null)
                throw new InvalidDataException("系列書目不完整，請重新載入。");
            foreach (var book in detail.Books)
            {
                if (string.IsNullOrWhiteSpace(book?.Id))
                    throw new InvalidDataException("系列內的書籍缺少識別碼。");
                result.TryAdd(book.Id, new Membership(id, detail.Title ?? summary.Title ?? "", book));
            }
        }
        return result;
    }

    private sealed record Membership(string SeriesId, string Title, SeriesBook Book)
    {
        public string VolumeTitle => string.Join("、", (Book.Volumes ?? [])
            .Select(volume => volume?.Title?.Trim())
            .Where(name => !string.IsNullOrEmpty(name) && name is not ("全卷" or "未分卷"))
            .Distinct());

        public string VolumeLabel
        {
            get
            {
                var number = Book.SourceVolume ?? Book.Order;
                string kind = (Book.SourceKind ?? Book.Kind) switch
                {
                    "main" => "正篇", "extra" => "外傳與短篇", _ => ""
                };
                return number > 0 ? $"{kind} 第 {number} 卷".TrimStart() : kind;
            }
        }
    }

    // Wire types use the core's snake_case naming policy. No chapter data is retained.
    private sealed record Page(Row[]? Items, int? Total, int? Offset);
    private sealed record Row(string? Id, string? Title, double? Created, string? Language = null,
        Progress? Progress = null, int? Total = null, int? Done = null, string? Project = null, string? State = null);
    private sealed record Progress(int? Pending);
    private sealed record SeriesSummary(string? Id, string? Title, int? Volumes);
    private sealed record SeriesDetail(string? Id, string? Title, SeriesBook[]? Books);
    private sealed record SeriesBook(string? Id, string? Title, string? Language, int? Order,
        string? Kind, Volume[]? Volumes, int? SourceVolume = null, string? SourceKind = null,
        string? EditionName = null);
    private sealed record Volume(string? Title);
}
