using System;
using System.Collections.Generic;
using System.Globalization;
using System.Windows;
using System.Windows.Media;

namespace Workshop.Desktop;

internal sealed partial class ReaderSurface
{
    private static SolidColorBrush ColorBrush(byte r, byte g, byte b)
    {
        var brush = new SolidColorBrush(Color.FromRgb(r, g, b));
        brush.Freeze();
        return brush;
    }

    private static readonly Brush Ink = ColorBrush(231, 236, 238), Dim = ColorBrush(166, 185, 197),
        Mint = ColorBrush(141, 224, 199), Gold = ColorBrush(237, 199, 141), Selected = ColorBrush(57, 92, 123),
        Person = ColorBrush(31, 62, 59), Term = ColorBrush(63, 54, 41);
    private static readonly FontFamily Family = new(
        "Microsoft JhengHei UI, Yu Gothic UI, MingLiU-ExtB, PMingLiU-ExtB, Segoe UI Emoji, Global User Interface");
    private static readonly CultureInfo Culture = CultureInfo.GetCultureInfo("zh-TW");
    private readonly Dictionary<(string, double, Brush, Face), FormattedText> formats = [];

    protected override void OnDpiChanged(DpiScale oldDpi, DpiScale newDpi)
    {
        base.OnDpiChanged(oldDpi, newDpi);
        formats.Clear();
        paper.InvalidateVisual();
    }

    private FormattedText Format(string text, double size, Brush color, Face style = Face.Normal)
    {
        var key = (text, size, color, style);
        if (formats.TryGetValue(key, out var format)) return format;
        if (formats.Count >= 4096) formats.Clear();
        var face = new Typeface(Family, style.HasFlag(Face.Italic) ? FontStyles.Italic : FontStyles.Normal,
            style.HasFlag(Face.Bold) ? FontWeights.Bold : FontWeights.Normal, FontStretches.Normal);
        double scale = VisualTreeHelper.GetDpi(this).PixelsPerDip;
        try
        {
            format = new FormattedText(text, Culture, FlowDirection.LeftToRight, face, size, color, scale);
            _ = format.WidthIncludingTrailingWhitespace;
        }
        catch (Exception ex) when (ex is not OutOfMemoryException)
        {
            format = new FormattedText("□", Culture, FlowDirection.LeftToRight,
                new Typeface("Segoe UI"), size, color, scale);
        }
        return formats[key] = format;
    }

    private static string Upright(string glyph) => glyph switch
    {
        "「" => "﹁", "」" => "﹂", "『" => "﹃", "』" => "﹄", "【" => "︻", "】" => "︼",
        "（" or "(" => "︵", "）" or ")" => "︶", "〔" => "︹", "〕" => "︺",
        "〈" => "︿", "〉" => "﹀", "《" => "︽", "》" => "︾", "…" => "︙",
        "—" or "–" or "ー" => "│", "：" => "︓", "；" => "︔", _ => glyph
    };

    private void DrawText(DrawingContext dc, Rect box, string text, double size, Brush brush,
        Face style = Face.Normal, bool upright = false)
    {
        if (string.IsNullOrWhiteSpace(text) || box.Width <= 0 || box.Height <= 0) return;
        var glyph = Format(upright ? Upright(text) : text, size, brush, style);
        double scale = Math.Min(1, Math.Min(box.Width / Math.Max(.1, glyph.Width),
            box.Height * 1.42 / Math.Max(.1, glyph.Height)));
        double x = box.X + (box.Width - glyph.Width * scale) / 2;
        double y = box.Y + (box.Height - glyph.Height * scale) / 2;
        if (upright && text is "。" or "、" or "，" or "．")
        {
            x += size * .52;
            y -= size * .53;
        }
        if (scale < 1) dc.PushTransform(new ScaleTransform(scale, scale, x, y));
        dc.DrawText(glyph, new Point(x, y));
        if (scale < 1) dc.Pop();
    }

    private void Picture(DrawingContext dc, ReaderPicture picture, Rect area, bool inline)
    {
        var image = Decode(picture);
        if (image == null)
        {
            string alt = string.IsNullOrWhiteSpace(picture.Alt) ? "書內插圖" : picture.Alt;
            DrawText(dc, area, inline ? "圖" : $"〔{alt}・無法顯示〕", em * .8, Gold);
            return;
        }
        double scale = Math.Min(area.Width / image.PixelWidth, area.Height / image.PixelHeight);
        double w = image.PixelWidth * scale, h = image.PixelHeight * scale;
        dc.DrawImage(image, new Rect(area.X + (area.Width - w) / 2, area.Y + (area.Height - h) / 2, w, h));
    }

    private void Paint(DrawingContext dc)
    {
        int caretIndex = caret >= 0 && caret == origin && IsKeyboardFocusWithin ? CaretIndex : -1;
        foreach (var line in VisibleBands())
        {
            double size = line.Em;
            if (line.Picture != null)
            {
                Picture(dc, line.Picture, Bounds(0, line.Top, lineLength, line.Depth), false);
                continue;
            }
            if (line.Label != null)
            {
                var color = line.Warning ? Gold : Mint;
                if (vertical)
                {
                    var offsets = StringInfo.ParseCombiningCharacters(line.Label);
                    double advance = Math.Min(size * 1.08, lineLength / offsets.Length);
                    for (int i = 0; i < offsets.Length; i++)
                        DrawText(dc, Bounds(i * advance, line.Top, advance, line.Depth),
                            line.Label[offsets[i]..(i + 1 < offsets.Length ? offsets[i + 1] : line.Label.Length)],
                            size, color, upright: true);
                }
                else DrawText(dc, Bounds(0, line.Top, Math.Min(lineLength, Format(line.Label, size, color).Width),
                    line.Depth), line.Label, size, color);
                continue;
            }
            var cells = line.Cells;
            double top = line.Top + size * .57;
            if (input != null && Low != High)
            {
                // A selected LF/line separator has no glyph, but must remain
                // distinguishable from a zero-width insertion or a soft wrap.
                int at = cells is [.., { Glyph.Break: true } tail] ? tail.Glyph.Start : line.End;
                if (at >= Low && at < High && document[at] is '\n' or '\u2028')
                {
                    double extent = cells.Count == 0 ? 0 : cells[^1].Along + cells[^1].Advance;
                    dc.DrawRectangle(Selected, null, Bounds(extent, top, size * .45, size * 1.1));
                }
            }
            for (int i = 0; i < cells.Count; i++)
            {
                var cell = cells[i];
                var glyph = cell.Glyph;
                var area = Bounds(cell.Along, top, cell.Advance, size * 1.1);
                if (glyph.Image != null)
                {
                    Picture(dc, glyph.Image, area, true);
                    continue;
                }
                if (glyph.Break) continue;
                bool selected = Low < glyph.End && High > glyph.Start && High != Low;
                var mark = glyph.Hit?.Kind ?? Mark.None;
                Brush? background = selected ? Selected : mark switch
                {
                    Mark.Person => Person, Mark.Term => Term, _ => null
                };
                var foreground = selected ? Brushes.White : mark switch
                {
                    Mark.Person => Mint, Mark.Term => Gold, _ => Ink
                };
                if (background != null) dc.DrawRectangle(background, null, area);
                var style = line.Em > em ? glyph.Face | Face.Bold : glyph.Face;
                if (editingDocument && glyph.Text == "\uFFFC") DrawText(dc, area, "◇", size, Gold);
                else DrawText(dc, area, glyph.Text, size, foreground, style, vertical);
                if (composition != null && glyph.End > composition.Start && glyph.Start < compositionEnd)
                    dc.DrawRectangle(Mint, null, Bounds(cell.Along, top + size * 1.08, cell.Advance, 1.5));
                if (style.HasFlag(Face.Underline) || style.HasFlag(Face.Strike))
                    dc.DrawRectangle(foreground, null, Bounds(cell.Along, top + size *
                        (style.HasFlag(Face.Strike) ? .55 : 1.08), cell.Advance, 1));
                if (glyph.Ruby is { } ruby && (i == 0 || !ReferenceEquals(cells[i - 1].Glyph.Ruby, ruby)))
                    DrawRuby(dc, line, i, ruby);
            }

            if (caretIndex < 0 || !ReferenceEquals(line, bands[caretIndex])) continue;
            dc.DrawRectangle(Mint, null, CaretBox(line));
        }
    }

    private void DrawRuby(DrawingContext dc, Band line, int first, Ruby ruby)
    {
        var cells = line.Cells;
        int last = first;
        while (last + 1 < cells.Count && ReferenceEquals(cells[last + 1].Glyph.Ruby, ruby)) last++;
        int ReadingOffset(int at) => (int)((long)(at - ruby.Start) * (ruby.Offsets.Length - 1) / (ruby.End - ruby.Start));
        int basis = cells[first].Glyph.RelativeTo?.Start ?? 0;
        int begin = ReadingOffset(cells[first].Glyph.Start - basis);
        int end = ReadingOffset(Math.Min(ruby.End, cells[last].Glyph.End - basis));
        if (begin >= end) return;
        double width = cells[last].Along + cells[last].Advance - cells[first].Along;
        var advance = Math.Min(width / (end - begin), line.Em * .65);
        double x = cells[first].Along + (width - advance * (end - begin)) / 2;
        for (int i = begin; i < end; i++, x += advance)
            DrawText(dc, Bounds(x, line.Top, advance, line.Em * .5),
                ruby.Reading[ruby.Offsets[i]..ruby.Offsets[i + 1]], line.Em * .48, Dim, upright: vertical);
    }
}
