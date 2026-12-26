using System.Collections.Generic;
using System.Linq;
using System.Text.Json;

namespace Workshop.Desktop;

// Section IDs can recur across editions. Resolve them within the original
// source or work, before filtering the directory to a range or an alignment.
internal sealed class SeriesChapters
{
    private readonly Dictionary<(bool Work, string Owner, string Section), (ChapterLabels Labels, int Index)> sectionsById = [];
    private readonly Dictionary<string, ChapterLabels> works = [];

    internal static SeriesChapters From(JsonElement catalog)
    {
        var result = new SeriesChapters();
        foreach (var source in catalog.GetProperty("sources").EnumerateArray()) result.Add(source, false);
        foreach (var work in catalog.GetProperty("works").EnumerateArray()) result.Add(work, true);
        return result;
    }

    private void Add(JsonElement owner, bool work)
    {
        string key = owner.GetProperty(work ? "book" : "source").GetString()!;
        var sections = owner.GetProperty("sections").EnumerateArray().Select((s, i) =>
            (Id: s.GetProperty("id").GetString()!, Index: work ? s.GetProperty("number").GetInt32() : i,
             Position: work && s.TryGetProperty("contents_position", out var p) ? p.GetInt32() : (int?)null,
             Title: s.GetProperty("title").GetString()!)).ToArray();
        // Custom volumes can contain noncontiguous chapters. Only the duplicate
        // hints use shelf order. Citation boundaries keep the original IDs.
        var directory = sections.AsEnumerable();
        if (work && sections.All(s => s.Position.HasValue)) directory = sections.OrderBy(s => s.Position);
        var labels = ChapterLabels.From(directory.Select(s => (s.Index, s.Title)));
        if (work) works.Add(key, labels);
        foreach (var s in sections) sectionsById.Add((work, key, s.Id), (labels, s.Index));
    }

    internal string Work(string book, int chapter) => works.GetValueOrDefault(book, ChapterLabels.Empty).Get(chapter);

    internal (ChapterLabels Labels, int Index) Locate(JsonElement owner, string section)
    {
        bool work = owner.TryGetProperty("book", out var book);
        string key = (work ? book : owner.GetProperty("source")).GetString()!;
        return sectionsById.GetValueOrDefault((work, key, section), (ChapterLabels.Empty, -1));
    }

    internal string Section(JsonElement owner, string section, string fallback = "章名未載入")
    {
        var (labels, index) = Locate(owner, section);
        return labels == ChapterLabels.Empty ? fallback : labels.Get(index);
    }

    internal string SourceRange(string source, string first, string last)
    {
        string Label(string id)
        {
            var (labels, index) = sectionsById[(false, source, id)];
            return labels.Get(index);
        }
        return first == last ? Label(first) : $"{Label(first)} ～ {Label(last)}";
    }
}
