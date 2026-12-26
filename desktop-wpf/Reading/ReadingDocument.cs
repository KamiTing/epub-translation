using System;
using System.Linq;
using System.Text.Json;
using System.Windows;
using System.Windows.Automation;

namespace Workshop.Desktop;

internal sealed partial class ReaderWindow
{
    private ReaderDocument? document;
    private bool Inline => document != null && state.View == ReaderView.Translation;
    private ReaderAnchor? Here => Surface.SelectionVisible ? RangeStart :
        Inline ? LocalAnchor(Surface.ReadingOffset, Surface.ReadingOffset, false) : Surface.Position;
    private ReaderAnchor? RangeStart => Inline
        ? LocalAnchor(Surface.EditStart, Surface.EditEnd, false) : Surface.SelectionStart;
    private ReaderAnchor? RangeEnd => Inline
        ? LocalAnchor(Surface.EditStart, Surface.EditEnd, true) : Surface.SelectionEnd;
    private bool Multiple => Inline ? RangeStart?.Id != RangeEnd?.Id : Surface.CrossParagraph;

    // An LF between source spans belongs to neither selected translation.
    // Never turn a selection across this boundary into a single-span request.
    private ReaderAnchor? SelectedRange
    {
        get
        {
            if (!Inline) return Surface.Selection;
            if (Multiple || RangeStart is not { } a || LineAt(a) is not { } line) return null;
            if (Surface.EditStart < line.Start || Surface.EditEnd > line.End) return null;
            var raw = line.Text(a.IsSource);
            return (a.Length == 0 || Valid(raw, a)) && NormalizeLine(raw.Substring(a.Start, a.Length)) == Surface.SelectedText
                ? a : null;
        }
    }

    private static string NormalizeLine(string value) => value.Replace("\r\n","\n").Replace('\r','\n');

    private ReaderAnchor? LocalAnchor(int first, int last, bool tail)
    {
        if (first < 0 || document?.Spans is not { Length: > 0 } rows) return null;
        int index = 0, limit = rows.Length;
        int offset = tail && last > first ? last - 1 : first;
        while (limit - index > 1)
        {
            int mid = (index + limit) / 2;
            if (rows[mid].Start <= offset) index = mid;
            else limit = mid;
        }
        var row = rows[index];
        string text = row.Target ?? row.Source;
        int Raw(int point)
        {
            int length = Math.Clamp(point - row.Start, 0, row.End - row.Start);
            if (!text.Contains('\r')) return Math.Min(text.Length, length);
            int i = 0;
            for (; i < text.Length && length > 0; i++, length--)
                if (text[i] == '\r' && i + 1 < text.Length && text[i + 1] == '\n') i++;
            return i;
        }
        int start = Raw(first);
        return new(row.Id, row.Target == null, start, Raw(last) - start);
    }

    private ReaderPosition? DocumentLocation(ReaderAnchor? anchor)
    {
        if (anchor == null || LineAt(anchor) is not { } row) return null;
        var raw = row.Text(anchor.IsSource);
        int Global(int i) => Math.Min(row.End, row.Start + NormalizeLine(raw[..i]).Length);
        int start = Global(anchor.Start);
        return new(start, Global(anchor.Start + anchor.Length), start, .2);
    }

    private ReaderAppearance Appearance()
    {
        // Ordinary prose needs no additional record in the local layout.
        // Images and protected markup keep their original inert node trees.
        static bool Decorated(ReaderParagraph p)
        {
            if (p.Before is { Count: > 0 } || p.After is { Count: > 0 } || p.Status.Length != 0 || p.Tag != "p")
                return true;
            var nodes = p.Translation == null ? p.SourceNodes : p.TranslationNodes;
            return nodes.ValueKind == JsonValueKind.Array && nodes.EnumerateArray().Any(n => n.ValueKind == JsonValueKind.Object);
        }
        var marks = document!.Spans.Select((r, i) => new ReaderDecoration(r.Start, r.End, paragraphs[i]))
            .Where(d => Decorated(d.Paragraph)).ToArray();
        return new(marks, pictures, state.People ? Words("人物") : [], state.Terms ? Words("術語") : []);
    }

    private void FocusPage()
    {
        if (Inline) Surface.FocusEditor();
        else Surface.Focus();
    }

    private void SectionEnd()
    {
        bool end = page != null && toc != null && page.Offset + page.Items.Length == page.Total && Surface.AtEnd;
        var next = end && chapterIndex + 1 < toc!.Chapters.Length ? toc.Chapters[chapterIndex + 1] : null;
        ReaderNextSection.Visibility = Visible(next != null);
        ReaderEndLabel.Visibility = Visible(end && next == null);
        if (next == null) return;
        var title = labels.Get(next.Id);
        ReaderNextTitle.Text = $"下一章　{title}　→";
        ReaderNextSection.ToolTip = title;
        AutomationProperties.SetName(ReaderNextSection, ReaderNextTitle.Text);
    }
}
