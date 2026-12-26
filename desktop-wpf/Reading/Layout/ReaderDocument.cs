using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Windows.Automation.Peers;

namespace Workshop.Desktop;

// UTF-16 offsets in one LF-delimited chapter. Relative is the leading line's
// signed distance from the viewport edge, as a fraction of viewport depth.
internal sealed record ReaderPosition(int Anchor, int Active, int ReadingOffset, double Relative = 0);
internal sealed record ReaderProtection(int Start, int End, bool Whole = false, string Kind = "受保護內容");

internal sealed partial class ReaderSurface
{
    private bool editingDocument;
    private ReaderPosition? pendingPosition;
    private ReaderProtection[] protections = [];
    private sealed record Decoration(int Start, int End, ReaderParagraph Paragraph, Fragment Markup);
    private Decoration[] decorations = [];
    private ILookup<char,(string Word, Mark Kind)>? vocabulary;
    private int rowSequence;
    internal event Action<bool>? HistoryRequested;
    internal event Action<string>? EditRejected;
    internal Func<int, bool>? CanSplitAt { get; set; }
    internal event Action<ReaderEdit>? RevisionRequested;
    internal string? RejectedInput { get; private set; }
    internal ReaderPosition DocumentPosition => pendingPosition ?? (composition ?? Capture()).Position;

    internal void FocusEditor()
    {
        if (input == null || IsComposing) return;
        if (caret < 0) Focus();
        else input.Focus();
    }

    // A version switch never publishes an edit or replaces the native input
    // control. The host supplies the protections and selection for that version.
    internal void SetEditableDocument(string text, bool vertical, double fontSize,
        IEnumerable<ReaderProtection> protections, ReaderPosition? position = null,
        ReaderAppearance? appearance = null)
    {
        if (IsComposing) throw new InvalidOperationException("請先完成選字。");
        if (!IsPlainText(text, allowObject: true) || text.Contains('\r'))
            throw new ArgumentException("章節須使用 LF 換段，且不可有無效字元。", nameof(text));
        var guards = protections.ToList();
        if (guards.Any(p => p.Start < 0 || p.End < p.Start || p.End > text.Length))
            throw new ArgumentException("保護範圍超出章節。", nameof(protections));
        // Even a missing mark in a supplied revision must not unlock an object.
        for (int i = text.IndexOf('\uFFFC'); i >= 0; i = text.IndexOf('\uFFFC', i + 1))
            guards.Add(new(i, i + 1, Whole: true, Kind: "佔位物件"));

        if (paper.IsMouseCaptured) paper.ReleaseMouseCapture();
        changing = true;
        try
        {
            double size = Math.Clamp(fontSize, 10, 80);
            bool rebuild = !editingDocument || this.vertical != vertical || size != em ||
                appearance != null || vocabulary != null;
            if (!editingDocument)
            {
                if (input != null) DetachEditor();
                AttachEditor();
                editingDocument = true;
                boundaries = [0];
            }
            if (!ReferenceEquals(images, appearance?.Images)) bitmaps.Clear();
            images = appearance?.Images ?? new Dictionary<string, byte[]>();
            decorations = appearance?.Decorations.Select(Decorate).ToArray() ?? [];
            vocabulary = appearance == null ? null : Vocabulary(appearance.People, appearance.Terms);
            this.protections = guards.ToArray();
            RejectedInput = null;
            if (rebuild)
            {
                this.vertical = vertical;
                em = size;
                formats.Clear();
                document = text;
                rows.Clear();
                rows.AddRange(DocumentRows(text, 0));
                Paginate(null);
            }
            else if (text != document)
            {
                int prefix = document.AsSpan().CommonPrefixLength(text.AsSpan());
                int suffix = 0, limit = Math.Min(text.Length, document.Length) - prefix;
                while (suffix < limit && document[^(suffix + 1)] == text[^(suffix + 1)]) suffix++;
                PatchDocument(text, prefix, suffix);
            }
            ApplyPosition(position ?? new(-1, -1, 0));
        }
        finally { changing = false; }
        UpdateInputFocus();
        AnnounceEdit();
    }

    // A confirmed save can arrive during the next keystroke. The text itself,
    // mouse capture, selection and TSF store are all owned by the live editor.
    internal void ConfirmProtections(ReaderProtection[] guards)
    {
        if (editingDocument && !document.Contains('\uFFFC')) protections = guards;
    }

    internal void RestorePosition(ReaderPosition position)
    {
        if (!editingDocument || IsComposing) return;
        changing = true;
        try { ApplyPosition(position); }
        finally { changing = false; }
        UpdateInputFocus();
        SelectionChanged?.Invoke(this, EventArgs.Empty);
        PositionChanged?.Invoke(this, EventArgs.Empty);
        Notify(AutomationEvents.TextPatternOnTextSelectionChanged);
    }

    private void ApplyPosition(ReaderPosition position)
    {
        int anchor = position.Anchor, active = position.Active;
        if (anchor < 0 || active < 0) SetRange(-1, -1);
        else SetRange(Snap(anchor, anchor > active), Snap(active, active > anchor));
        int at = Snap(position.ReadingOffset);
        double fraction = double.IsFinite(position.Relative) ? position.Relative : 0;
        // Before the first Arrange neither the final line length nor the
        // viewport depth is known. Keep the requested UTF-16 anchor until then.
        pendingPosition = Viewport <= 0 ? new(origin, caret, at, fraction) : null;
        scroll.Value = at == 0 && fraction == 0 ? 0
            : Math.Clamp(bands[IndexFor(at)].Top - fraction * Viewport, 0, scroll.Maximum);
        if (caret >= 0) Reveal(caret);
    }

    // Preserve conservative joiner boundaries also used by the document core.
    // Line/paragraph breaks and tabs always have a stop on each side.
    private static int[] DocumentStops(string text)
    {
        var stops = StringInfo.ParseCombiningCharacters(text);
        int count = 0;
        foreach (int i in stops)
        {
            if (i > 0 && text[i] is not ('\t' or '\u2028' or '\n') && text[i - 1] == '\u200D') continue;
            stops[count++] = i;
        }
        Array.Resize(ref stops, count + 1);
        stops[count] = text.Length;
        return stops;
    }

    private static Decoration Decorate(ReaderDecoration d)
    {
        var p = d.Paragraph;
        var part = new Fragment(0);
        part.Read(p.Translation == null ? p.SourceNodes : p.TranslationNodes);
        if (!part.Text.Equals(p.Translation ?? p.Source)) part = new Fragment(0);
        return new(d.Start, d.End, p, part);
    }

    private List<Row> DocumentRows(string content, int offset)
    {
        var result = new List<Row>();
        int index = 0;
        foreach (string line in content.Split('\n'))
        {
            var stops = DocumentStops(line);
            var paragraph = new ReaderParagraph((rowSequence++).ToString(CultureInfo.InvariantCulture),
                "", line, default, default);
            Fragment? markup = null;
            while (index < decorations.Length && decorations[index].End < offset) index++;
            for (int i = index; i < decorations.Length && decorations[i].Start <= offset + line.Length; i++)
            {
                var d = decorations[i];
                var p = d.Paragraph;
                if (d.Start >= offset)
                    paragraph = paragraph with { Tag = p.Tag, Before = p.Before is { Count: > 0 } ? p.Before : paragraph.Before,
                        Status = p.Status.Length > 0 ? p.Status : paragraph.Status };
                if (d.End <= offset + line.Length && p.After is { Count: > 0 })
                    paragraph = paragraph with { After = p.After };
                var part = d.Markup.Shift(d.Start - offset);
                markup ??= new(0);
                foreach (var pair in part.Styles) markup.Styles[pair.Key] = pair.Value;
                foreach (var pair in part.Readings) markup.Readings[pair.Key] = pair.Value;
                markup.Extras.AddRange(part.Extras.Where(c => c.Start >= 0 && c.Start <= line.Length));
            }
            var row = new Row(paragraph, false, line, offset, "", true, true, false) { Stops = stops };
            if (vocabulary != null) Populate(row, markup ?? new(0), stops, vocabulary);
            else
            {
                for (int i = 1; i < stops.Length; i++)
                {
                    int at = stops[i - 1];
                    string value = line[at..stops[i]];
                    row.Clusters.Add(new(at, value, Break: value == "\u2028", RelativeTo: row));
                }
                if (line.EndsWith('\u2028')) row.Clusters.Add(new(line.Length, "", Break: true, RelativeTo: row));
            }
            result.Add(row);
            offset += line.Length + 1;
        }
        return result;
    }

    private static Decoration[] MoveDecorations(Decoration[] original, int start, int end, int delta)
    {
        var result = new Decoration[original.Length];
        for (int i = 0; i < original.Length; i++)
        {
            var d = original[i];
            int a = d.Start <= start ? d.Start : d.Start >= end ? d.Start + delta : start;
            int b = d.End < start ? d.End : d.End >= end ? d.End + delta : end + delta;
            var markup = d.End < start || d.Start > end ? d.Markup :
                d.Markup.Shift(d.Start - a, start - d.Start, end - d.Start, delta);
            result[i] = d with { Start = a, End = Math.Max(a, b), Markup = markup };
        }
        return result;
    }

    // Both the preview and the committed edit have the same unchanged prefix
    // and suffix. Splice complete paragraphs, including both sides of any LF
    // that disappeared. The suffix moves without reshaping or wrapping glyphs.
    private void PatchDocument(string next, int start, int suffix)
    {
        if (next == document) return;
        int first = RowIndex(start), last = RowIndex(document.Length - suffix);
        int delta = next.Length - document.Length;
        int begin = rows[first].Start, end = rows[last].End + delta;
        var changed = DocumentRows(next[begin..end], begin);
        int from = IndexFor(begin);
        int to = last + 1 < rows.Count ? IndexFor(rows[last + 1].Start) : bands.Count;
        while (from > 0 && ReferenceEquals(bands[from - 1].Row, rows[first])) from--;
        while (to > 0 && last + 1 < rows.Count && ReferenceEquals(bands[to - 1].Row, rows[last + 1])) to--;
        double top = bands[from].Top;
        var replacement = new List<Band>();
        foreach (var row in changed)
        {
            LayoutRow(row, row, row.Clusters, ref top, replacement);
        }
        if (delta != 0)
            for (int i = last + 1; i < rows.Count; i++) rows[i].Start += delta;
        if (to < bands.Count)
        {
            double shift = top - bands[to].Top;
            if (shift != 0)
                for (int i = to; i < bands.Count; i++) bands[i].Top += shift;
        }
        rows.RemoveRange(first, last - first + 1);
        rows.InsertRange(first, changed);
        bands.RemoveRange(from, to - from);
        bands.InsertRange(from, replacement);
        document = next;
        UpdateExtent(bands[^1].Bottom + em * (bands[^1].Picture != null ? 1 : .56));
    }

    // Mirror R02's intersection and insertion rules. Recheck graphemes in
    // touched paragraphs so an adjacent combining mark cannot absorb a guard.
    private string? CheckProtection(string previous, string next, int start, int end, out bool revision)
    {
        revision = false;
        if (protections.Length == 0) return null;
        int delta = next.Length - previous.Length;
        bool split = start == end && delta == 1 && next[start] == '\n' && CanSplitAt?.Invoke(start) == true;
        int left = start == 0 ? 0 : next.LastIndexOf('\n', start - 1) + 1;
        int right = next.IndexOf('\n', end + delta);
        if (right < 0) right = next.Length;
        int[]? stops = null;
        bool IsBoundary(int offset) => offset <= left || offset >= right ||
            Array.BinarySearch(stops ??= DocumentStops(next[left..right]), offset - left) >= 0;

        static string Body(string s) => s.Replace("\n", "").Replace("\u2028", "");
        int MapLayout(int offset, bool towardRight)
        {
            if (offset < start) return offset;
            if (offset > end) return offset + delta;
            int count = Body(previous[start..offset]).Length;
            int at = start;
            while (at < end+delta)
            {
                bool newline = next[at] is '\n' or '\u2028';
                if (count == 0 && (!towardRight || !newline)) break;
                if (!newline) count--;
                at++;
            }
            return at;
        }
        var moved = new List<ReaderProtection>(protections.Length);
        bool? layout = null;
        bool blockedSeam = false;
        foreach (var p in protections)
        {
            bool splitEdge = split && (p.Start == start || p.End == start) && p.Kind is "定案稿" or "待核對定案稿";
            if (!splitEdge && (start < p.End && p.Start < end ||
                p.Whole && start == end && p.Start <= start && start <= p.End))
            {
                if (RevisionRequested == null || p.Kind is not ("定案稿" or "待核對定案稿" or "定案接縫"))
                {
                    revision = false;
                    return $"選文碰到{p.Kind}，請縮小選取範圍或移動插入點。";
                }
                layout ??= Body(previous[start..end]) == Body(next[start..(end+delta)]);
                if (layout.Value)
                {
                    int a = MapLayout(p.Start, true), b = MapLayout(p.End, false);
                    if (!IsBoundary(a) || !IsBoundary(b)) return "換段後不可切開定案文字。";
                    if (a < b) moved.Add(p with { Start = a, End = b });
                }
                else if (p.Kind == "定案接縫") blockedSeam = true;
                else revision = true;
                continue;
            }
            int shift = p.Start >= end ? delta : 0;
            if (!IsBoundary(p.Start + shift) || !IsBoundary(p.End + shift))
            {
                revision = false;
                return $"組字會跨過{p.Kind}，請調整插入位置。";
            }
            moved.Add(shift == 0 ? p : p with { Start = p.Start + shift, End = p.End + shift });
        }
        if (revision || blockedSeam) return "請保留定案文字，或另存修訂草稿。";
        protections = moved.ToArray();
        return null;
    }
}
