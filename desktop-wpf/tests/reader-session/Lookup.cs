using System;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Threading;

namespace Workshop.Desktop;

// Use the same visible cells and separator marks as ReaderPaint. Neither end
// of a selection alone describes the area to avoid after wrapping or turning.
internal sealed partial class ReaderSurface
{
    internal Rect SelectionBounds(Visual target)
    {
        Rect area = Rect.Empty;
        if (Low < 0 || High == Low || IsComposing) return area;
        foreach (var line in VisibleBands())
        {
            double top = line.Top + line.Em * .57;
            foreach (var cell in line.Cells)
                if (cell.Glyph.Start < High && cell.Glyph.End > Low)
                    area.Union(Bounds(cell.Along, top, cell.Advance, line.Em * 1.1));
            int at = line.Cells is [.., { Glyph.Break: true } tail] ? tail.Glyph.Start : line.End;
            if (at >= Low && at < High && document[at] is '\n' or '\u2028')
            {
                double extent = line.Cells.Count == 0 ? 0 : line.Cells[^1].Along + line.Cells[^1].Advance;
                area.Union(Bounds(extent, top, line.Em * .45, line.Em * 1.1));
            }
        }
        area.Intersect(new Rect(paper.RenderSize));
        return area.IsEmpty ? area : paper.TransformToVisual(target).TransformBounds(area);
    }
}

internal partial class SessionWindow
{
    private sealed record Excerpt(int Chapter, int Version, int Start, int End,
        string Before, string Text, string After, bool More, bool Grouped, bool Missing);
    private readonly Canvas lookupLayer = new() { ClipToBounds = true };
    private readonly Border lookupCard = new() { Visibility = Visibility.Collapsed,
        CornerRadius = new(10), BorderThickness = new(1), Padding = new(5) };
    private readonly DispatcherTimer lookupDelay = new() { Interval = TimeSpan.FromMilliseconds(360) };
    private long lookupRequest;
    private Excerpt? excerpt;
    private bool expanded, readingSource;

    private bool HasSelection => !busy && !closing && tool == null && Paper.IsEnabled &&
        !Paper.IsComposing && !Paper.IsMouseCaptureWithin && Paper.EditStart >= 0 &&
        Paper.EditEnd > Paper.EditStart;

    private void InitLookup()
    {
        // Canvas never contributes the card's desired size to the text viewport.
        Grid.SetRowSpan(lookupLayer, 2);
        Page.Children.Add(lookupLayer);
        lookupLayer.Children.Add(lookupCard);
        lookupCard.Background = (Brush)FindResource("Panel");
        lookupCard.BorderBrush = (Brush)FindResource("Line");
        lookupDelay.Tick += (_, _) => ShowSelectionTools();
        Paper.SelectionChanged += (_, _) => DelayLookup();
        Paper.AddHandler(Mouse.MouseUpEvent, new MouseButtonEventHandler((_, e) =>
        {
            if (e.ChangedButton == MouseButton.Left) DelayLookup();
        }), true);
        Paper.PreviewMouseRightButtonDown += (_, e) =>
        {
            if (!HasSelection) return;
            ShowSelectionTools();
            e.Handled = true;
        };
        Paper.PreviewMouseLeftButtonDown += (_, _) => HideLookup();
        Paper.PositionChanged += (_, _) => HideLookup();
        Paper.PreviewMouseWheel += (_, _) => HideLookup();
        Paper.PreviewTextInput += (_, _) => HideLookup();
        TextCompositionManager.AddPreviewTextInputStartHandler(Paper, (_, _) => HideLookup());
        Paper.IsKeyboardFocusWithinChanged += (_, _) =>
        {
            if (!Paper.IsKeyboardFocusWithin) HideLookup();
        };
        Paper.IsEnabledChanged += (_, _) => HideLookup();
        Deactivated += (_, _) => HideLookup();
        Closed += (_, _) => HideLookup();
        PreviewKeyDown += (_, e) =>
        {
            if (Paper.IsKeyboardFocusWithin && !e.Handled)
                e.Handled = LookupKey(e.Key == Key.System ? e.SystemKey : e.Key, e.KeyboardDevice.Modifiers);
        };
    }

    private void HideLookup()
    {
        lookupRequest++;
        lookupDelay.Stop();
        lookupCard.Visibility = Visibility.Collapsed;
        lookupCard.Child = null;
        requestPreviewedSuggestion = null;
        excerpt = null;
        expanded = readingSource = false;
    }

    private void DelayLookup()
    {
        HideLookup();
        if (HasSelection) lookupDelay.Start();
    }

    private bool LookupKey(Key key, ModifierKeys modifiers)
    {
        if (Paper.IsComposing || key == Key.ImeProcessed)
        {
            HideLookup();
            return false;
        }
        if (key == Key.Escape && (lookupCard.IsVisible || readingSource))
        {
            HideLookup();
            return true;
        }
        if (HasSelection && (key == Key.Apps || key == Key.F10 && modifiers == ModifierKeys.Shift))
        {
            ShowSelectionTools();
            return true;
        }
        if (HasSelection && key == Key.F8 && modifiers == ModifierKeys.None)
        {
            if (!readingSource) _ = ReadSource(excerpt is { More: true } && !expanded);
            return true;
        }
        if (HasSelection && modifiers == ModifierKeys.Alt)
        {
            if (key == Key.R) { _ = PreviewSuggestion(); return true; }
            if (key == Key.T) { _ = Saved(Terms); return true; }
            if (key == Key.Enter && lookupCard.IsVisible && requestPreviewedSuggestion is { } request)
            {
                request();
                return true;
            }
        }
        if (key is not (Key.LeftCtrl or Key.RightCtrl or Key.LeftShift or Key.RightShift or Key.LeftAlt or Key.RightAlt))
            HideLookup();
        return false; // Normal typing, Esc on the selection, and Ctrl+C go to ReaderSurface.
    }

    private Button LookupButton(string title, string tip, Action action, bool primary = false)
    {
        var button = new Button { Content = title, ToolTip = tip, Focusable = false, IsTabStop = false,
            Foreground = (Brush)FindResource(primary ? "Mint" : "Muted") };
        AutomationProperties.SetName(button, title == "✕" ? "關閉選取工具" : title);
        button.Click += (_, _) => action();
        return button;
    }

    private void CopySelection(Action<string>? copy = null)
    {
        HideLookup();
        if (HasSelection) Paper.EditKey(Key.C, ModifierKeys.Control, copy);
    }

    private void ShowSelectionTools()
    {
        HideLookup();
        if (!HasSelection) return;
        var buttons = new StackPanel { Orientation = Orientation.Horizontal };
        buttons.Children.Add(LookupButton("查原文", "查本機原文（F8）", () => _ = ReadSource(false), true));
        buttons.Children.Add(LookupButton("重譯", "先確認選文與使用範圍（Alt＋R）", () => _ = PreviewSuggestion()));
        buttons.Children.Add(LookupButton("稱呼與術語", "修改這一處或檢查其他用法（Alt＋T）", () => _ = Saved(Terms)));
        buttons.Children.Add(LookupButton("複製", "複製選文（Ctrl＋C）", () => CopySelection()));
        buttons.Children.Add(LookupButton("✕", "關閉（Esc）", HideLookup));
        PlaceLookup(buttons, false);
    }

    private async Task ReadSource(bool context)
    {
        if (!HasSelection) return;
        if (queue.Dirty)
        {
            Say("正在儲存，完成後可按 F8 查原文。");
            return;
        }
        HideLookup();
        long ticket = lookupRequest;
        readingSource = true;
        int chapter = ChapterIndex, expected = Version, start = Paper.EditStart, end = Paper.EditEnd;
        bool Current() => ticket == lookupRequest && HasSelection && !queue.Dirty &&
            ChapterIndex == chapter && Version == expected && Paper.EditStart == start && Paper.EditEnd == end;
        try
        {
            var result = await host.Call<Excerpt>(new { op = "lookup", chapter, expected, start, end,
                context = context ? 1 : 0 });
            if (!Current()) return;
            if (result.Chapter != chapter || result.Version != expected || result.Start != start || result.End != end)
            {
                Say("選文與現稿不符，請重新選取。");
                return;
            }
            excerpt = result;
            expanded = context;
            ShowExcerpt(result);
        }
        catch (Exception ex)
        {
            if (Current()) Say("無法查閱原文。" + ex.Message);
        }
        finally
        {
            if (ticket == lookupRequest) readingSource = false;
        }
    }

    private void ShowExcerpt(Excerpt result)
    {
        TextBlock Line(string text, string color, double font) => new() { Text = text,
            TextWrapping = TextWrapping.Wrap, FontSize = font, LineHeight = font * 1.55,
            Foreground = (Brush)FindResource(color), Margin = new(9, 5, 9, 5) };
        var box = new DockPanel();
        var row = new DockPanel();
        DockPanel.SetDock(row, Dock.Top);
        box.Children.Add(row);
        var close = LookupButton("✕", "關閉（Esc）", HideLookup);
        DockPanel.SetDock(close, Dock.Right);
        row.Children.Add(close);
        if (result.More)
        {
            var toggle = LookupButton(expanded ? "收起前後文" : "展開前後文",
                "切換前後文（F8）", () => _ = ReadSource(!expanded), true);
            DockPanel.SetDock(toggle, Dock.Right);
            row.Children.Add(toggle);
        }
        row.Children.Add(Line(result.Missing ? "原文・含缺稿" : result.Grouped ? "原文・整組" : "原文", "Mint", 14));
        var body = new StackPanel();
        if (result.Before.Length != 0) body.Children.Add(Line(result.Before, "Muted", 15));
        var current = Line(result.Text.Length == 0 ? "這段選文沒有可核對的原文。" : result.Text, "Ink", 17);
        body.Children.Add(current);
        if (result.After.Length != 0) body.Children.Add(Line(result.After, "Muted", 15));
        var scroll = new ScrollViewer { Content = body, VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled, Focusable = false, IsTabStop = false };
        if (result.Before.Length != 0)
            scroll.Loaded += (_, _) => scroll.ScrollToVerticalOffset(Math.Max(0,
                current.TranslatePoint(new Point(), body).Y - scroll.ViewportHeight / 3));
        box.Children.Add(scroll);
        PlaceLookup(box, true);
    }

    private void PlaceLookup(UIElement content, bool source)
    {
        var area = Paper.SelectionBounds(lookupLayer);
        if (area.IsEmpty) { HideLookup(); return; }
        area.Inflate(10, 10);
        double width = lookupLayer.ActualWidth - 24, height = lookupLayer.ActualHeight - 8;
        double left = area.Left - 8, right = width - area.Right;
        double above = area.Top - Bar.ActualHeight, below = height - area.Bottom;
        double side = Math.Max(left, right), room = Math.Max(above, below);
        lookupCard.Child = content;
        content.Measure(new Size(width, height));
        bool beside = side >= (source ? 290 : content.DesiredSize.Width + 12)
            && (vertical || room < (source ? 150 : 55));
        lookupCard.Width = source ? Math.Min(455, beside ? side : width - 8) : double.NaN;
        lookupCard.MaxHeight = source ? Math.Clamp(beside ? height - Bar.ActualHeight : room, 125, 310) : 55;
        lookupCard.Visibility = Visibility.Visible;
        lookupCard.Measure(new Size(width, height));
        var size = lookupCard.DesiredSize;
        bool overBar = !beside && room < size.Height && !source;
        double x = area.Left + (area.Width - size.Width) / 2;
        double y = area.Top + (area.Height - size.Height) / 2;
        if (beside) x = right >= left ? area.Right : area.Left - size.Width;
        else if (room >= size.Height) y = below >= above ? area.Bottom : area.Top - size.Height;
        else if (overBar) y = 4; // A full-viewport selection leaves only the toolbar free.
        else
        {
            // Explicit lookup of a page-sized selection: keep the active end clear.
            var caret = Paper.TranslatePoint(Paper.CaretBounds.TopLeft, lookupLayer);
            y = caret.Y > height / 2 ? Bar.ActualHeight : height - size.Height;
            x = caret.X > width / 2 ? 8 : width - size.Width;
        }
        Canvas.SetLeft(lookupCard, Math.Clamp(x, 8, width - size.Width));
        Canvas.SetTop(lookupCard, Math.Clamp(y, overBar ? 4 : Bar.ActualHeight, height - size.Height));
    }
}
