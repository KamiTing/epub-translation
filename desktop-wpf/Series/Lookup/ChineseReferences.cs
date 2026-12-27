using System;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;

namespace Workshop.Desktop;

internal sealed partial class SeriesLookupWindow
{
    private sealed record Witness(string Id, int Revision, string Word, string Edition, int Volume, int Number)
    {
        public override string ToString() => $"{Word}　·　{Edition} 第 {Volume} 卷第 {Number} 段";
    }
    private sealed record Spelling(string Id, [property: System.Text.Json.Serialization.JsonPropertyName("spelling")] string SpellingText, string? Word)
    {
        public override string ToString() => $"{SpellingText} → {Word ?? "依據已失效"}";
    }
    private sealed record References(Witness[] Items, int Total, int Version, Spelling[] Choices);
    private bool changingWitness;
    private string sourceText = "";
    private int witnessVersion;
    private int searchEpoch;

    private void ResetChinese()
    {
        ++searchEpoch;
        sourceText = SourceWord.Text = ChineseQuery.Text = "";
        ShowChinese.Visibility = ChinesePanel.Visibility = ExistingPanel.Visibility = Visibility.Collapsed;
        LookupReport.Visibility = Visibility.Visible;
        Witnesses.ItemsSource = CurrentChoices.ItemsSource = null;
        WitnessHint.Text = "";
    }
    private void CloseChinese(object sender, RoutedEventArgs e)
    {
        ++searchEpoch;
        request?.Cancel();
        ChinesePanel.Visibility = Visibility.Collapsed;
        LookupReport.Visibility = Visibility.Visible;
        LookupStatus.Text = "未新增對應，已保留原設定。";
    }
    private async void OpenChinese(object sender, RoutedEventArgs e)
    {
        var selected = LookupDetails.SelectedText.Trim();
        var term = selected.Length == 0 ? query : selected;
        SourceWord.Text = term.Length <= 100 && sourceText.Contains(term) ? term : "";
        LookupReport.Visibility = Visibility.Collapsed;
        ChinesePanel.Visibility = Visibility.Visible;
        ChinesePanel.ScrollToHome();
        ChineseQuery.Focus();
        await FindWitnesses();
    }
    private async void FindChinese(object sender, RoutedEventArgs e) => await FindWitnesses();
    private async void ChineseKeys(object sender, KeyEventArgs e)
    {
        if (e.Key == Key.Enter) { e.Handled = true; await FindWitnesses(); }
    }
    private void ChineseChanged(object sender, TextChangedEventArgs e)
    {
        ++searchEpoch;
        Witnesses.ItemsSource = null;
        WitnessHint.Text = "按 Enter 查詢，留白可列出適用詞條。";
    }
    private void WitnessChanged(object sender, SelectionChangedEventArgs e)
        => AssignWitness.IsEnabled = Witnesses.SelectedItem is Witness;
    private async Task FindWitnesses()
    {
        if (LookupHits.SelectedItem is not Hit hit) return;
        var epoch = ++searchEpoch;
        Witnesses.ItemsSource = CurrentChoices.ItemsSource = null;
        ExistingPanel.Visibility = Visibility.Collapsed;
        LookupStatus.Text = "只查已開放給此段的中文詞條。讀音相同不代表同一人。";
        WitnessHint.Text = "正在核對版本和範圍…";
        var found = await Read<References>(new { action = "reference_search", hit.Chapter,
            hit.Paragraph, hit.Unit, query = ChineseQuery.Text.Trim() });
        if (epoch != searchEpoch) return;
        if (found == null) { WitnessHint.Text = "查閱失敗，請重查引用。"; return; }
        witnessVersion = found.Version;
        WitnessHint.Text = found.Total == 0
            ? "未找到適用詞條。可在「系列證據與稱呼」核准中文詞條，指定日文工作的人工查閱範圍。"
            : $"符合 {found.Total} 筆，列出 {found.Items.Length} 筆。請自行核對出處，只供本段本機初譯。";
        Witnesses.ItemsSource = found.Items;
        Witnesses.SelectedIndex = -1;
        CurrentChoices.ItemsSource = found.Choices;
        if (found.Choices.Length > 0)
        {
            ExistingPanel.Visibility = Visibility.Visible;
            CurrentChoices.SelectedIndex = 0;
        }
    }
    private async void ChangeWitness(object sender, RoutedEventArgs e)
    {
        if (changingWitness || LookupHits.SelectedItem is not Hit hit) return;
        var command = Guid.NewGuid().ToString("N");
        object body;
        string title;
        if (sender == WithdrawWitness && CurrentChoices.SelectedItem is Spelling old)
        {
            title = $"撤回本段指定「{old}」";
            body = new { action = "withdraw_reference", command_id = command, hit.Chapter,
                hit.Paragraph, hit.Unit, version = witnessVersion, old.Id, confirmed = true };
        }
        else if (sender == AssignWitness && Witnesses.SelectedItem is Witness row)
        {
            var spelling = SourceWord.Text.Trim();
            if (spelling.Length == 0 || !sourceText.Contains(spelling))
            {
                SourceWord.Focus();
                LookupStatus.Text = "請輸入本段出現的日文原詞。";
                return;
            }
            title = $"指定「{spelling} → {row.Word}」\n出處　{row}";
            body = new { action = "assign_reference", command_id = command, hit.Chapter, hit.Paragraph,
                hit.Unit, version = witnessVersion, row.Id, row.Revision, spelling, confirmed = true };
        }
        else return;
        if (MessageBox.Show(this, $"{hit.Heading} 第 {hit.Order} 段\n{title}\n\n只影響本段後續本機初譯，不更改現稿或發布系列配對。",
                "確認本段譯法", MessageBoxButton.OKCancel, MessageBoxImage.Question, MessageBoxResult.Cancel)
            != MessageBoxResult.OK) return;
        changingWitness = true;
        LookupRoot.IsEnabled = false;
        try
        {
            await host.CallAsync("POST", $"/books/{book}/native-knowledge", body, CancellationToken.None);
            await Inspect(hit);
            if (LookupJump.IsEnabled) LookupStatus.Text = "已儲存本段設定。現稿未變更，未派送模型。";
        }
        catch (CoreRefusal ex) { LookupStatus.Text = ex.Message; }
        catch (Exception)
        {
            ClearReport();
            LookupStatus.Text = "尚未確認回執。請按「重查引用」核對本段指定，系統不會自動重送。";
        }
        finally { changingWitness = false; LookupRoot.IsEnabled = true; }
    }
}
