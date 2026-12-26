using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text;
using System.Text.Json;

namespace Workshop.Desktop;

internal enum ReaderView { Translation, Source, Parallel }

internal sealed record ReaderPicture(string Resource, string Alt = "書內插圖");
internal sealed record ReaderParagraph(string Id, string Source, string? Translation,
    JsonElement SourceNodes, JsonElement TranslationNodes, string Status = "", int BlankLines = 0,
    string Tag = "p", IReadOnlyList<ReaderPicture>? Before = null, IReadOnlyList<ReaderPicture>? After = null,
    bool JoinPrevious = false);
internal sealed record ReaderAnchor(string Id, bool IsSource, int Start, int Length = 0);
internal sealed record ReaderDecoration(int Start, int End, ReaderParagraph Paragraph);
internal sealed record ReaderAppearance(ReaderDecoration[] Decorations, IReadOnlyDictionary<string, byte[]> Images,
    string[] People, string[] Terms);

internal sealed partial class ReaderSurface
{
    // Global offsets refer exclusively to visible UTF-16 text. Layout objects have zero
    // length. A single LF separates paragraphs and the two sides of a parallel
    // view. Flowing translations retain separate rows for exact edit offsets.
    private sealed record Row(ReaderParagraph Paragraph, bool Source, string Text, int InitialStart,
        string Caption, bool First, bool Last, bool Joined)
    {
        // Editable chapter rows move as a unit, including all their laid-out glyphs.
        public int Start { get; set; } = InitialStart;
        public int[]? Stops { get; init; }
        public int End => Start + Text.Length;
        public ReaderAnchor Anchor(int start, int end) =>
            new(Paragraph.Id, Source, Math.Clamp(start - Start, 0, Text.Length),
                Math.Max(0, Math.Min(end, End) - Math.Max(start, Start)));
        public readonly List<Cluster> Clusters = [];
    }

    private enum Mark { None, Person, Term }
    [Flags] private enum Face { Normal = 0, Bold = 1, Italic = 2, Underline = 4, Strike = 8, Compact = 16 }
    private sealed record Highlight(int Start, int End, Mark Kind);
    private sealed record Ruby(int Start, int End, string Reading, int[] Offsets);
    private sealed record Cluster(int Offset, string Text, Highlight? Hit = null, Face Face = Face.Normal,
        Ruby? Ruby = null, ReaderPicture? Image = null, bool Break = false, Row? RelativeTo = null)
    {
        public int Start => (RelativeTo?.Start ?? 0) + Offset;
        public int End => Start + Text.Length;
    }

    private readonly List<Row> rows = [];
    private string document = "";
    private int[] boundaries = [0];

    private static ILookup<char,(string Word, Mark Kind)> Vocabulary(
        IEnumerable<string> people, IEnumerable<string> terms) =>
        people.Select(t => (Word: t, Kind: Mark.Person))
            .Concat(terms.Select(t => (Word: t, Kind: Mark.Term)))
            .Where(t => !string.IsNullOrWhiteSpace(t.Word))
            .Distinct().OrderByDescending(t => t.Word.Length).ToLookup(t => t.Word[0]);

    private void BuildText(IReadOnlyList<ReaderParagraph> paragraphs, ReaderView view,
        IEnumerable<string> people, IEnumerable<string> terms)
    {
        rows.Clear();
        var words = Vocabulary(people, terms);
        var text = new StringBuilder();
        for (int index = 0; index < paragraphs.Count; index++)
        {
            var p = paragraphs[index];
            bool parallel = view == ReaderView.Parallel && p.Translation != null && p.Source.Length != 0;
            if (parallel)
            {
                Add(p, true, "原文", true, false);
                Add(p, false, "譯文", false, true);
            }
            else Add(p, p.Translation == null || (view == ReaderView.Source && p.Source.Length > 0), "", true, true,
                view == ReaderView.Translation && index+1 < paragraphs.Count &&
                paragraphs[index+1] is { JoinPrevious:true, Translation:not null });
        }
        document = text.ToString();
        boundaries = [.. StringInfo.ParseCombiningCharacters(document), document.Length];

        void Add(ReaderParagraph paragraph, bool source, string label, bool first, bool last, bool continues=false)
        {
            bool joined = view == ReaderView.Translation && paragraph.JoinPrevious && !source &&
                rows.Count > 0 && !rows[^1].Source;
            if (rows.Count > 0 && !joined) text.Append('\n');
            // TXT stores its line ending in the original row. Suppress only
            // that ending in the flowing view, retaining the raw edit offsets.
            string raw = source ? paragraph.Source : paragraph.Translation!;
            var row = new Row(paragraph, source, continues && !source ? raw.TrimEnd('\r','\n') : raw,
                text.Length, label, first, last, joined);
            rows.Add(row);
            text.Append(row.Text);
            var content = new Fragment(row.Start);
            content.Read(source ? paragraph.SourceNodes : paragraph.TranslationNodes);
            if (!content.Text.Equals(raw)) content = new Fragment(row.Start);
            Populate(row, content, StringInfo.ParseCombiningCharacters(row.Text), words);
        }
    }

    // The editable layout keeps all cluster offsets relative to their row so
    // changing an earlier paragraph never invalidates a ruby or term hit.
    private void Populate(Row row, Fragment content, int[] offsets,
        ILookup<char,(string Word, Mark Kind)> words)
    {
        Row? relative = row.Stops != null ? row : null;
        int count = relative != null ? offsets.Length - 1 : offsets.Length;
        int basis = relative != null ? 0 : row.Start;
        Highlight? active = null;
        int extra = 0;
        for (int i = 0; i <= count; i++)
        {
            int offset = i == count ? row.Text.Length : offsets[i];
            int start = offset + basis;
            while (extra < content.Extras.Count && content.Extras[extra].Start <= start)
                row.Clusters.Add(content.Extras[extra++] with { RelativeTo = relative });
            if (i == count) break;
            if (active == null || active.End <= start)
            {
                active = null;
                foreach (var (word, kind) in words[row.Text[offset]])
                {
                    int end = offset + word.Length;
                    if (row.Text.AsSpan(offset).StartsWith(word, StringComparison.Ordinal) &&
                        (end == row.Text.Length || Array.BinarySearch(offsets, end) >= 0))
                    {
                        active = new(start, basis + end, kind);
                        break;
                    }
                }
            }
            var style = content.Styles.GetValueOrDefault(start);
            int next = i + 1 < count ? offsets[i+1] : row.Text.Length;
            if (vertical && style.HasFlag(Face.Compact))
            {
                // Tate-chu-yoko shares one cell, but keeps its original UTF-16 span.
                while (i + 1 < count && next - offset < 4 &&
                    content.Styles.GetValueOrDefault(basis + next).HasFlag(Face.Compact) &&
                    char.IsAsciiLetterOrDigit(row.Text[next]) && char.IsAsciiLetterOrDigit(row.Text[offset]) &&
                    (extra == content.Extras.Count || content.Extras[extra].Start > basis + next))
                {
                    i++;
                    next = i + 1 < count ? offsets[i+1] : row.Text.Length;
                }
            }
            var glyph = row.Text[offset..next];
            row.Clusters.Add(new(start, glyph, active, style, content.Readings.GetValueOrDefault(start),
                Break: glyph is "\n" or "\r\n" or "\r" or "\u2028",
                RelativeTo: relative));
        }
        // A trailing line break needs a reachable empty line at row.End.
        if (input != null && row.Text.EndsWith('\u2028'))
            row.Clusters.Add(new(basis + row.Text.Length, "", Break: true, RelativeTo: relative));
    }

    // Parse only the inert data tree. Never load markup, styles, paths, or addresses.
    private sealed class Fragment(int start)
    {
        public readonly StringBuilder Text = new();
        public readonly Dictionary<int, Face> Styles = [];
        public readonly Dictionary<int, Ruby> Readings = [];
        public readonly List<Cluster> Extras = [];
        private int Offset => start + Text.Length;

        // Input outside a protected run moves its annotation with that run.
        // While the IME is previewing over protected text, hide any covered
        // mark until commit or cancellation restores the original selection.
        public Fragment Shift(int basis, int from = 0, int to = 0, int delta = 0)
        {
            if (basis == 0 && from == to && delta == 0) return this;
            int Map(int i) => i + basis + (i >= to ? delta : 0);
            var moved = new Fragment(0);
            foreach (var pair in Styles)
                if (pair.Key < from || pair.Key >= to) moved.Styles[Map(pair.Key)] = pair.Value;
            foreach (var ruby in Readings.Values.Distinct())
            {
                if (ruby.Start < to && ruby.End > from) continue;
                int a = Map(ruby.Start);
                var next = ruby with { Start = a, End = a + ruby.End - ruby.Start };
                for (int i = next.Start; i < next.End; i++) moved.Readings[i] = next;
            }
            foreach (var item in Extras)
                if (item.Offset <= from || item.Offset >= to) moved.Extras.Add(item with { Offset = Map(item.Offset) });
            return moved;
        }

        public void Read(JsonElement nodes, Face style = Face.Normal)
        {
            if (nodes.ValueKind != JsonValueKind.Array) return;
            int rubyBase = Offset;
            foreach (var node in nodes.EnumerateArray())
            {
                if (node.ValueKind == JsonValueKind.String)
                {
                    int from = Offset;
                    Text.Append(node.GetString());
                    if (style != Face.Normal)
                        for (int i = from; i < Offset; i++) Styles[i] = style;
                    continue;
                }
                if (node.ValueKind != JsonValueKind.Object || !node.TryGetProperty("tag", out var tag)) continue;
                node.TryGetProperty("children", out var children);
                switch (tag.GetString())
                {
                    case "br": Extras.Add(new(Offset, "", Break: true)); break;
                    case "img":
                        if (node.TryGetProperty("resource", out var resource))
                            Extras.Add(new(Offset, "", Image: new(resource.GetString() ?? "",
                                node.TryGetProperty("alt", out var alt) ? alt.GetString() ?? "" : "")));
                        break;
                    case "rp": break;
                    case "rt":
                        var phonetic = new Fragment(0);
                        phonetic.Read(children);
                        var reading = phonetic.Text.ToString().Trim();
                        if (reading.Length != 0 && Offset > rubyBase)
                        {
                            var ruby = new Ruby(rubyBase, Offset, reading,
                                [.. StringInfo.ParseCombiningCharacters(reading), reading.Length]);
                            for (int i = rubyBase; i < Offset; i++) Readings[i] = ruby;
                        }
                        rubyBase = Offset;
                        break;
                    default:
                        Read(children, style | (tag.GetString() switch
                        {
                            "b" or "strong" => Face.Bold,
                            "i" or "em" => Face.Italic,
                            "u" => Face.Underline,
                            "s" => Face.Strike,
                            "span" when node.TryGetProperty("tcy", out var tcy) &&
                                tcy.ValueKind == JsonValueKind.True => Face.Compact,
                            _ => Face.Normal
                        }));
                        break;
                }
            }
        }
    }

    private int Snap(int offset, bool up = false)
    {
        offset = Math.Clamp(offset, 0, document.Length);
        var row = editingDocument ? RowAt(offset) : null;
        var stops = row?.Stops ?? boundaries;
        int start = row?.Start ?? 0;
        int index = Array.BinarySearch(stops, offset - start);
        return start + stops[index >= 0 ? index : up ? ~index : ~index - 1];
    }

    private Row RowAt(int offset) => rows[RowIndex(offset)];

    private int RowIndex(int offset)
    {
        int first = 0, last = rows.Count;
        while (last - first > 1)
        {
            int mid = (first + last) / 2;
            if (rows[mid].Start <= offset) first = mid;
            else last = mid;
        }
        return first;
    }
}
