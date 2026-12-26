using System;
using System.IO;
using System.Linq;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;

namespace Workshop.Desktop;

internal sealed partial class ReaderWindow
{
    private Button ListButton(string caption, string key)
    {
        var button = new Button { Content = new TextBlock { Text = caption, TextWrapping = TextWrapping.Wrap },
            HorizontalContentAlignment = HorizontalAlignment.Left, MaxWidth = 210, Margin = new Thickness(1,3,2,3) };
        AutomationProperties.SetName(button, caption);
        AutomationProperties.SetAutomationId(button, key);
        return button;
    }

    private void BuildTree()
    {
        ReaderTree.Items.Clear();
        chapterButtons.Clear();
        string? group = null;
        TreeViewItem? volume = null;
        foreach (var ch in toc!.Chapters)
        {
            if (volume == null || ch.Volume != group)
            {
                group = ch.Volume;
                volume = new TreeViewItem { Header = string.IsNullOrWhiteSpace(group) ? "本書" : group,
                    Foreground = ColorOf("Ink"), IsExpanded = true };
                ReaderTree.Items.Add(volume);
            }
            var jump = ListButton(labels.Get(ch.Id), "ReaderChapter" + ch.Id);
            jump.Click += async (_,_) => { Notice(""); await LoadPage(ch.Id); };
            chapterButtons.Add(ch.Id,(volume,jump));
            volume.Items.Add(jump);
        }
        FillMarks();
    }

    private void ShowContents(object sender, RoutedEventArgs e)
    {
        Contents.Visibility = Visible(!Contents.IsVisible);
        OptionsCard.Visibility = Visibility.Collapsed;
        if (!Contents.IsVisible) FocusPage();
        else SwitchList(MarksPanel.IsVisible ? BookmarkTab : ChapterTab, e);
    }

    private void SwitchList(object sender, RoutedEventArgs e)
    {
        bool list = sender == BookmarkTab;
        ChapterTab.Tag = !list;
        BookmarkTab.Tag = list;
        ReaderTree.Visibility = Visible(!list);
        MarksPanel.Visibility = Visible(list);
        if (!list && page != null) chapterButtons[page.Chapter].Row.BringIntoView();
    }

    private ReadingMark? CurrentMark()
    {
        if (!initialized || page == null || Unsaved || stalled != null || Surface.IsComposing) return null;
        var a = Here;
        if (page.Items.Length == 0)
            return new(Chapter.Id,Chapter.ChapterId,"image-only",0,false,0,0,null,0,0);
        var row = LineAt(a);
        if (a == null || row == null) return null;
        return new(row.Chapter,Chapter.ChapterId,row.Id,row.Order,a.IsSource,a.Start,a.Length,
            row.Selected,row.Version,row.DraftVersion,Inline ? document!.Version : null,
            Inline ? Surface.DocumentPosition : null);
    }
    private void ScheduleSave()
    {
        if (!initialized || loading || redrawing || shut || stateBlocked) return;
        idle.Stop();
        idle.Start();
    }
    private bool SavePosition()
    {
        if (!initialized || stateBlocked) return false;
        state.Position = CurrentMark() ?? state.Position;
        try { state.Save(statePath); return true; }
        catch (Exception ex) when (ex is UnauthorizedAccessException or IOException)
        {
            Notice("無法保存閱讀紀錄，請檢查書庫的寫入權限及空間。");
            return false;
        }
    }

    private async void Bookmark(object sender, RoutedEventArgs e)
    {
        if (!await FlushDocument()) return;
        if (stateBlocked) { Notice("舊紀錄無法開啟，這次不變更書籤。"); return; }
        if (CurrentMark() is not {} mark || loading) return;
        state.Marks.RemoveAll(m => m.ChapterId == mark.ChapterId && m.Id == mark.Id &&
            m.Source == mark.Source && m.Start == mark.Start);
        state.Marks.Insert(0,mark);
        FillMarks();
        if (SavePosition()) Notice("已加入書籤。可在「目錄」的「書籤」分頁開啟。");
    }
    private void FillMarks()
    {
        Marks.Children.Clear();
        if (state.Marks.Count == 0)
            Marks.Children.Add(new TextBlock { Text = "閱讀時按 Ctrl＋D 加入書籤。", Margin = new Thickness(6,15,0,0) });
        foreach (var m in state.Marks)
        {
            var ch = toc!.Chapters.FirstOrDefault(c => c.Id == m.Chapter && c.ChapterId == m.ChapterId);
            string text = ch == null ? "原章已變更" : labels.Get(ch.Id);
            if (m.Id != "image-only") text += $"\n第 {m.Order} 段" + (m.Start > 0 ? $" · 位置 {m.Start+1}" : "");
            var pair = new DockPanel();
            var jump = ListButton(text,"ReaderMark" + Marks.Children.Count);
            var remove = ListButton("×","RemoveMark" + Marks.Children.Count);
            remove.ToolTip = "移除此書籤";
            AutomationProperties.SetName(remove, "移除書籤 " + text);
            remove.Click += (_,_) => { state.Marks.Remove(m); FillMarks(); SavePosition(); };
            jump.Click += async (_,_) => { Notice(""); await LoadPage(m.Chapter, 0, m.Anchor, m); };
            jump.IsEnabled = ch != null;
            DockPanel.SetDock(remove,Dock.Right);
            pair.Children.Add(remove);
            pair.Children.Add(jump);
            Marks.Children.Add(pair);
        }
    }

    private async void Missing(object sender, RoutedEventArgs e)
    {
        if (edition || loading || writing || page == null || !await FlushDocument()) return;
        var here = LineAt(Here);
        try
        {
            var view = page;
            var result = await data.Get<MissingLine>(new { action="missing", chapter=view.Chapter, anchor=here?.Id });
            if (shut || page != view || Shade.IsVisible) return;
            if (result.Id == null) { Notice("本章各段都有合成選稿，仍須通過匯出檢查。"); return; }
            if (await LoadPage(result.Chapter,0,new ReaderAnchor(result.Id,false,0)))
            {
                var row = page!.Items.First(i => i.Id == result.Id);
                Notice($"第 {row.Order} 段　{row.Label}。按「到工作區這一段」處理。");
            }
        }
        catch (Exception ex) { Failure(ex); }
    }

    private async void Keys(object sender, KeyEventArgs e)
    {
        if (e.Handled || e.Key == Key.ImeProcessed || Surface.IsComposing || composing || writing || Paused) return;
        var mod = Keyboard.Modifiers;
        bool ctrl = mod == ModifierKeys.Control;
        var k = e.Key;
        if (Shade.IsVisible)
        {
            if (k == Key.Escape)
            {
                e.Handled = true;
                if (DiscardChoice.IsVisible) Stay(this,e);
                else CloseSide(this,e);
            }
            else if (ctrl && k == Key.Enter && ReaderSave.IsVisible && ReaderSave.IsEnabled && !DiscardChoice.IsVisible)
            { e.Handled = true; Save(this,e); }
            return;
        }
        if (k == Key.Escape)
        {
            e.Handled = true;
            if (OptionsCard.IsVisible) Options(this,e);
            else if (Contents.IsVisible) ShowContents(this,e);
            else if (immersive) ToggleImmersion(this,e);
            else if (Inline && Surface.EditCaret >= 0) Surface.EditKey(Key.Escape, ModifierKeys.None);
            else if (Surface.SelectedText.Length > 0) Surface.ClearSelection();
            else Close();
            return;
        }
        if (!initialized || loading) return;
        if (ctrl && k == Key.D) Bookmark(this,e);
        else if (ctrl && k == Key.K) Inspect(this,e);
        else if (Inline && ctrl && k == Key.S)
        {
            e.Handled = true;
            await FlushDocument();
            return;
        }
        else if (Inline && (ctrl && k is Key.Z or Key.Y || mod == (ModifierKeys.Control | ModifierKeys.Shift) && k == Key.Z))
        {
            e.Handled = true;
            if (ctrl && k == Key.Z && batches.Count == 0 && !document!.CanUndo && undo != null) Undo(this,e);
            else await Travel(ctrl && k == Key.Z);
            return;
        }
        else if (!edition && ctrl && k == Key.Z && joinUndo != null && state.View == ReaderView.Translation) UndoJoin(this,e);
        else if (!edition && ctrl && k == Key.Z && undo != null) Undo(this,e);
        else if (mod != ModifierKeys.None) return;
        else if (k == Key.F11) ToggleImmersion(this,e);
        else if (!edition && !Inline && k == Key.F2) Correct(this,e);
        else if (!edition && k == Key.F8) Missing(this,e);
        else if (Surface.IsKeyboardFocusWithin && (k is Key.PageDown or Key.PageUp ||
            k == Key.Space && (!Inline || Surface.EditCaret < 0)))
        {
            e.Handled = true;
            bool forward = k != Key.PageUp;
            if (forward ? Surface.AtEnd : Surface.AtStart) await Step(forward);
            else Surface.ScrollPage(forward);
            return;
        }
        else return;
        e.Handled = true;
    }
}
