using System;
using System.Collections.Generic;
using System.IO;

namespace Workshop.Desktop;

/// <summary>One ordered work or frozen edition. The key is an address, never a displayed number.</summary>
internal sealed class ChapterLabels
{
    private const string Untitled = "未題名";
    private readonly Dictionary<int, (string Title, int Position)> entries = new();
    private readonly HashSet<string> repeated = new(StringComparer.Ordinal);
    internal static ChapterLabels Empty { get; } = new();

    private ChapterLabels() { }

    internal static string Normalize(string? title) => string.IsNullOrWhiteSpace(title) ? Untitled : title.Trim();

    internal static ChapterLabels From(IEnumerable<(int Index, string Title)> entries)
    {
        var labels = new ChapterLabels();
        var seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (var (index, raw) in entries)
        {
            string title = Normalize(raw);
            if (!labels.entries.TryAdd(index, (title, labels.entries.Count + 1)))
                throw new InvalidDataException("同一份目錄的章節識別碼重複，請重新開啟書目。");
            if (!seen.Add(title)) labels.repeated.Add(title);
        }
        return labels;
    }

    // Use the two parts separately when a row has room for a secondary label.
    internal string Title(int index) =>
        entries.TryGetValue(index, out var row) ? row.Title : "章名未載入";

    internal string PositionHint(int index)
    {
        if (!entries.TryGetValue(index, out var row)) return "";
        if (repeated.Contains(row.Title)) return $"同名章節　·　目錄位置 {row.Position}";
        return row.Title == Untitled ? $"目錄位置 {row.Position}" : "";
    }

    internal string Get(int index)
    {
        string hint = PositionHint(index);
        return hint.Length == 0 ? Title(index) : $"{Title(index)}（{hint}）";
    }
}
