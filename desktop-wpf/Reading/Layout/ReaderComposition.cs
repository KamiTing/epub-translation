using System;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Threading;

namespace Workshop.Desktop;

internal sealed partial class ReaderSurface
{
    // WPF's TextBox supplies a real TSF text store, including native cancellation
    // and candidate positioning. It lives behind the paper and holds *only* the
    // current input transaction. The paper alone draws and hit-tests all text.
    private TextBox? input;
    private Snapshot? composition;
    private int compositionEnd;
    private bool finishing, queued, clearing;
    internal bool IsComposing => composition != null;
    internal event Action? CompositionEnded;

    private void AttachEditor()
    {
        input = new TextBox
        {
            IsHitTestVisible = false, IsTabStop = false, Opacity = 0, FocusVisualStyle = null,
            CaretBrush = Brushes.Transparent, SelectionBrush = Brushes.Transparent,
            FontFamily = Family, Style = null, BorderThickness = new Thickness(0), Padding = new Thickness(0),
            RenderTransform = new TranslateTransform(), ContextMenu = null
        };
        InputMethod.SetIsInputMethodEnabled(input, true);
        AutomationProperties.SetName(input, "正文輸入");
        var panel = (DockPanel)Content;
        panel.Children.Remove(paper);
        panel.Children.Add(new Grid
        {
            ClipToBounds = true,
            Children = { new Canvas { Children = { input } }, paper }
        });
        TextCompositionManager.AddPreviewTextInputStartHandler(input, PreviewComposition);
        TextCompositionManager.AddPreviewTextInputUpdateHandler(input, PreviewComposition);
        input.PreviewTextInput += FinishComposition;
        input.TextChanged += InputChanged;
        input.SelectionChanged += InputChanged;
        input.LayoutUpdated += InputLayoutUpdated;
    }

    private void DetachEditor()
    {
        var previous = input!;
        input = null;
        previous.LayoutUpdated -= InputLayoutUpdated;
        TextCompositionManager.RemovePreviewTextInputStartHandler(previous, PreviewComposition);
        TextCompositionManager.RemovePreviewTextInputUpdateHandler(previous, PreviewComposition);
        previous.PreviewTextInput -= FinishComposition;
        previous.TextChanged -= InputChanged;
        previous.SelectionChanged -= InputChanged;
        if (previous.IsKeyboardFocused) Focus();
        var panel = (DockPanel)Content;
        var host = (Grid)paper.Parent;
        host.Children.Remove(paper);
        panel.Children.Remove(host);
        panel.Children.Add(paper);
        composition = null;
        editingDocument = false;
        decorations = [];
        vocabulary = null;
        pendingPosition = null;
        protections = [];
        RejectedInput = null;
        wrapEnd = finishing = queued = false;
        undo.Clear();
        redo.Clear();
    }

    protected override void OnGotKeyboardFocus(KeyboardFocusChangedEventArgs e)
    {
        base.OnGotKeyboardFocus(e);
        if (IsKeyboardFocused && input != null) UpdateInputFocus();
    }

    private void UpdateInputFocus()
    {
        PositionInput();
        if (input == null || !IsKeyboardFocusWithin) return;
        if (caret >= 0 && !input.IsKeyboardFocused) input.Focus();
        else if (caret < 0 && input.IsKeyboardFocused) Focus();
    }

    private void InputLayoutUpdated(object? sender, EventArgs e) => PositionInput();

    private void PositionInput()
    {
        if (input == null || CaretIndex < 0) return;
        var target = CaretBox(bands[CaretIndex]);
        // At the top of a vertical column there may be less than one full
        // native line above the anchor. Fit the buffer, never the paper glyphs.
        double nativeEm = Math.Clamp((target.Bottom - 1) / 1.65, 1, em);
        input.FontSize = nativeEm;
        input.Width = nativeEm * 3;
        input.Height = nativeEm * 1.65;
        var local = input.IsArrangeValid ? input.GetRectFromCharacterIndex(input.CaretIndex) : Rect.Empty;
        // Align the actual TSF insertion rectangle, not the start of the native
        // line. This also accounts for its horizontal scroll and font metrics.
        var transform = (TranslateTransform)input.RenderTransform;
        transform.X = target.Left - (local.IsEmpty ? 0 : local.Left);
        transform.Y = target.Bottom - (local.IsEmpty ? nativeEm : local.Bottom);
    }

    protected override void OnPreviewKeyDown(KeyEventArgs e)
    {
        base.OnPreviewKeyDown(e);
        if (input == null || e.Handled || e.Key == Key.ImeProcessed || IsComposing) return;
        e.Handled = EditKey(e.Key, e.KeyboardDevice.Modifiers);
    }

    private void PreviewComposition(object sender, TextCompositionEventArgs e)
    {
        if (caret < 0 || e.TextComposition.AutoComplete == TextCompositionAutoComplete.On) return;
        composition ??= Capture();
        finishing = false;
        QueueInput();
    }

    private void FinishComposition(object sender, TextCompositionEventArgs e)
    {
        if (caret < 0) return;
        if (!IsComposing && e.TextComposition is not FrameworkTextComposition)
        {
            if (e.Text.Length == 0 || char.IsControl(e.Text[0])) return;
            e.Handled = true;
            InsertText(e.Text);
            return;
        }
        // Let WPF finish applying TSF changes. Reading Text in PreviewTextInput
        // alone would lose an already converted prefix when an IME shifts range.
        composition ??= Capture();
        finishing = true;
        QueueInput();
    }

    private void InputChanged(object sender, RoutedEventArgs e) => QueueInput();

    private void QueueInput()
    {
        if (input == null || clearing || queued) return;
        var sender = input;
        queued = true;
        // TextStore can roll back and replay TextChanged within a single lock.
        // Consume only its final state, before processing the next key.
        Dispatcher.InvokeAsync(() =>
        {
            if (input != sender) return;
            queued = false;
            string value = Normalize(sender.Text);
            if (composition != null && !finishing)
            {
                int at = composition.Start + Math.Min(value.Length, sender.CaretIndex);
                compositionEnd = composition.Start + value.Length;
                var preview = string.Concat(composition.Text.AsSpan(0, composition.Start), value,
                    composition.Text.AsSpan(composition.End));
                Display(new(preview, at, at, false, Offset), composition.Start, composition.Text.Length - composition.End,
                    composition);
                return;
            }
            var before = composition;
            composition = null;
            finishing = false;
            clearing = true;
            try { sender.Clear(); }
            finally { clearing = false; }
            if (before == null)
            {
                if (value.Length != 0) InsertText(value);
            }
            else if (value.Length != 0) Replace(before, before.Start, before.End, value);
            else Display(before, before.Start, before.Text.Length - before.End); // IME cancelled.
            if (before != null) CompositionEnded?.Invoke();
        }, DispatcherPriority.DataBind);
    }
}
