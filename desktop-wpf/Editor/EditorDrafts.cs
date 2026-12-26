using System;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;

namespace Workshop.Desktop;

internal sealed partial class EditorPanel
{
    private sealed record DraftItem(string Id, int Version, double Updated)
    {
        internal bool Active => Id == "active";
        internal string Label => Active ? "暫存草稿" : $"晚到副本 {Id[..Math.Min(6, Id.Length)]}";
        public override string ToString() =>
            $"{Label}　·　第 {Version} 版　·　{DateTimeOffset.FromUnixTimeSeconds((long)Updated).LocalDateTime:yyyy/MM/dd HH:mm}";
    }

    private sealed record DraftPreview(string UnitId, string ItemId, int ItemVersion, int BaseVersion,
        string? Current, string Text, string? AdoptBlocked, string? DiscardBlocked, string PreviewRevision);

    private bool comparing, draftWaiting;
    private DraftPreview? draftPreview;
    private string? draftAction, draftCommand;
    private DraftItem ChosenDraft => (DraftItem)DraftItems.SelectedItem;
    private object DraftSpec => new
    {
        chapter = page.Chapter, unit_id = unit.Id, unit.Selected, unit.Version, unit.SourceSha256, unit.DraftVersion,
        item_id = ChosenDraft.Id, item_version = ChosenDraft.Version
    };

    private async void OpenDrafts(object sender, RoutedEventArgs e)
    {
        if (!CompareDrafts.IsEnabled || Busy || unit.DraftItems.Length == 0) return;
        ++generation;
        comparing = draftWaiting = true;
        Editing.Visibility = Visibility.Collapsed;
        DraftPanel.Visibility = Visibility.Visible;
        ChapterHeading.Set(DraftScope, DraftDetail, Labels, page.Chapter,
            $"區塊 {Array.IndexOf(page.Units, unit) + 1}　比較整個區塊，共 {page.Paragraphs.Count(p => p.Unit == unit.Id)} 段。");
        DraftCurrentHeading.Text = unit.Selected == null ? "尚無完整選稿" : $"現稿 · 第 {unit.Version} 版";
        DraftItems.ItemsSource = unit.DraftItems;
        DraftItems.SelectedIndex = 0;
        await ReadDraftAsync();
        if (Window.GetWindow(this)?.IsActive == true) DraftItems.Focus();
    }

    private void DraftButtons()
    {
        var choosing = draftAction == null;
        DraftItems.IsEnabled = choosing && !draftWaiting;
        DraftLater.IsEnabled = DraftCancel.IsEnabled = DraftConfirm.IsEnabled = !draftWaiting;
        DraftLater.Visibility = choosing || draftCommand != null ? Visibility.Visible : Visibility.Collapsed;
        DraftAdopt.Visibility = choosing && draftPreview?.AdoptBlocked == null && draftPreview != null
            ? Visibility.Visible : Visibility.Collapsed;
        DraftDiscard.Visibility = choosing && draftPreview?.DiscardBlocked == null && draftPreview != null
            ? Visibility.Visible : Visibility.Collapsed;
        DraftConfirm.Visibility = choosing ? Visibility.Collapsed : Visibility.Visible;
        DraftCancel.Visibility = !choosing && draftCommand == null ? Visibility.Visible : Visibility.Collapsed;
        DraftConfirm.Content = draftCommand != null ? "查詢結果" : draftAction == "adopt_draft" ? "確認採用" : "確認捨棄";
    }

    private async void ChooseDraft(object sender, SelectionChangedEventArgs e)
    {
        if (!comparing || draftWaiting || draftAction != null || DraftItems.SelectedIndex < 0) return;
        await ReadDraftAsync();
    }

    private async Task ReadDraftAsync()
    {
        draftWaiting = true;
        draftPreview = null;
        DraftButtons();
        DraftCurrent.Clear();
        DraftProposed.Clear();
        var item = ChosenDraft;
        DraftHeading.Text = item.Label;
        DraftDiscard.Content = item.Active ? "捨棄這份暫存" : "捨棄這份副本";
        DraftNotice.Text = "正在核對現稿與草稿…";
        try
        {
            var data = await DesktopAsync("draft", new { api_version = 1, spec = DraftSpec });
            var view = Read<DraftPreview>(data);
            if (view.UnitId != unit.Id || view.ItemId != item.Id || view.ItemVersion != item.Version ||
                string.IsNullOrEmpty(view.PreviewRevision)) throw new JsonException();
            DraftCurrent.Text = view.Current ?? (view.AdoptBlocked == "partial_draft"
                ? "尚未選稿。已存的局部稿仍留在原段。" : "此區塊尚未選稿。");
            DraftProposed.Text = view.Text;
            DraftCurrent.ScrollToHome();
            DraftProposed.ScrollToHome();
            DraftHeading.Text = item.Label + (view.BaseVersion == 0
                ? " · 選稿前編寫" : $" · 依第 {view.BaseVersion} 版編寫");
            draftPreview = view;
            DescribeDraft();
        }
        catch (Exception ex)
        {
            DraftNotice.Text = (ex is InvalidOperationException ? ex.Message : "暫時無法讀取草稿。") +
                " 請按「稍後處理」回原段重新核對。";
        }
        finally { draftWaiting = false; DraftButtons(); }
    }

    private void DescribeDraft()
    {
        var view = draftPreview!;
        DraftNotice.Text = view.AdoptBlocked switch
        {
            "finalized" or "stale_finalization" => "此區塊已有定案，僅供比較。若需修改，請回「待辦與審核」填寫原因並重新開啟人工審查。",
            "manual_hold" or "manual_reject" => "現稿已由人工保留，僅供比較。若需處理，請回「待辦與審核」選「解除保留」。",
            "pipeline_active" => "仍有工作進行中。請等工作結束或停妥後再比較。",
            "unresolved_request" => "仍有派送結果未確認，請先查回原工作。",
            "partial_draft" => "此區塊已有局部譯稿，保留原段與草稿。可先複製文字另存。",
            "same_text" => "這份文字已存入現稿。捨棄同文草稿會保留現稿與其他副本。",
            "invalid_text" => "草稿文字或段落格式不完整，無法採用。捨棄前可先複製另存。",
            "source_changed" => "來源或區塊已改變，請先複製文字另存並核對原稿。",
            null when view.BaseVersion != unit.Version => "這份草稿依舊版編寫，請逐段核對。採用會以整份草稿建立新人工稿。",
            null => "採用會新增一版人工稿，保留舊修訂。捨棄只移除選取的這一份。",
            _ => "此稿受保護，僅供比較。可複製文字另存。"
        };
    }

    private void AskDraft(object sender, RoutedEventArgs e)
    {
        if (draftWaiting || draftAction != null || draftPreview == null || sender is not Button { IsVisible: true }) return;
        var adopt = sender == DraftAdopt;
        draftAction = adopt ? "adopt_draft" : "discard_draft";
        var label = $"{ChosenDraft.Label}第 {ChosenDraft.Version} 版";
        DraftNotice.Text = adopt
            ? $"確定採用「{label}」作為整個區塊的新人工稿？保留歷次修訂與其他草稿，仍需另行定案。"
            : $"確定只捨棄「{label}」？無法復原。現稿與其他草稿會保留。";
        DraftButtons();
        if (Window.GetWindow(this)?.IsActive == true) DraftCancel.Focus();
    }

    private void CancelDraft(object sender, RoutedEventArgs e)
    {
        if (draftWaiting || draftCommand != null) return;
        draftAction = null;
        DescribeDraft();
        DraftButtons();
    }

    private Task<JsonElement> DraftReceiptAsync() =>
        DesktopAsync("receipt", new { api_version = 1, command_id = draftCommand });

    private async void ConfirmDraft(object sender, RoutedEventArgs e)
    {
        if (draftWaiting || draftPreview == null || draftAction == null) return;
        draftWaiting = true;
        DraftButtons();
        DraftNotice.Text = draftCommand == null ? "正在核對版本並儲存…" : "正在查詢原回執…";
        try
        {
            var stamp = draftPreview.PreviewRevision;
            JsonElement result;
            if (draftCommand != null) result = await DraftReceiptAsync();
            else
            {
                draftCommand = Guid.NewGuid().ToString("N");
                try
                {
                    result = await DesktopAsync("confirm", new
                    {
                        api_version = 1, command_id = draftCommand, action = draftAction,
                        spec = DraftSpec, preview_revision = stamp
                    });
                }
                catch (CoreRefusal ex)
                {
                    draftAction = draftCommand = null;
                    draftPreview = null;
                    DraftNotice.Text = ex.Message + " 請按「稍後處理」回原段重新核對。";
                    return;
                }
                catch (Exception) when (!lifetime.IsCancellationRequested)
                {
                    result = await DraftReceiptAsync();
                }
            }
            if (result.GetProperty("state").GetString() != "saved" ||
                result.GetProperty("command_id").GetString() != draftCommand ||
                result.GetProperty("action").GetString() != draftAction ||
                result.GetProperty("preview_revision").GetString() != stamp ||
                result.GetProperty("unit_id").GetString() != unit.Id ||
                result.GetProperty("item_id").GetString() != ChosenDraft.Id ||
                result.GetProperty("item_version").GetInt32() != ChosenDraft.Version)
                throw new JsonException();
            await CloseDraftAsync(result);
        }
        catch (Exception)
        {
            DraftNotice.Text = "尚未核對回執。請查詢原結果，系統不會自動重送。";
        }
        finally { draftWaiting = false; DraftButtons(); }
    }

    private async void LeaveDraft(object sender, RoutedEventArgs e)
    {
        if (!draftWaiting) await CloseDraftAsync();
    }

    private async Task CloseDraftAsync(JsonElement? receipt = null)
    {
        draftWaiting = stale = true;
        var adopt = draftAction == "adopt_draft";
        await LoadAsync(null);
        comparing = draftWaiting = false;
        draftPreview = null;
        draftCommand = draftAction = null;
        DraftItems.ItemsSource = null;
        DraftCurrent.Clear();
        DraftProposed.Clear();
        DraftPanel.Visibility = Visibility.Collapsed;
        Editing.Visibility = Visibility.Visible;
        ShowEditState();
        if (stale) Notice.Text = "暫時無法核對現稿，請重新整理。";
        if (receipt is { } saved)
        {
            if (stale || SelectionBasis != (saved.GetProperty("selected").GetString(), saved.GetProperty("version").GetInt32(),
                                          saved.GetProperty("draft_version").GetInt32()))
                Notice.Text = "已收到回執，現稿有變動，請重新核對。";
            else
                Notice.Text = (adopt ? "已新增一版人工稿，尚未定案。" : "已捨棄指定項目，現稿不變。") +
                    (unit.DraftItems.Any(i => i.Active) ? "仍有暫存，請繼續核對。" : "");
            Saved?.Invoke();
        }
        ReturnFocus();
    }
}
