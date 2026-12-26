using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Automation.Peers;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Threading;

namespace Workshop.Desktop;

internal sealed partial class ReaderSurface : UserControl
{
    private sealed class Paper(ReaderSurface owner) : FrameworkElement
    {
        protected override void OnRender(DrawingContext dc)
        {
            dc.DrawRectangle(Brushes.Transparent, null, new Rect(RenderSize));
            owner.Paint(dc);
        }
    }

    private readonly Paper paper;
    private readonly ScrollBar scroll = new() { Orientation = Orientation.Vertical, Focusable = false };
    private int origin = -1, caret = -1;
    private int Low => Math.Min(origin, caret);
    private int High => Math.Max(origin, caret);
    private bool changing;
    private Point pressed;
    private int pressOffset;
    private DispatcherTimer? dragTimer;

    internal event EventHandler? PositionChanged;
    internal event EventHandler? SelectionChanged;
    internal ReaderAnchor? SelectionStart => Low < 0 ? null : RowAt(Low).Anchor(Low, High);
    // A flow boundary has no separator. The exclusive end belongs to the
    // last selected character, while a collapsed caret belongs to its right.
    private Row LastSelectedRow => RowAt(High > Low ? High-1 : High);
    internal ReaderAnchor? SelectionEnd => Low < 0 ? null : LastSelectedRow.Anchor(Low, High);
    internal bool CrossParagraph => Low >= 0 && RowAt(Low) != LastSelectedRow;
    internal ReaderAnchor? Selection => CrossParagraph ? null : SelectionStart;
    internal string SelectedText => Low < 0 ? "" : document[Low..High];
    internal bool SelectionVisible
    {
        get
        {
            int index = Low < 0 ? -1 : IndexFor(Low);
            return index >= 0 && bands[index].Bottom > Offset && bands[index].Top < Offset + Viewport;
        }
    }
    internal bool AtStart => Offset < .5;
    internal bool AtEnd => Offset >= scroll.Maximum - .5;
    private Band? LeadingBand
    {
        get
        {
            if (bands.Count == 0) return null;
            int index = BandIndex(Offset);
            if (bands[index].Bottom - Offset < em * .65 && index + 1 < bands.Count) index++;
            return bands[index];
        }
    }
    internal ReaderAnchor? Position
    {
        get
        {
            var band = LeadingBand;
            return band?.Row.Anchor(band.Start, band.Start);
        }
    }

    // Pictures do not occupy editable text offsets. Keep the actual image in view
    // when a resize or direction change reflows the current set of paragraphs.
    private void RestoreLeadingBand(Band? previous, double oldOffset)
    {
        if (previous == null) return;
        Band? current = null;
        if (previous.Picture != null)
            current = bands.FirstOrDefault(b => ReferenceEquals(b.Row.Paragraph, previous.Row.Paragraph)
                && ReferenceEquals(b.Picture, previous.Picture) && b.Trailing == previous.Trailing);
        else if ((previous.Cells.Count != 0 || input != null) && IndexFor(previous.Start) is int i && i >= 0)
            current = bands[i];
        if (current == null) return;
        double delta = oldOffset - previous.Top;
        if (delta > 0 && previous.Depth > 0) delta *= current.Depth / previous.Depth;
        scroll.Value = Math.Clamp(current.Top + delta, 0, scroll.Maximum);
    }

    public ReaderSurface()
    {
        Focusable = true;
        IsTabStop = true;
        AutomationProperties.SetAutomationId(this, "ReaderSurface");
        AutomationProperties.SetName(this, "閱讀正文");
        paper = new(this) { ClipToBounds = true, Cursor = Cursors.IBeam };
        var panel = new DockPanel();
        DockPanel.SetDock(scroll, Dock.Right);
        panel.Children.Add(scroll);
        panel.Children.Add(paper);
        Content = panel;
        scroll.ValueChanged += (_, _) =>
        {
            if (changing) return;
            pendingPosition = null;
            if (input != null) OnEditorScroll();
            paper.InvalidateVisual();
            PositionChanged?.Invoke(this, EventArgs.Empty);
        };
        paper.SizeChanged += (_, _) =>
        {
            var anchor = AtStart ? null : Position;
            var leading = AtStart ? null : LeadingBand;
            double oldOffset = Offset;
            int active = input == null ? Low : caret;
            int i = active < 0 ? -1 : IndexFor(active);
            bool keepSelection = i >= 0 && (editingDocument && scroll.ViewportSize == 0 ||
                bands[i].Bottom > Offset && bands[i].Top < Offset + scroll.ViewportSize);
            changing = true;
            try
            {
                Paginate(anchor);
                if (pendingPosition != null) ApplyPosition(pendingPosition);
                else
                {
                    RestoreLeadingBand(leading, oldOffset);
                    if (keepSelection && document.Length > 0) Reveal(active);
                }
            }
            finally { changing = false; }
            PositionChanged?.Invoke(this, EventArgs.Empty);
        };
        paper.MouseLeftButtonDown += Press;
        paper.MouseMove += Drag;
        paper.MouseLeftButtonUp += Release;
        paper.LostMouseCapture += (_, _) => dragTimer?.Stop();
        IsKeyboardFocusWithinChanged += (_, _) => paper.InvalidateVisual();
    }

    internal void SetPage(IReadOnlyList<ReaderParagraph> paragraphs, IReadOnlyDictionary<string, byte[]> images,
        ReaderView view, bool vertical, double fontSize, IEnumerable<string> people, IEnumerable<string> terms,
        ReaderAnchor? anchor = null)
    {
        // Never apply the starting point of a drag on a previous page to this one.
        if (input != null) DetachEditor();
        if (paper.IsMouseCaptured) paper.ReleaseMouseCapture();
        var previousImage = anchor == Position && LeadingBand?.Picture != null ? LeadingBand : null;
        double oldOffset = Offset;
        // Keep the selected sentence at its relative position during reflow.
        double? fraction = anchor != null && SelectionVisible && SelectionStart == anchor && Viewport > 0
            ? Math.Clamp((bands[IndexFor(Low)].Top - Offset) / Viewport, 0, .9) : null;
        changing = true;
        try
        {
            this.vertical = vertical;
            em = Math.Clamp(fontSize, 10, 80);
            if (!ReferenceEquals(this.images, images)) bitmaps.Clear();
            this.images = images;
            formats.Clear();
            BuildText(paragraphs, view, people, terms);
            origin = caret = -1;
            Paginate(anchor);
            if (previousImage != null) RestoreLeadingBand(previousImage, oldOffset);
            if (anchor != null && document.Length > 0 && Locate(anchor) is int offset)
            {
                SetRange(offset, EndOffset(anchor, offset));
                if (fraction != null)
                {
                    scroll.Value = Math.Clamp(bands[IndexFor(offset)].Top - fraction.Value * Viewport, 0, scroll.Maximum);
                    Reveal(offset);
                }
            }
        }
        finally { changing = false; }
        SelectionChanged?.Invoke(this, EventArgs.Empty);
        PositionChanged?.Invoke(this, EventArgs.Empty);
        Notify(AutomationEvents.TextPatternOnTextChanged);
    }

    private int? Locate(ReaderAnchor anchor)
    {
        var row = rows.FirstOrDefault(r => r.Paragraph.Id == anchor.Id && r.Source == anchor.IsSource)
            ?? rows.FirstOrDefault(r => r.Paragraph.Id == anchor.Id);
        return row == null ? null : row.Source == anchor.IsSource
            ? Snap(row.Start + Math.Clamp(anchor.Start, 0, row.Text.Length)) : row.Start;
    }

    private int EndOffset(ReaderAnchor anchor, int offset)
    {
        var row = RowAt(offset);
        if (row.Source != anchor.IsSource || anchor.Length <= 0) return offset;
        return Snap(row.Start + (int)Math.Clamp((long)anchor.Start + anchor.Length, 0, row.Text.Length), true);
    }

    internal void GoTo(ReaderAnchor anchor)
    {
        if (Locate(anchor) is not int offset) return;
        if (SelectionVisible && Selection == anchor) return;
        scroll.Value = Destination(offset);
        SetRange(offset, EndOffset(anchor, offset));
    }

    internal void ScrollToEdge(bool end) => scroll.Value = end ? scroll.Maximum : 0;
    internal void ScrollPage(bool forward) => MoveScroll(forward ? scroll.LargeChange : -scroll.LargeChange);
    private void MoveScroll(double delta) => scroll.Value = Math.Clamp(Offset + delta, 0, scroll.Maximum);
    internal void ClearSelection() => SetRange(-1, -1);

    private void SetRange(int from, int to, bool upstream = false)
    {
        if (IsComposing && !changing) return;
        if (from < 0 || to < 0 || from > document.Length || to > document.Length)
            from = to = -1;
        if (origin == from && caret == to && wrapEnd == upstream) return;
        wrapEnd = upstream;
        origin = from;
        caret = to;
        paper.InvalidateVisual();
        if (changing) return;
        pendingPosition = null;
        if (input != null) UpdateInputFocus();
        SelectionChanged?.Invoke(this, EventArgs.Empty);
        Notify(AutomationEvents.TextPatternOnTextSelectionChanged);
    }

    private void Notify(AutomationEvents change)
    {
        if (AutomationPeer.ListenerExists(change))
            UIElementAutomationPeer.FromElement(this)?.RaiseAutomationEvent(change);
    }

    private void Reveal(int offset)
    {
        if (input != null && Viewport <= 0) return;
        int i = input != null && offset == caret ? CaretIndex : IndexFor(offset);
        if (i < 0) return;
        if (bands[i].Top < Offset) scroll.Value = Destination(input == null ? offset : bands[i].Start);
        else if (bands[i].Bottom > Offset + Viewport)
            scroll.Value = Math.Clamp(bands[i].Bottom - Viewport, 0, scroll.Maximum);
    }

    private int Hit(Point at, out Cluster? cluster) => Hit(at, out cluster, out _);

    private int Hit(Point at, out Cluster? cluster, out bool upstream)
    {
        cluster = null;
        upstream = false;
        double along = (vertical ? at.Y : at.X) - margin;
        double across = vertical ? Viewport - at.X : at.Y;
        int index = BandIndex(Offset + across);
        if (index < 0) return 0;
        var line = bands[index];
        if (index > 0 && line.Top - Offset - across > Offset + across - bands[index - 1].Bottom)
            line = bands[index - 1];
        foreach (var cell in line.Cells)
        {
            if (input != null && cell.Glyph.Break) return cell.Glyph.Start;
            if (cell.Along + cell.Advance <= along) continue;
            if (along >= cell.Along) cluster = cell.Glyph;
            if (along < cell.Along + cell.Advance / 2) return cell.Glyph.Start;
            upstream = input != null && cell.Glyph.End == line.End;
            return cell.Glyph.End;
        }
        upstream = input != null && line.Cells.Count != 0;
        return line.End;
    }

    private void Press(object sender, MouseButtonEventArgs e)
    {
        if (rows.Count == 0 || IsComposing) return;
        if (!IsKeyboardFocusWithin || input == null) Focus();
        if (document.Length == 0 && input == null) return;
        pressed = e.GetPosition(paper);
        int offset = Hit(pressed, out var glyph, out bool upstream);
        if (input != null && glyph == null && document.Length > 0 && !Keyboard.Modifiers.HasFlag(ModifierKeys.Shift))
        {
            // Empty lines and the gap beside an insertion point are clickable;
            // clicking the surrounding page returns to reading.
            int index = IndexFor(offset);
            if (upstream && index > 0 && bands[index - 1].End == offset) index--;
            var line = bands[index];
            double extent = line.Cells.Count == 0 ? 0 : line.Cells[^1].Along + line.Cells[^1].Advance;
            if (extent == 0) extent = lineLength;
            if (!Bounds(-em * .5, line.Top, extent + em, line.Depth).Contains(pressed))
            {
                ClearSelection();
                e.Handled = true;
                return;
            }
        }
        pressOffset = offset;
        if (Keyboard.Modifiers.HasFlag(ModifierKeys.Shift) && origin >= 0)
        {
            pressOffset = origin;
            SetRange(origin, offset, upstream);
        }
        else if (e.ClickCount >= 3) SetRange(RowAt(offset).Start, RowAt(offset).End);
        else if (glyph?.Hit is { } hit && (input == null || e.ClickCount == 2))
        {
            int basis = glyph.RelativeTo?.Start ?? 0;
            SetRange(basis + hit.Start, basis + hit.End);
        }
        else if (e.ClickCount == 2 && glyph != null) SetRange(glyph.Start, glyph.End);
        else SetRange(offset, offset, upstream);
        paper.CaptureMouse();
        e.Handled = true;
    }

    private void Drag(object sender, MouseEventArgs e)
    {
        if (!paper.IsMouseCaptured || e.LeftButton != MouseButtonState.Pressed) return;
        var at = e.GetPosition(paper);
        if ((at - pressed).Length < 2) return;
        double across = vertical ? Viewport - at.X : at.Y;
        if (editingDocument)
        {
            // Holding the pointer at the edge must keep extending a selection
            // even after MouseMove stops. Release/capture loss ends the timer.
            if (across < em * .5 || across > Viewport - em * .5)
            {
                if (dragTimer == null)
                {
                    dragTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(60) };
                    dragTimer.Tick += ExtendDrag;
                }
                dragTimer.Start();
            }
            else dragTimer?.Stop();
            SetRange(pressOffset, Hit(at, out _, out bool tail), tail);
            return;
        }
        if (across < 0 || across > Viewport) MoveScroll(across < 0 ? -em : em);
        SetRange(pressOffset, Hit(at, out _, out bool upstream), upstream);
    }

    private void ExtendDrag(object? sender, EventArgs e)
    {
        var at = Mouse.GetPosition(paper);
        double across = vertical ? Viewport - at.X : at.Y;
        if (!editingDocument || !paper.IsMouseCaptured || Mouse.LeftButton != MouseButtonState.Pressed ||
            IsComposing || (at - pressed).Length < 2 || across >= em * .5 && across <= Viewport - em * .5)
        {
            dragTimer?.Stop();
            return;
        }
        MoveScroll(across < em * .5 ? -em : em);
        SetRange(pressOffset, Hit(at, out _, out bool upstream), upstream);
    }

    private void Release(object sender, MouseButtonEventArgs e)
    {
        bool captured = paper.IsMouseCaptured;
        paper.ReleaseMouseCapture();
        if (!captured || input == null || IsComposing || caret < 0) return;
        // Mouse capture may end without a final MouseMove. Also restore the
        // native input target when the click left the selection unchanged.
        var at = e.GetPosition(paper);
        if ((at - pressed).Length >= 2)
            SetRange(pressOffset, Hit(at, out _, out bool upstream), upstream);
        Reveal(caret);
        if (!input.IsKeyboardFocused) input.Focus();
        e.Handled = true;
    }

    protected override void OnMouseWheel(MouseWheelEventArgs e)
    {
        MoveScroll(-e.Delta / 120d * em * 4);
        e.Handled = true;
    }

    protected override void OnKeyDown(KeyEventArgs e)
    {
        if (input != null) { base.OnKeyDown(e); return; }
        if (rows.Count == 0) { base.OnKeyDown(e); return; }
        bool shift = Keyboard.Modifiers.HasFlag(ModifierKeys.Shift);
        bool ctrl = Keyboard.Modifiers.HasFlag(ModifierKeys.Control);
        switch (e.Key)
        {
            case Key.C when ctrl && Low >= 0 && High > Low:
                try { Clipboard.SetText(document[Low..High]); } catch (ExternalException) { System.Media.SystemSounds.Beep.Play(); }
                break;
            case Key.A when ctrl: SetRange(0, document.Length); break;
            case Key.Home when ctrl: ScrollToEdge(false); SetRange(0, 0); break;
            case Key.End when ctrl: ScrollToEdge(true); SetRange(document.Length, document.Length); break;
            case Key.PageDown: ScrollPage(true); break;
            case Key.PageUp: ScrollPage(false); break;
            case Key.Right or Key.Left or Key.Up or Key.Down when !ctrl:
                bool along = vertical ? e.Key is Key.Up or Key.Down : e.Key is Key.Right or Key.Left;
                int direction = e.Key == Key.Down || e.Key == (vertical ? Key.Left : Key.Right) ? 1 : -1;
                if (document.Length == 0)
                {
                    MoveScroll(direction * scroll.SmallChange);
                    break;
                }
                bool restart = caret < 0 || !shift && !SelectionVisible;
                var current = restart ? bands[BandIndex(Offset)].Start : caret;
                int next;
                if (along)
                {
                    int i = Array.BinarySearch(boundaries, Snap(current));
                    next = boundaries[Math.Clamp(i + direction, 0, boundaries.Length - 1)];
                }
                else
                {
                    int i = IndexFor(current);
                    var target = i + direction;
                    while (target >= 0 && target < bands.Count && bands[target].Cells.Count == 0) target += direction;
                    if (target < 0 || target >= bands.Count) next = direction < 0 ? 0 : document.Length;
                    else
                    {
                        int column = bands[i].Cells.TakeWhile(c => c.Glyph.Start < current).Count();
                        var cells = bands[target].Cells;
                        // A wrapped line's end is also the start of the next line.
                        // Choosing it for a short line can make Up loop forever.
                        next = cells[Math.Min(column, cells.Count - 1)].Glyph.Start;
                    }
                }
                SetRange(shift ? origin < 0 ? current : origin : next, next);
                Reveal(next);
                break;
            default: base.OnKeyDown(e); return;
        }
        e.Handled = true;
    }
}
