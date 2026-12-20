using System;
using System.Linq;
using System.Windows;
using System.Windows.Controls;

namespace Workshop.Desktop;

internal sealed partial class EditorPanel
{
    private sealed record Phrase(int Start, string Before, double Offset);
    private sealed record UndoPoint(string Command, string Paragraph, string Selected, int Version, int DraftVersion);
    private Phrase? phrase;
    private UndoPoint? undoPoint;
    private bool HasMatchingUndo => undoPoint != null && current.Id == undoPoint.Paragraph &&
        unit.Selected == undoPoint.Selected && unit.Version == undoPoint.Version &&
        unit.DraftVersion == undoPoint.DraftVersion;
    private TextBox InputBox => phrase == null ? TargetText : PhraseText;
    internal event Action? RenameRequested;
    internal event Action? RegenerateRequested;

    internal void RememberEdit(string commandId)
    {
        if (Busy || Dirty || stale || unit.Selected == null) return;
        undoPoint = new UndoPoint(commandId, current.Id, unit.Selected, unit.Version, unit.DraftVersion);
        SetWordActions();
    }

    private void SetWordActions()
    {
        var ready = !Busy && phrase == null && !Dirty && !stale;
        var editable = ready && current.Target != null && unit.Actions.Edit.Enabled;
        var selected = editable && !string.IsNullOrWhiteSpace(TargetText.SelectedText) &&
            ValidRange(baseline, TargetText.SelectionStart, TargetText.SelectionLength);
        LookupSource.IsEnabled = !Busy && phrase == null;
        EditPhrase.IsEnabled = selected;
        RenamePhrase.IsEnabled = selected && RenameRequested != null;
        RegeneratePhrase.IsEnabled = selected && RegenerateRequested != null;
        UndoCorrection.IsEnabled = editable && HasMatchingUndo;
    }

    private void ContextOpened(object sender, RoutedEventArgs e)
    {
        foreach (var item in ((ContextMenu)sender).Items.OfType<MenuItem>())
            if (item.Tag is string id && FindName(id) is Button button) item.IsEnabled = button.IsEnabled;
    }

    private void ToggleContext(object sender, RoutedEventArgs e)
    {
        if (!LookupSource.IsEnabled) return;
        if (ContextSource.Visibility == Visibility.Visible)
        {
            HideContext();
            TargetText.Focus();
        }
        else ShowContext();
    }

    private void ShowContext()
    {
        var before = current.Order > 1 ? page.Paragraphs[current.Order - 2].Source : "（本章開頭）";
        var after = current.Order < page.Paragraphs.Length ? page.Paragraphs[current.Order].Source : "（本章結尾）";
        var prefix = $"前段　{before}\r\n\r\n本段　";
        ContextSource.Text = $"{prefix}{current.Source}\r\n\r\n後段　{after}";
        SourceText.Visibility = Visibility.Collapsed;
        ContextSource.Visibility = Visibility.Visible;
        LookupSource.Content = "關閉對照 Esc";
        ContextSource.Focus();
        ContextSource.Select(prefix.Length, current.Source.Length);
        Dispatcher.InvokeAsync(() =>
        {
            if (!ContextSource.IsVisible || ContextSource.SelectionStart != prefix.Length ||
                ContextSource.LineCount <= 0) return;
            ContextSource.ScrollToLine(Math.Max(0, ContextSource.GetLineIndexFromCharacterIndex(prefix.Length) - 1));
        }, System.Windows.Threading.DispatcherPriority.Loaded);
    }

    private void HideContext()
    {
        ContextSource.Visibility = Visibility.Collapsed;
        SourceText.Visibility = Visibility.Visible;
        ContextSource.Clear();
        LookupSource.Content = "查原文 Ctrl+K";
    }

    private void EditSelection(object sender, RoutedEventArgs e)
    {
        if (!EditPhrase.IsEnabled)
        {
            InputBox.Focus();
            if (!Dirty && phrase == null && !TargetText.IsReadOnly)
                Notice.Text = "請先在譯文中框選完整字詞，選取不能切斷組合字。";
            return;
        }
        phrase = new Phrase(TargetText.SelectionStart, TargetText.SelectedText, TargetText.VerticalOffset);
        if (ContextSource.Visibility != Visibility.Visible) ShowContext();
        SetPhraseLayout(true);
        PhraseText.IsUndoEnabled = false;
        PhraseText.Text = phrase.Before;
        PhraseText.IsUndoEnabled = true;
        ShowEditState();
        PhraseText.Focus();
        PhraseText.SelectAll();
    }

    private void SetPhraseLayout(bool open)
    {
        ScopeRow.Visibility = ProgressRow.Visibility = DirectCommands.Visibility = WordActions.Visibility =
            open ? Visibility.Collapsed : Visibility.Visible;
        PhraseCommands.Visibility = PhrasePanel.Visibility = open ? Visibility.Visible : Visibility.Collapsed;
    }

    private void ClosePhrase()
    {
        HideContext();
        if (phrase == null) return;
        var original = phrase;
        phrase = null;
        SetPhraseLayout(false);
        PhraseText.Clear();
        PhraseDiff.Text = "";
        SelectRange(original.Start, original.Before.Length);
        RestoreViewport(original.Offset);
    }

    private void RenameSelection(object sender, RoutedEventArgs e)
    {
        if (RenamePhrase.IsEnabled) RenameRequested?.Invoke();
    }

    private void RegenerateSelection(object sender, RoutedEventArgs e)
    {
        if (RegeneratePhrase.IsEnabled) RegenerateRequested?.Invoke();
    }

    private async void UndoClicked(object sender, RoutedEventArgs e)
    {
        if (UndoCorrection.IsEnabled) await SaveAsync(undo: true);
    }
}
