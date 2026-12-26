using System;
using System.Globalization;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;

namespace Workshop.Desktop;

internal sealed partial class EditorPanel
{
    private enum Scope { Paragraph, Unit, Chapter, Book, Missing }
    private sealed record Chapter(string Id, int Number, string Title, int Paragraphs);
    private sealed record Volume(Chapter[] Chapters);
    private sealed record Work(string Book, string Revision);
    private sealed record Progress(int Chapters, int Complete, int Paragraphs, int Units);
    private sealed record Catalog(Work[] Works, Volume[] Volumes, Progress Progress);
    private sealed record Availability(bool Enabled, string? Reason);
    private sealed record Actions(Availability Edit);
    private sealed record Check(string State);
    private sealed record Checks(Check Audit, Check Recheck);
    private sealed record Unit(string Id, string? Selected, int Version, int DraftVersion,
        bool Locked, bool Checked, Actions Actions, Checks Checks, string SourceSha256,
        DraftItem[] DraftItems, string? DraftBlocked, bool PendingApproval)
    {
        // For units with no pending items the v1 snapshot omits this field.
        public DraftItem[] DraftItems { get; init; } = DraftItems ?? [];
    }
    private sealed record Paragraph(string Id, string Unit, string Block, int Order, bool Saved, string Alignment,
        string Source, string? Target, string? PartialText);
    private sealed record Counts(int Paragraphs, int SavedParagraphs, int Units, int SelectedUnits);
    private sealed record Page(string Book, int Chapter, string ChapterId, string? SourceLanguage,
        Paragraph[] Paragraphs, Unit[] Units, Counts Counts);

    private static readonly JsonSerializerOptions Reader = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };

    private static T Read<T>(JsonElement value) where T : class =>
        value.Deserialize<T>(Reader) ?? throw new JsonException();

    private async Task<JsonElement> DesktopAsync(string operation, object body)
    {
        var result = await host.CallAsync("POST", $"/desktop/v1/books/{bookId}/{operation}", body, lifetime.Token);
        if (result.GetProperty("operation").GetString() != operation ||
            result.GetProperty("api_version").GetInt32() != 1 ||
            result.GetProperty("book_id").GetString() != bookId)
            throw new JsonException();
        return result.GetProperty("data");
    }

    private async Task<Page> FetchPageAsync(Chapter chapter)
    {
        var result = await DesktopAsync("snapshot", new { api_version = 1, query = new { chapter = chapter.Number, include_text = true } });
        var current = Read<Page>(result.GetProperty("snapshot"));
        var ids = current.Units.Select(u => u.Id).ToHashSet();
        if (current.Book != bookId || current.Chapter != chapter.Number || current.ChapterId != chapter.Id ||
            current.Paragraphs.Length != chapter.Paragraphs || current.Counts.Paragraphs != chapter.Paragraphs ||
            current.Counts.Units != ids.Count || current.Counts.SavedParagraphs != current.Paragraphs.Count(p => p.Saved) ||
            current.Paragraphs.Any(p => !ids.Contains(p.Unit) || string.IsNullOrEmpty(p.Source)) ||
            !current.Paragraphs.Select(p => p.Order).SequenceEqual(Enumerable.Range(1, chapter.Paragraphs)))
            throw new JsonException();
        return current;
    }

    // The book's own revision belongs in hierarchy.for_book, not the enclosing series revision.
    private JsonObject Selection(Scope scope)
    {
        var result = new JsonObject { ["revision"] = catalog.Works.Single().Revision };
        if (scope == Scope.Book) result["all"] = true;
        else if (scope == Scope.Chapter) result["chapters"] = new JsonArray(page.ChapterId);
        else
        {
            var ids = new JsonArray();
            foreach (var p in SelectedParts(scope)) ids.Add(p.Id);
            result["paragraphs"] = new JsonObject { [page.ChapterId] = ids };
        }
        return result;
    }

    private Paragraph[] SelectedParts(Scope scope) => scope switch
    {
        Scope.Paragraph => [current],
        Scope.Unit => page.Paragraphs.Where(p => p.Unit == current.Unit).ToArray(),
        Scope.Missing => page.Paragraphs.Where(p => !p.Saved).ToArray(),
        _ => page.Paragraphs
    };

    // The core accepts one nonempty visible span on each side. Include a neighbouring
    // grapheme for pure insertions/deletions. Core validates markers and exact offsets.
    private object Correction()
    {
        if (phrase != null)
            return Change(phrase.Start, phrase.Before, PhraseText.Text);
        var before = current.Target!;
        var after = TargetText.Text;
        var left = StringInfo.ParseCombiningCharacters(before).Append(before.Length).ToArray();
        var right = StringInfo.ParseCombiningCharacters(after).Append(after.Length).ToArray();
        int start = 0, a = left.Length - 1, b = right.Length - 1;
        while (start < a && start < b &&
               before.AsSpan(left[start]..left[start + 1]).SequenceEqual(after.AsSpan(right[start]..right[start + 1])))
            start++;
        while (a > start && b > start &&
               before.AsSpan(left[a - 1]..left[a]).SequenceEqual(after.AsSpan(right[b - 1]..right[b])))
        {
            a--;
            b--;
        }
        if (start == a || start == b)
        {
            if (start > 0) start--;
            else { a++; b++; }
        }
        return Change(left[start], before[left[start]..left[a]], after[right[start]..right[b]]);
    }

    internal object SelectionQuery() => new { chapter = page.Chapter, selection = Selection(Scope.Paragraph) };

    private object Change(int start, string before, string after) => new
    {
        query = SelectionQuery(),
        paragraph_id = current.Id,
        selected = unit.Selected,
        version = unit.Version,
        draft_version = unit.DraftVersion,
        range_utf16 = new[] { start, start + before.Length },
        before, after
    };
}
