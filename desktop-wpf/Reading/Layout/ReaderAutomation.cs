using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Automation.Peers;
using System.Windows.Automation.Provider;
using System.Windows.Automation.Text;

namespace Workshop.Desktop;

internal sealed partial class ReaderSurface
{
    protected override AutomationPeer OnCreateAutomationPeer() => new ReaderPeer(this);

    // The text pattern exposes the same buffer, grapheme boundaries and selection as
    // mouse and keyboard input. Ruby and alternative text never change edit offsets.
    private sealed class ReaderPeer(ReaderSurface surface) : FrameworkElementAutomationPeer(surface), ITextProvider
    {
        internal ReaderSurface Surface => surface;
        internal IRawElementProviderSimple Provider => ProviderFromPeer(this);
        protected override string GetClassNameCore() => nameof(ReaderSurface);
        protected override AutomationControlType GetAutomationControlTypeCore() => AutomationControlType.Document;
        public override object? GetPattern(PatternInterface patternInterface) =>
            patternInterface == PatternInterface.Text ? this : base.GetPattern(patternInterface);

        public SupportedTextSelection SupportedTextSelection => SupportedTextSelection.Single;
        public ITextRangeProvider DocumentRange => new ReaderRange(this, 0, surface.document.Length);
        public ITextRangeProvider[] GetSelection() => surface.Low < 0 ? [] :
            [new ReaderRange(this, surface.Low, surface.High)];
        public ITextRangeProvider[] GetVisibleRanges() => surface.VisibleBands()
            .Where(b => b.Cells.Count != 0)
            .Select(b => (ITextRangeProvider)new ReaderRange(this, b.Start, b.End)).ToArray();
        public ITextRangeProvider RangeFromChild(IRawElementProviderSimple childElement) =>
            throw new ArgumentException("正文沒有嵌入式控制項。", nameof(childElement));
        public ITextRangeProvider RangeFromPoint(Point screenLocation)
        {
            int at = surface.Hit(surface.paper.PointFromScreen(screenLocation), out var glyph);
            // RangeFromPoint identifies the character under the pointer, even in
            // its trailing half where a mouse click would place the caret after it.
            if (glyph != null) at = glyph.Start;
            return new ReaderRange(this, at, at);
        }
    }

    private sealed class ReaderRange(ReaderPeer peer, int from, int to) : ITextRangeProvider
    {
        private readonly string text = peer.Surface.document;
        private int start = from;
        private int end = to;
        private ReaderSurface Surface => ReferenceEquals(peer.Surface.document, text)
            ? peer.Surface : throw new ElementNotAvailableException();
        private int Endpoint(TextPatternRangeEndpoint side) => side == TextPatternRangeEndpoint.Start ? start : end;
        private ReaderRange SameDocument(ITextRangeProvider other) =>
            other is ReaderRange range && range.Surface == Surface ? range : throw new ArgumentException(nameof(other));
        private void Set(TextPatternRangeEndpoint side, int position)
        {
            if (side == TextPatternRangeEndpoint.Start)
            {
                start = position;
                end = Math.Max(start, end);
            }
            else
            {
                end = position;
                start = Math.Min(start, end);
            }
        }

        public ITextRangeProvider Clone()
        {
            _ = Surface; // Reject a range left over from an earlier page.
            return new ReaderRange(peer, start, end);
        }
        public bool Compare(ITextRangeProvider range) =>
            range is ReaderRange r && r.Surface == Surface && start == r.start && end == r.end;
        public int CompareEndpoints(TextPatternRangeEndpoint endpoint, ITextRangeProvider targetRange,
            TextPatternRangeEndpoint targetEndpoint) =>
            Endpoint(endpoint).CompareTo(SameDocument(targetRange).Endpoint(targetEndpoint));
        public string GetText(int maxLength) =>
            text.Substring(start, maxLength < 0 ? end - start : Math.Min(end - start, maxLength));
        public ITextRangeProvider? FindText(string query, bool backward, bool ignoreCase)
        {
            if (string.IsNullOrEmpty(query)) return null;
            var comparison = ignoreCase ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal;
            var content = text.AsSpan(start, end - start);
            int index = backward ? content.LastIndexOf(query, comparison) : content.IndexOf(query, comparison);
            return index < 0 ? null : new ReaderRange(peer, Surface.Snap(start + index),
                Surface.Snap(start + index + query.Length, true));
        }

        public object GetAttributeValue(int attributeId) => attributeId == TextPatternIdentifiers.IsReadOnlyAttribute.Id
            ? Surface.input == null : AutomationElementIdentifiers.NotSupported;
        public ITextRangeProvider? FindAttribute(int attributeId, object value, bool backward) =>
            attributeId == TextPatternIdentifiers.IsReadOnlyAttribute.Id && value is bool readOnly &&
            readOnly == (Surface.input == null) ? Clone() : null;
        public IRawElementProviderSimple[] GetChildren() => [];
        public IRawElementProviderSimple GetEnclosingElement() => peer.Provider;
        public void Select() { if (Surface.rows.Count > 0) Surface.SetRange(start, end); }
        public void AddToSelection() => throw new InvalidOperationException("僅能選取一段連續範圍。");
        public void RemoveFromSelection() => Surface.ClearSelection();
        public void ScrollIntoView(bool alignToTop)
        {
            if (alignToTop) Surface.scroll.Value = Surface.Destination(start);
            else if (Surface.IndexFor(end) is int index && index >= 0)
                Surface.scroll.Value = Math.Clamp(Surface.bands[index].Bottom - Surface.Viewport, 0, Surface.scroll.Maximum);
        }

        public double[] GetBoundingRectangles()
        {
            var rectangles = new List<double>();
            var s = Surface;
            foreach (var band in s.VisibleBands())
            {
                if (band.Start > end || band.End < start || band.Cells.Count == 0) continue;
                Rect rect = Rect.Empty;
                foreach (var cell in band.Cells)
                {
                    if (cell.Glyph.Start >= end || cell.Glyph.End <= start || cell.Glyph.Image != null) continue;
                    rect.Union(s.Bounds(cell.Along, band.Top + band.Em * .57, cell.Advance, band.Em * 1.1));
                }
                rect.Intersect(new Rect(s.paper.RenderSize));
                if (rect.IsEmpty || rect.Width <= 0 || rect.Height <= 0) continue;
                var left = s.paper.PointToScreen(rect.TopLeft);
                var right = s.paper.PointToScreen(rect.BottomRight);
                rectangles.AddRange([left.X, left.Y, right.X - left.X, right.Y - left.Y]);
            }
            return rectangles.ToArray();
        }

        private int[] Stops(TextUnit unit)
        {
            var s = Surface;
            // Only automation requests a document-wide array. Ordinary navigation
            // and edits use the stops of the containing paragraph.
            int[] Characters() => s.editingDocument
                ? s.rows.SelectMany(r => r.Stops!.Select(i => r.Start + i)).ToArray() : s.boundaries;
            if (unit == TextUnit.Character) return Characters();
            IEnumerable<int> stops = unit switch
            {
                TextUnit.Paragraph => s.rows.Where(r => !r.Joined).Select(r => r.Start),
                TextUnit.Line => s.bands.Where(b => b.Cells.Count > 0).Select(b => b.Start),
                TextUnit.Word => Characters().Where(i => i == 0 || i == text.Length ||
                    !char.IsAsciiLetterOrDigit(text[i-1]) || !char.IsAsciiLetterOrDigit(text[i])),
                _ => []
            };
            return stops.Prepend(0).Append(text.Length).Distinct().ToArray();
        }

        private static int Before(int[] stops, int offset)
        {
            int index = Array.BinarySearch(stops, offset);
            return index >= 0 ? index : ~index - 1;
        }

        public void ExpandToEnclosingUnit(TextUnit unit)
        {
            var stops = Stops(unit);
            int i = Before(stops, start);
            start = stops[i];
            end = UnitEnd(stops, i, unit);
        }

        // A visible line or paragraph can contain several original rows. Only
        // trim a synthetic separator, never the remainder of a joined line.
        private int UnitEnd(int[] stops, int index, TextUnit unit)
        {
            int limit = stops[Math.Min(index + 1, stops.Length - 1)];
            if ((unit is TextUnit.Paragraph or TextUnit.Line) && limit > stops[index] &&
                limit < text.Length && text[limit-1] == '\n' && Surface.RowAt(limit).Start == limit &&
                !Surface.RowAt(limit).Joined) return limit-1;
            return limit;
        }

        public int Move(TextUnit unit, int count)
        {
            if (count == 0) return 0;
            var stops = Stops(unit);
            int i = Before(stops, start);
            bool collapsed = start == end;
            int next = (int)Math.Clamp((long)i + count, 0, stops.Length - 1);
            if (!collapsed && next == stops.Length - 1) next = Math.Max(0, next - 1);
            start = stops[next];
            end = collapsed ? start : UnitEnd(stops, next, unit);
            return next - i;
        }
        public int MoveEndpointByUnit(TextPatternRangeEndpoint endpoint, TextUnit unit, int count)
        {
            if (count == 0) return 0;
            var stops = Stops(unit);
            int at = Endpoint(endpoint);
            int i = Before(stops, at);
            if (count < 0 && at > stops[i]) i++;
            int next = (int)Math.Clamp((long)i + count, 0, stops.Length - 1);
            Set(endpoint, stops[next]);
            return next - i;
        }

        public void MoveEndpointByRange(TextPatternRangeEndpoint endpoint, ITextRangeProvider targetRange,
            TextPatternRangeEndpoint targetEndpoint) => Set(endpoint, SameDocument(targetRange).Endpoint(targetEndpoint));
    }
}
