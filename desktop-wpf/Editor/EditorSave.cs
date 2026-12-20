using System;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;

namespace Workshop.Desktop;

internal sealed partial class EditorPanel
{
    private Task<bool>? activeSave;
    private bool composing;

    private void WatchComposition()
    {
        TargetText.AddHandler(TextCompositionManager.PreviewTextInputStartEvent,
            new TextCompositionEventHandler((_, _) => Composing(true)), true);
        TargetText.AddHandler(TextCompositionManager.PreviewTextInputUpdateEvent,
            new TextCompositionEventHandler((_, _) => Composing(true)), true);
        TargetText.AddHandler(TextCompositionManager.PreviewTextInputEvent,
            new TextCompositionEventHandler((_, _) => Composing(false)), true);
        TargetText.LostKeyboardFocus += (_, _) => Composing(false);
    }

    private void Composing(bool value)
    {
        if (composing == value) return;
        composing = value;
        if (page != null && !rendering) ShowEditState();
    }

    private void Edited(object sender, TextChangedEventArgs e)
    {
        if (!rendering && page != null) ShowEditState();
    }

    private void SetButtons()
    {
        ChapterTree.IsEnabled = !saving;
        TargetText.IsReadOnly = unit == null || !unit.Actions.Edit.Enabled || current.Target == null ||
            saving || pendingCommand != null || stale;
        SaveEdit.Content = pendingCommand != null && !saving ? "查詢結果" : "儲存修改";
        SaveEdit.IsEnabled = !saving && !composing && (pendingCommand != null ||
            (Dirty && !TargetText.IsReadOnly && !string.IsNullOrWhiteSpace(TargetText.Text)));
        CancelEdit.IsEnabled = !saving && !composing && Dirty;
        SaveEdit.Opacity = SaveEdit.IsEnabled ? 1 : .44;
        CancelEdit.Opacity = CancelEdit.IsEnabled ? 1 : .48;
        NextMissing.Opacity = NextMissing.IsEnabled ? 1 : .48;
        Placeholder.Visibility = TargetText.Text.Length == 0 && !Dirty ? Visibility.Visible : Visibility.Collapsed;
    }

    private void ShowEditState()
    {
        SetButtons();
        CheckStatus.Text = Dirty ? "修改後尚未檢查" : CheckLabel();
        EditState.Text = composing ? "組字中" : saving ? "儲存中…" : pendingCommand != null ? "結果待查" :
            Dirty ? "未儲存" : TargetText.IsReadOnly ? "唯讀" : "可編輯";
        Notice.Foreground = (Brush)FindResource(stale || Dirty ? "Gold" : "Muted");
        Notice.Text = pendingCommand != null ? "尚未收到儲存回執。請先查詢結果，系統不會自動重送。" :
            stale ? "選稿或保護狀態已改變。請先複製未存文字，再取消修改並核對現稿。" :
            Dirty ? "只改這一段。儲存會新增人工版並鎖定整個區塊，仍需另行定案。" :
            unit.Actions.Edit.Reason switch
            {
                "pipeline_active" => "工作進行中，請等工作暫停或結束後再編輯。",
                "finalized" => "此區塊已人工定案，受保護。",
                "stale_finalization" => "原定案依據已變更，請先核對。",
                "working_copy" => "此區塊已有暫存草稿，請先核對草稿。",
                "locked_nonhuman" => "此區塊已鎖定，無法手改。",
                "unresolved_request" => "尚有請求結果未明，請先查回原工作。",
                "no_selection" when current.Alignment == "candidate" => "候選稿已保存，確認選稿後才能手改。",
                "no_selection" => "此區塊尚無完整選稿。補齊缺段並選稿後即可手改。",
                null when unit.Actions.Edit.Enabled => "直接編輯譯文，按 Ctrl + S 儲存。按 Esc 取消修改。",
                _ => "目前無法編輯，請先核對選稿與保護狀態。"
            };
    }

    private void Report(Exception ex)
    {
        Notice.Foreground = (Brush)FindResource("Gold");
        Notice.Text = ex is JsonException or System.Collections.Generic.KeyNotFoundException
            ? "章段資料不一致，請重新整理後再試。" : ex.Message;
    }

    private Task<bool> SaveAsync() => activeSave is { IsCompleted: false } ? activeSave : activeSave = CommitAsync();

    private async Task<bool> CommitAsync()
    {
        if (!SaveEdit.IsEnabled) return false;
        saving = true;
        ++generation;
        ShowEditState();
        try
        {
            JsonElement receipt;
            if (pendingCommand != null)
                receipt = await DesktopAsync("receipt", new { api_version = 1, command_id = pendingCommand });
            else
            {
                var spec = Correction();
                var preview = await DesktopAsync("correction", new { api_version = 1, spec });
                var stamp = preview.GetProperty("preview_revision").GetString();
                pendingCommand = Guid.NewGuid().ToString("N");
                try
                {
                    receipt = await DesktopAsync("confirm", new
                    {
                        api_version = 1, command_id = pendingCommand, action = "edit", spec, preview_revision = stamp
                    });
                }
                catch (Exception) when (!lifetime.IsCancellationRequested)
                {
                    // The write may have committed before the connection failed.
                    receipt = await DesktopAsync("receipt", new { api_version = 1, command_id = pendingCommand });
                }
            }
            if (receipt.GetProperty("state").GetString() != "saved" ||
                receipt.GetProperty("command_id").GetString() != pendingCommand ||
                receipt.GetProperty("paragraph_id").GetString() != current.Id)
                throw new InvalidOperationException("尚無儲存回執。請查詢結果或複製輸入，再重新整理核對。");
            pendingCommand = null;
            baseline = TargetText.Text;
            stale = true;
            await LoadAsync(null);
            if (!stale) Notice.Text = "已儲存人工版並鎖定此區塊，尚未定案。";
            Saved?.Invoke();
            return true;
        }
        catch (Exception ex)
        {
            Report(ex);
            if (pendingCommand != null) Notice.Text += " 請查詢結果，系統不會自動重送。";
            TargetText.Focus();
            return false;
        }
        finally
        {
            saving = false;
            SetButtons();
            EditState.Text = pendingCommand != null ? "結果待查" : Dirty ? "未儲存" :
                stale ? "請重新整理" : "已儲存";
        }
    }

    internal async Task<bool> PrepareCloseAsync()
    {
        if (prompting) return false;
        if (composing)
        {
            Notice.Text = "請先完成輸入法選字，再儲存或離開。";
            return false;
        }
        if (activeSave is { IsCompleted: false }) return await activeSave;
        if (!Dirty) return true;
        prompting = true;
        try
        {
            var choice = AskToSave();
            if (choice == true) return await SaveAsync();
            if (choice == false)
            {
                pendingCommand = null;
                rendering = true;
                try { ShowParagraph(current, scope); }
                finally { rendering = false; }
                return true;
            }
            TargetText.Focus();
            return false;
        }
        finally { prompting = false; }
    }

    private bool? AskToSave()
    {
        var box = new Window
        {
            Owner = Window.GetWindow(this), Title = "未儲存的譯文", Width = 436,
            ResizeMode = ResizeMode.NoResize, SizeToContent = SizeToContent.Height,
            ShowInTaskbar = false, WindowStartupLocation = WindowStartupLocation.CenterOwner,
            Background = (Brush)FindResource("Panel"), Foreground = Foreground, FontFamily = FontFamily, FontSize = 15
        };
        var content = new StackPanel { Margin = new Thickness(20) };
        box.Content = content;
        content.Children.Add(new TextBlock
        {
            Text = pendingCommand == null
                ? $"第 {current.Order} 段有未儲存的修改。要儲存嗎？"
                : "尚未查到儲存回執。放棄輸入無法撤回已完成的儲存。",
            TextWrapping = TextWrapping.Wrap
        });
        var buttons = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right,
            Margin = new Thickness(0, 20, 0, 0) };
        content.Children.Add(buttons);
        bool? choice = null;
        Button Add(string id, string name, bool? action)
        {
            var button = new Button { Content = name, Margin = new Thickness(4, 0, 0, 0) };
            AutomationProperties.SetAutomationId(button, id);
            button.Click += (_, _) => { choice = action; box.Close(); };
            buttons.Children.Add(button);
            return button;
        }
        Add("DiscardEdit", "放棄修改", false);
        var keep = Add("KeepEditing", "繼續編輯", null);
        keep.IsCancel = true;
        box.Loaded += (_, _) => keep.Focus();
        if (SaveEdit.IsEnabled)
            Add("ConfirmSave", pendingCommand == null ? "儲存" : "查詢結果", true).Style = (Style)FindResource("Primary");
        box.ShowDialog();
        return choice;
    }

    private async void SaveClicked(object sender, RoutedEventArgs e) => await SaveAsync();

    private async void CancelClicked(object sender, RoutedEventArgs e)
    {
        await PrepareCloseAsync();
        TargetText.Focus();
    }

    private async void EditorKeys(object sender, KeyEventArgs e)
    {
        if (page == null || composing || e.Handled || e.Key is Key.ImeProcessed or Key.DeadCharProcessed) return;
        if (Keyboard.Modifiers == ModifierKeys.Control && e.Key is Key.S or Key.Enter)
        {
            e.Handled = true;
            if (SaveEdit.IsEnabled) await SaveAsync();
        }
        else if (Keyboard.Modifiers == ModifierKeys.None)
        {
            switch (e.Key)
            {
                case Key.Escape when Dirty:
                    e.Handled = true;
                    CancelClicked(sender, e);
                    break;
                case Key.F2:
                    e.Handled = true;
                    TargetText.Focus();
                    break;
                case Key.Enter or Key.Space when ChapterTree.SelectedItem is TreeViewItem { HasItems: false }
                                                && ChapterTree.IsKeyboardFocusWithin:
                    e.Handled = true;
                    ScopeParagraph.IsChecked = true;
                    break;
                case Key.F8:
                    e.Handled = true;
                    JumpToMissing(sender, e);
                    break;
            }
        }
    }
}
