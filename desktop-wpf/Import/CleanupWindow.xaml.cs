using System;
using System.Linq;
using System.Windows;
using System.Windows.Controls;

namespace Workshop.Desktop;

internal sealed partial class CleanupWindow : Window
{
    internal CleanupPlan Draft { get; private set; }
    private readonly bool readOnly;
    private bool updating;

    internal CleanupWindow(string filename, CleanupPlan plan, bool readOnly = false)
    {
        Draft = plan;
        this.readOnly = readOnly;
        InitializeComponent();
        Width = Math.Min(Width, SystemParameters.WorkArea.Width);
        Height = Math.Min(Height, SystemParameters.WorkArea.Height);
        CleanupFile.ToolTip = CleanupFile.Text = filename;
        CleanupHint.Text = readOnly
            ? "已保存的清理設定（唯讀）。如需不同設定，請在批次整理中建立獨立工作稿。"
            : "同一檔案的各範圍共用設定。確認保存或匯入後才會生效，原檔和既有稿不變。";
        if (readOnly)
        {
            CleanupApply.Visibility = CleanupReset.Visibility = Visibility.Collapsed;
            CleanupCancel.Content = "關閉";
        }
        CleanExtras.IsEnabled = !readOnly;
        CleanSpacing.IsEnabled = !readOnly;
        if (plan.Info.Groups.Length == 0) CleanExtras.Visibility = Visibility.Collapsed;
        if (!plan.HasSpacing) CleanSpacing.Visibility = ShowSpaces.Visibility = Visibility.Collapsed;
        updating = true;
        ShowSpaces.IsChecked = plan.Info.Dense;
        Refresh();
    }

    private void Refresh()
    {
        updating = true;
        CleanExtras.IsChecked = Draft.Extras;
        CleanSpacing.IsChecked = Draft.Spacing;
        CleanupSummary.Text = Draft.Summary;
        int selected = Math.Max(0, CleanupItems.SelectedIndex);
        var info = Draft.Info;
        var labels = info.Groups.Select(g => (Draft.Excluded(g) ? "排除" : "保留") + $" · {g.Label}\n{g.Location}")
            .Concat(info.Samples.Select(s => "換行與縮排\n" + s.Location)).ToList();
        if (Draft.HasSpacing && info.Samples.Length == 0) labels.Add("換行與縮排");
        CleanupItems.ItemsSource = labels;
        if (labels.Count > 0)
        {
            CleanupItems.SelectedIndex = selected;
            CleanupItems.ScrollIntoView(labels[selected]);
        }
        updating = false;
        Display();
    }

    private void OptionsChanged(object sender, RoutedEventArgs e)
    {
        if (updating) return;
        if (sender == ShowSpaces) { Display(); return; }
        if (readOnly) return;
        Draft = Draft with { Extras = CleanExtras.IsChecked == true, Spacing = CleanSpacing.IsChecked == true };
        Refresh();
    }

    private void ChangeGroup(object sender, RoutedEventArgs e)
    {
        int index = CleanupItems.SelectedIndex;
        if (readOnly || !Draft.Extras || index < 0 || index >= Draft.Info.Groups.Length) return;
        var group = Draft.Info.Groups[index];
        Draft = Draft with { Kept = Draft.Excluded(group)
            ? [.. Draft.Kept, group.Id] : Draft.Kept.Where(id => id != group.Id).ToArray() };
        Refresh();
    }

    private void SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (!updating) Display();
    }

    private void Display()
    {
        int index = CleanupItems.SelectedIndex;
        var info = Draft.Info;
        Comparison.ScrollToTop();
        ToggleGroup.Visibility = Visibility.Collapsed;
        Pair.Visibility = Visibility.Visible;
        CleanupLocation.Text = CleanupContext.Text = "";
        if (index < 0)
        {
            CleanupHeading.Text = "沒有符合自動清理規則的內容";
            Pair.Visibility = Visibility.Collapsed;
            return;
        }
        if (index < info.Groups.Length)
        {
            var group = info.Groups[index];
            bool excluded = Draft.Excluded(group);
            CleanupHeading.Text = group.Label;
            CleanupLocation.Text = group.Location;
            if (!readOnly && Draft.Extras)
            {
                ToggleGroup.Visibility = Visibility.Visible;
                ToggleGroup.Content = excluded ? "保留這組" : "重新排除這組";
            }
            CleanupBefore.Text = string.Join("\n", group.Items.Select(i => i.Text));
            var visible = group.Items.Where(i => !Draft.Hidden(group, i)).ToArray();
            CleanupAfter.Text = excluded ? "從正文排除，保留原始出處。" : visible.Length == 0 ? "已手動隱藏。"
                : string.Join("\n", visible.Select(i => i.Text));
            if (visible.Length < group.Items.Length) CleanupContext.Text = "此組另有手動隱藏的段落。\n";
            if (group.Context.Length > 0)
                CleanupContext.Text += "來源中緊接的文字\n" + string.Join("\n", group.Context.Select(i => i.Text));
            return;
        }
        CleanupHeading.Text = "換行與縮排";
        CleanupContext.Text = info.Dense
            ? "每段後減少一個規律空行，額外留白與場景分隔保留。" + (info.Indent ? "一併移除固定的四格半形縮排。" : "")
            : "僅整理段落兩端的網頁排版空白，保留句內空格、全形縮排和圖文標記。";
        if (info.Samples.Length == 0)
        {
            Pair.Visibility = Visibility.Collapsed;
            CleanupLocation.Text = "沒有可供對照的短段落。";
            return;
        }
        var sample = info.Samples[index - info.Groups.Length];
        CleanupLocation.Text = sample.Location;
        bool mark = ShowSpaces.IsChecked == true;
        if (mark) CleanupContext.Text += "\n· 表示半形空格，⇥ 表示定位字元，↵ 表示換行。段落間仍會分行。";
        string Show(string text) => mark ? text.Replace(" ", "·").Replace("\t", "⇥").Replace("\n", "↵\n") : text;
        CleanupBefore.Text = Show(sample.Before);
        CleanupAfter.Text = Show(Draft.Spacing ? sample.After : sample.Before);
    }

    private void Reset(object sender, RoutedEventArgs e)
    {
        if (readOnly) return;
        Draft = Draft with { Extras = true, Spacing = true, Kept = [] };
        Refresh();
    }

    private void Apply(object sender, RoutedEventArgs e)
    {
        if (!readOnly) DialogResult = true;
    }
}
