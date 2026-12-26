using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;

namespace Workshop.Desktop;

// Keep the position visible when the book supplies a very long title.
internal static class ChapterHeading
{
    internal static TextBlock Tip(string text) =>
        new() { Text = text, TextWrapping = TextWrapping.Wrap, MaxWidth = 440 };

    internal static void Set(TextBlock title, TextBlock detail, ChapterLabels labels, int index, string position)
    {
        title.Text = labels.Title(index);
        var hint = labels.PositionHint(index);
        detail.Text = hint.Length == 0 ? position : $"{hint} · {position}";
        var full = $"{labels.Get(index)} · {position}";
        AutomationProperties.SetName(title, full);
        title.ToolTip = Tip(full);
    }
}
