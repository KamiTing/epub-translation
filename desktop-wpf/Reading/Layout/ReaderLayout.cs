using System;
using System.Collections.Generic;
using System.IO;
using System.Windows;
using System.Windows.Media.Imaging;

namespace Workshop.Desktop;

internal sealed partial class ReaderSurface
{
    // All pagination and hit testing use (along line, distance from first line).
    // A column uses the same coordinates as a horizontal line until final painting.
    private readonly record struct Cell(Cluster Glyph, double Along, double Advance);
    private sealed record Band(Row Row, double InitialTop, double Depth, double Em, List<Cell> Cells,
        string? Label = null, bool Warning = false, ReaderPicture? Picture = null, bool Trailing = false)
    {
        public double Top { get; set; } = InitialTop;
        public double Bottom => Top + Depth;
        public int Start => Cells.Count == 0 ? Trailing ? Row.End : Row.Start : Cells[0].Glyph.Start;
        public int End => Cells.Count == 0 ? Start : Cells[^1].Glyph.End;
    }

    private readonly List<Band> bands = [];
    private readonly List<int> textLines = [];
    private bool vertical;
    private double em = 21;
    private double lineLength;
    private double margin;
    private double Viewport => vertical ? paper.ActualWidth : paper.ActualHeight;
    private double AlongSize => vertical ? paper.ActualHeight : paper.ActualWidth;
    private double Offset => scroll.Value;
    private IReadOnlyDictionary<string, byte[]> images = new Dictionary<string, byte[]>();
    private readonly Dictionary<string, BitmapSource?> bitmaps = [];

    private BitmapSource? Decode(ReaderPicture picture)
    {
        if (bitmaps.TryGetValue(picture.Resource, out var cached)) return cached;
        BitmapSource? result = null;
        if (images.TryGetValue(picture.Resource, out var bytes) && bytes.Length > 0)
        {
            try
            {
                using var stream = new MemoryStream(bytes, writable: false);
                var frame = BitmapFrame.Create(stream, BitmapCreateOptions.DelayCreation |
                    BitmapCreateOptions.IgnoreColorProfile, BitmapCacheOption.None);
                int width = frame.PixelWidth, height = frame.PixelHeight;
                stream.Position = 0;
                var image = new BitmapImage();
                image.BeginInit();
                image.CreateOptions = BitmapCreateOptions.IgnoreColorProfile;
                // Limit decoded memory when a window contains many illustrations.
                int edge = Math.Clamp((int)Math.Sqrt(24_000_000d / images.Count), 256, 1800);
                if (width >= height && width > edge) image.DecodePixelWidth = edge;
                else if (height > edge) image.DecodePixelHeight = edge;
                image.CacheOption = BitmapCacheOption.OnLoad;
                image.StreamSource = stream;
                image.EndInit();
                image.Freeze();
                result = image;
            }
            catch (Exception ex) when (ex is not OutOfMemoryException)
            {
                // Invalid or unavailable WIC codecs show the book's alternative text.
            }
        }
        return bitmaps[picture.Resource] = result;
    }

    private void Paginate(ReaderAnchor? anchor)
    {
        bands.Clear();
        textLines.Clear();
        lineLength = Math.Max(em, Math.Min(AlongSize - Math.Min(AlongSize * .12, 70), em * 38));
        if (editingDocument && AlongSize == 0) lineLength = em * 38;
        margin = Math.Max(0, (AlongSize - lineLength) / 2);
        double top = em;
        for (int index = 0; index < rows.Count; index++)
        {
            var row = rows[index];
            // Wrap joined text only once. Each cluster still points into the
            // original row, including inline art, emphasis and ruby offsets.
            var clusters = row.Clusters;
            while (index+1 < rows.Count && rows[index+1].Joined &&
                   rows[index].Paragraph.After is not { Count: > 0 } &&
                   rows[index+1].Paragraph.Before is not { Count: > 0 })
            {
                if (ReferenceEquals(clusters,row.Clusters)) clusters = [.. row.Clusters];
                clusters.AddRange(rows[++index].Clusters);
            }
            LayoutRow(row, rows[index], clusters, ref top, bands);
        }

        UpdateExtent(top);
        scroll.Value = anchor != null && Locate(anchor) is int offset ? Destination(offset) : 0;
    }

    private void LayoutRow(Row row, Row last, List<Cluster> clusters, ref double cursor, List<Band> target)
    {
        double top = cursor;
        var p = row.Paragraph;
        if (row.First)
        {
            top += em * 1.65 * Math.Clamp(p.BlankLines, 0, 100);
            Pictures(row, p.Before);
            if (!string.IsNullOrWhiteSpace(p.Status)) Label(row, p.Status, true);
        }
        if (row.Caption.Length > 0) Label(row, row.Caption, false);
        var size = em * (p.Tag switch { "h1" => 1.4, "h2" => 1.25, "h3" => 1.15, _ => 1 });
        Wrap(row, clusters, size, ref top, target);
        top += em * (last.Last ? .56 : .24);
        if (last.Last) Pictures(last, last.Paragraph.After, true);
        cursor = top;

        void Label(Row row, string value, bool warning)
        {
            double size = Math.Clamp(em * .7, 13, 18);
            target.Add(new(row, top, size * 1.8, size, [], value, warning));
            top += size * 1.8;
        }
        void Pictures(Row row, IReadOnlyList<ReaderPicture>? list, bool trailing = false)
        {
            if (list == null) return;
            foreach (var picture in list)
            {
                var image = Decode(picture);
                double dimension = image == null ? em * 2.5 : Math.Min(Viewport * .82, lineLength *
                    (vertical ? (double)image.PixelWidth / image.PixelHeight : (double)image.PixelHeight / image.PixelWidth));
                target.Add(new(row, top, dimension, em, [], Picture: picture, Trailing: trailing));
                top += dimension + em;
            }
        }
    }

    private void UpdateExtent(double top)
    {
        scroll.ViewportSize = Viewport;
        scroll.SmallChange = 1.72 * em;
        scroll.LargeChange = Math.Max(em, Viewport - em * 2);
        scroll.Maximum = Math.Max(0, top + .5 * em - Viewport);
        scroll.Visibility = scroll.Maximum > 0 ? Visibility.Visible : Visibility.Hidden;
        paper.InvalidateVisual();
    }

    private void Wrap(Row row, List<Cluster> clusters, double size, ref double top, List<Band>? target = null)
    {
        int start = 0;
        do
        {
            var cells = new List<Cell>();
            double extent = 0;
            int next = start;
            int split = -1;
            for (; next < clusters.Count; next++)
            {
                var glyph = clusters[next];
                if (glyph.Break)
                {
                    cells.Add(new(glyph, extent, 0));
                    next++;
                    break;
                }
                if (next > start && CanBreak(clusters[next - 1], glyph)) split = next;
                var advance = Advance(glyph, size);
                if (extent + advance > lineLength + .01 && next > start)
                {
                    // Avoid a one-character line when breaking an overlong word or ruby.
                    if (split > start && split - start > cells.Count / 3)
                    {
                        cells.RemoveRange(split - start, next - split);
                        next = split;
                    }
                    break;
                }
                cells.Add(new(glyph, extent, advance));
                extent += advance;
            }
            if (!editingDocument) textLines.Add(bands.Count);
            var owner = editingDocument || cells.Count == 0 ? row : RowAt(cells[0].Glyph.Start);
            (target ?? bands).Add(new(owner, top, size * 1.72, size, cells));
            top += size * 1.72;
            start = next;
        } while (start < clusters.Count);
    }

    private static bool CanBreak(Cluster a, Cluster b)
    {
        if (a.Ruby != null && ReferenceEquals(a.Ruby, b.Ruby)) return false;
        if (a.Text.Length == 0 || b.Text.Length == 0) return true;
        char left = a.Text[^1], right = b.Text[0];
        if (char.IsAsciiLetterOrDigit(left) && char.IsAsciiLetterOrDigit(right)) return false;
        return !"「『（［【〈《〔〖｛“‘([{".Contains(left) &&
            !"」』）］】〉》〕〗｝”’、。，．！？：；…ーぁぃぅぇぉゃゅょっァィゥェォャュョッ.,?!:;)]}".Contains(right);
    }

    private double Advance(Cluster glyph, double size)
    {
        if (glyph.Image != null) return size * 1.35;
        if (glyph.Text == "\t") return size * 2;
        double width = vertical || glyph.Text[0] >= 0x2E80 ? size :
            Math.Max(.2 * size, Format(glyph.Text, size, Ink, glyph.Face).WidthIncludingTrailingWhitespace);
        if (glyph.Ruby is { } ruby)
            width = Math.Max(width, size * .5 * (ruby.Offsets.Length - 1) *
                glyph.Text.Length / (ruby.End - ruby.Start));
        return Math.Min(lineLength, width);
    }

    private Rect Bounds(double along, double across, double width, double depth) => vertical
        ? new Rect(Viewport - (across - Offset) - depth, margin + along, depth, width)
        : new Rect(margin + along, across - Offset, width, depth);

    private int BandIndex(double position)
    {
        int first = 0, last = bands.Count;
        while (last > first)
        {
            int mid = (first + last) / 2;
            if (bands[mid].Bottom <= position) first = mid + 1;
            else last = mid;
        }
        return Math.Min(first, bands.Count - 1);
    }

    private IEnumerable<Band> VisibleBands()
    {
        int index = BandIndex(Offset);
        while (index >= 0 && index < bands.Count && bands[index].Top < Offset + Viewport)
            yield return bands[index++];
    }

    private int IndexFor(int offset)
    {
        int count = editingDocument ? bands.Count : textLines.Count;
        if (count == 0) return -1;
        // Captions and standalone pictures share the row anchor. Searching their
        // offsets together with text would break sort order after long paragraphs.
        int first = 0, last = count;
        while (last - first > 1)
        {
            int mid = (first + last) / 2;
            if (bands[editingDocument ? mid : textLines[mid]].Start <= offset) first = mid;
            else last = mid;
        }
        if (!editingDocument) return textLines[first];
        // Standalone images at the end share the final text offset. They are
        // never a caret destination, even when the last line is empty.
        while (first > 0 && bands[first].Trailing) first--;
        return first;
    }

    private double Destination(int offset)
    {
        int index = IndexFor(offset);
        if (index < 0) return 0;
        if (offset == 0 && bands[index].Row.Text.Length == 0) return 0;
        if (offset == bands[index].Row.Start)
            while (index > 0 && bands[index - 1].Row == bands[index].Row &&
                bands[index - 1].Label != null) index--;
        return Math.Clamp(bands[index].Top - em * .5, 0, scroll.Maximum);
    }
}
