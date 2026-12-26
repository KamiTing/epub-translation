using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Automation.Peers;
using System.Windows.Input;

namespace Workshop.Desktop;

// Half-open UTF-16 range in the previous revision. Both offsets after Replacement
// refer to the new revision. LF separates paragraphs, U+2028 separates lines.
internal sealed record ReaderEdit(int Start, int End, string Replacement, int Caret, int ReadingOffset,
    string Kind = "replace")
{
    // Keep the serialized R01 handoff unchanged. R03 passes this metadata
    // directly to the host that arbitrates grouping and durable history.
    internal ReaderPosition Before { get; init; } = new(-1, -1, 0);
    internal ReaderPosition After { get; init; } = new(-1, -1, 0);
    internal string Old { get; init; } = "";
}

internal sealed partial class ReaderSurface
{
    // Only the short R01 sample pushes snapshots into local history.
    private sealed record Snapshot(string Text, int Anchor, int Active, bool Upstream, double Scroll,
        int Leading = 0, double Relative = 0, Decoration[]? Decorations = null)
    {
        internal int Start => Math.Min(Anchor, Active);
        internal int End => Math.Max(Anchor, Active);
        internal ReaderPosition Position => new(Anchor, Active, Leading, Relative);
    }
    private sealed record Change(Snapshot Before, Snapshot After, int Start, int End, string Replacement);

    private readonly Stack<Change> undo = new(), redo = new();
    internal bool CanUndoEdit => input != null && undo.Count > 0;
    internal bool CanRedoEdit => input != null && redo.Count > 0;
    private bool wrapEnd;
    internal event Action<ReaderEdit>? Edited;
    internal string EditorText => composition?.Text ?? document;
    internal int EditStart => composition?.Start ?? Low;
    internal int EditEnd => composition?.End ?? High;
    internal int EditCaret => composition?.Active ?? caret;
    internal int ReadingOffset => pendingPosition?.ReadingOffset ?? composition?.Leading ?? LeadingBand?.Start ?? 0;
    internal int HitOffset(Point point) => Hit(TranslatePoint(point, paper), out _);
    internal Rect CaretBounds => CaretIndex is int i && i >= 0
        ? paper.TransformToAncestor(this).TransformBounds(CaretBox(bands[i])) : Rect.Empty;

    private int CaretIndex
    {
        get
        {
            int i = caret < 0 ? -1 : IndexFor(caret);
            // Both sides of a soft wrap have the same offset.
            return wrapEnd && i > 0 && bands[i - 1].End == caret &&
                bands[i - 1].Cells is [.., { Glyph.Break: false }] ? i - 1 : i;
        }
    }

    private Rect CaretBox(Band line)
    {
        double along = 0;
        foreach (var cell in line.Cells)
        {
            if (cell.Glyph.Start >= caret) break;
            along = cell.Along + cell.Advance;
        }
        return Bounds(along, line.Top + line.Em * .57, 1.5, line.Em);
    }

    private Snapshot Capture() => new(document, origin, caret, wrapEnd, Offset, ReadingOffset,
        LeadingBand is { } first && Viewport > 0 ? (first.Top - Offset) / Viewport : 0, decorations);
    private static string Normalize(string text) => text.Replace("\r\n", "\n").Replace('\r', '\n');
    private static bool IsPlainText(string text, bool allowObject = false)
    {
        for (int i = 0; i < text.Length; i++)
        {
            char c = text[i];
            if (c == '\uFFFC' && !allowObject || c == '\u2029' || char.IsControl(c) && c is not ('\t' or '\r' or '\n'))
                return false;
            if (!char.IsSurrogate(c)) continue;
            if (!char.IsSurrogatePair(text, i)) return false;
            i++;
        }
        return true;
    }

    internal void SetEditableText(string text, bool vertical, double fontSize)
    {
        if (!IsPlainText(text)) throw new ArgumentException("試作只接受無內嵌物件的有效純文字。", nameof(text));
        if (input != null) DetachEditor();
        AttachEditor();
        this.vertical = vertical;
        em = Math.Clamp(fontSize, 10, 80);
        formats.Clear();
        Display(new(Normalize(text), 0, 0, false, 0));
        AnnounceEdit();
    }

    internal void ReflowEditor(bool vertical, double fontSize)
    {
        if (input == null) return;
        var leading = LeadingBand;
        double oldOffset = Offset;
        changing = true;
        try
        {
            this.vertical = vertical;
            em = Math.Clamp(fontSize, 10, 80);
            formats.Clear();
            Paginate(null);
            if (oldOffset > 0) RestoreLeadingBand(leading, oldOffset);
            if (caret >= 0) Reveal(caret);
        }
        finally { changing = false; }
        PositionInput();
        PositionChanged?.Invoke(this, EventArgs.Empty);
    }

    // This same route lays out temporary IME text, but only a committed edit
    // publishes a replacement or updates history.
    private void Display(Snapshot state, int start = 0, int suffix = 0, Snapshot? basis = null)
    {
        changing = true;
        try
        {
            pendingPosition = null;
            if (editingDocument)
            {
                // Re-evaluate an IME preview against its original anchors.
                // Cancellation must recover even a fully covered illustration.
                decorations = basis?.Decorations is { Length: > 0 } original
                    ? MoveDecorations(original, start, basis.Text.Length - suffix, state.Text.Length - basis.Text.Length)
                    : state.Decorations ?? [];
                PatchDocument(state.Text, start, suffix);
            }
            else
            {
                var paragraphs = state.Text.Split('\n').Select((line, index) =>
                    new ReaderParagraph(index.ToString(), "", line, default, default)).ToArray();
                BuildText(paragraphs, ReaderView.Translation, [], []);
                Paginate(null);
            }
            SetRange(Snap(state.Anchor, true), Snap(state.Active, true), state.Upstream);
            scroll.Value = Math.Min(state.Scroll, scroll.Maximum);
            Reveal(caret);
        }
        finally { changing = false; }
        UpdateInputFocus();
    }

    private void AnnounceEdit()
    {
        SelectionChanged?.Invoke(this, EventArgs.Empty);
        PositionChanged?.Invoke(this, EventArgs.Empty);
        Notify(AutomationEvents.TextPatternOnTextChanged);
        Notify(AutomationEvents.TextPatternOnTextSelectionChanged);
    }

    internal void SelectOffsets(int anchor, int active) => SelectOffsets(anchor, active, false);

    private void SelectOffsets(int anchor, int active, bool upstream)
    {
        if (input == null || IsComposing) return;
        SetRange(Snap(anchor, anchor > active), Snap(active, active > anchor), upstream);
        Reveal(caret);
    }

    private void OnEditorScroll()
    {
        if (!paper.IsMouseCaptured && !IsComposing && CaretIndex is int i && i >= 0 &&
            !CaretBox(bands[i]).IntersectsWith(new Rect(paper.RenderSize)))
            ClearSelection();
        PositionInput();
    }

    internal void InsertText(string text) => InsertText(text, "typing");
    internal void PasteText(string text) => InsertText(text, "paste");

    private void InsertText(string text, string kind)
    {
        if (input != null && !IsComposing && caret >= 0)
            Replace(Capture(), Low, High, Normalize(text), kind);
    }

    private void Replace(Snapshot before, int start, int end, string replacement, string kind = "typing")
    {
        int suffix = before.Text.Length - end;
        void Reject(string reason)
        {
            if (document != before.Text || origin != before.Anchor || caret != before.Active)
                Display(before, start, suffix);
            if (!editingDocument) return;
            RejectedInput = replacement;
            EditRejected?.Invoke(reason);
        }
        if (!IsPlainText(replacement))
        {
            Reject("輸入含有保留物件、控制碼或不完整字元，請改用純文字。");
            return;
        }
        var next = string.Concat(before.Text.AsSpan(0, start), replacement, before.Text.AsSpan(end));
        bool changed = next != before.Text;
        if (editingDocument && changed && CheckProtection(before.Text, next, start, end, out bool revision) is { } reason)
        {
            if (revision)
            {
                if (document != before.Text || origin != before.Anchor || caret != before.Active)
                    Display(before, start, suffix);
                RevisionRequested?.Invoke(new(start, end, replacement, before.Active, ReadingOffset, "revision")
                    { Old = before.Text[start..end], Before = before.Position });
                return;
            }
            Reject(reason);
            return;
        }
        RejectedInput = null;
        int at = start + replacement.Length;
        Display(new(next, at, at, false, before.Scroll), start, suffix, before);
        if (changed && editingDocument)
        {
            if (kind == "typing" && start != end) kind = "replace";
            Edited?.Invoke(new(start, end, replacement, caret, ReadingOffset, kind)
            {
                Before = before.Position, After = DocumentPosition, Old = before.Text[start..end]
            });
        }
        else if (changed)
        {
            undo.Push(new(before, Capture(), start, end, replacement));
            redo.Clear();
            Edited?.Invoke(new(start, end, replacement, caret, ReadingOffset));
        }
        AnnounceEdit();
    }

    private void Replay(bool reverse)
    {
        if (editingDocument)
        {
            HistoryRequested?.Invoke(reverse);
            return;
        }
        if (!(reverse ? undo : redo).TryPop(out var change)) return;
        (reverse ? redo : undo).Push(change);
        int start = change.Start, end = change.End;
        string text = change.Replacement;
        if (reverse)
        {
            // An inserted combining mark or ZWJ may have fused with its neighbours.
            // Expand only the inverse patch to shared grapheme boundaries.
            int delta = change.Replacement.Length - (end - start);
            end += delta;
            int[] oldStops = [.. StringInfo.ParseCombiningCharacters(change.Before.Text), change.Before.Text.Length];
            start = Snap(start);
            while (Array.BinarySearch(oldStops, start) < 0) start = Snap(start - 1);
            end = Snap(end, true);
            while (Array.BinarySearch(oldStops, end - delta) < 0) end = Snap(end + 1, true);
            text = change.Before.Text[start..(end - delta)];
        }
        Display(reverse ? change.Before : change.After);
        Edited?.Invoke(new(start, end, text, caret, ReadingOffset, reverse ? "undo" : "redo"));
        AnnounceEdit();
    }

    internal bool EditKey(Key key, ModifierKeys modifiers, Action<string>? copyTo = null)
    {
        if (input == null || IsComposing || (modifiers & ~(ModifierKeys.Shift | ModifierKeys.Control)) != 0)
            return false;
        bool shift = modifiers.HasFlag(ModifierKeys.Shift);
        bool ctrl = modifiers.HasFlag(ModifierKeys.Control);
        switch (key)
        {
            case Key.Z when ctrl: Replay(!shift); break;
            case Key.Y when ctrl: Replay(false); break;
            case Key.A when ctrl: SelectOffsets(0, document.Length); break;
            case Key.C or Key.X when ctrl:
                if (High > Low)
                {
                    try
                    {
                        (copyTo ?? Clipboard.SetText)(SelectedText.Replace("\n", "\r\n"));
                        if (key == Key.X) InsertText("", "delete");
                    }
                    catch (ExternalException) { System.Media.SystemSounds.Beep.Play(); }
                }
                break;
            case Key.V when ctrl:
                if (caret >= 0)
                {
                    try
                    {
                        string text = Clipboard.GetText();
                        if (text.Length > 0) PasteText(text);
                    }
                    catch (ExternalException) { System.Media.SystemSounds.Beep.Play(); }
                }
                break;
            case Key.PageDown: ScrollPage(true); break;
            case Key.PageUp: ScrollPage(false); break;
            case Key.Space when caret < 0: ScrollPage(!shift); break;
            case Key.Space when !ctrl: InsertText(" "); break;
            case Key.Escape:
                if (origin != caret) SetRange(caret, caret, wrapEnd);
                else ClearSelection();
                break;
            case Key.Home or Key.End when ctrl:
                int edge = key == Key.Home ? 0 : document.Length;
                SelectOffsets(shift && origin >= 0 ? origin : edge, edge);
                break;
            case Key.Up or Key.Down or Key.Left or Key.Right when caret < 0:
                MoveScroll((key == Key.Down || key == (vertical ? Key.Left : Key.Right) ? 1 : -1) * scroll.SmallChange);
                break;
            case Key.Enter when caret >= 0 && !ctrl:
                InsertText(shift ? "\u2028" : "\n", shift ? "line" : "paragraph");
                break;
            case Key.Back or Key.Delete when caret >= 0 && !ctrl:
                int start = Low, end = High;
                if (start == end)
                {
                    if (key == Key.Back) start = Snap(start - 1);
                    else end = Snap(end + 1, true);
                }
                if (start != end) Replace(Capture(), start, end, "", "delete");
                break;
            case Key.Home or Key.End or Key.Up or Key.Down or Key.Left or Key.Right when caret >= 0 && !ctrl:
                MoveInsertion(key, shift);
                break;
            default: return false;
        }
        return true;
    }

    private void MoveInsertion(Key key, bool shift)
    {
        int index = CaretIndex;
        var line = bands[index];
        bool along = vertical ? key is Key.Up or Key.Down : key is Key.Left or Key.Right;
        int delta = key == Key.Down || key == (vertical ? Key.Left : Key.Right) ? 1 : -1;
        int next;
        bool upstream = false;
        if (key == Key.Home) next = line.Start;
        else if (along)
            next = !shift && High != Low ? delta < 0 ? Low : High : Snap(caret + delta, delta > 0);
        else
        {
            int column = key == Key.End ? int.MaxValue : line.Cells.TakeWhile(c => c.Glyph.Start < caret).Count();
            if (key != Key.End)
            {
                int i = index + delta;
                while (i >= 0 && i < bands.Count && (bands[i].Picture != null || bands[i].Label != null)) i += delta;
                if (i >= 0 && i < bands.Count) line = bands[i];
            }
            upstream = column >= line.Cells.Count;
            next = upstream ? line.Cells is [.., { Glyph.Break: true } last] ? last.Glyph.Start : line.End
                : line.Cells[column].Glyph.Start;
        }
        SelectOffsets(shift ? origin : next, next, upstream);
    }
}
