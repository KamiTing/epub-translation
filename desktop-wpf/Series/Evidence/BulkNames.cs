using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using J = System.Text.Json.JsonElement;

namespace Workshop.Desktop;

internal sealed partial class SeriesEvidenceWindow
{
    // Every full name starts unchecked. Never bulk-link an identity or grant use in a book.
    private async void BulkNames(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        var candidates = A(inventory, "items").Where(row => Yes(row, "bulk_eligible")).ToArray();
        if (candidates.Length == 0) return;
        var panel = new DockPanel { Margin = new Thickness(20) };
        var dialog = new Window
        {
            Owner = this, Title = "集中核對全名", WindowStartupLocation = WindowStartupLocation.CenterOwner,
            Width = Math.Min(800, ActualWidth), Height = Math.Min(680, ActualHeight), MinWidth = 460, MinHeight = 340,
            Foreground = Foreground, Background = Background, FontFamily = FontFamily, FontSize = FontSize, Content = panel
        };
        AutomationProperties.SetAutomationId(dialog, "EvidenceNamesDialog");
        var note = new TextBlock
        {
            Text = "本頁只列出證據完整、未發現衝突的全名。逐筆比對後勾選，每筆各建一個身分。既有人物的其他叫法請回清單個別連結。",
            TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 14)
        };
        DockPanel.SetDock(note, Dock.Top);
        panel.Children.Add(note);
        var footer = new DockPanel { Margin = new Thickness(0, 12, 0, 0) };
        DockPanel.SetDock(footer, Dock.Bottom);
        panel.Children.Add(footer);
        var cancel = new Button { Content = "取消", IsCancel = true, Margin = new Thickness(6, 0, 0, 0) };
        var submit = new Button { Content = "核准 0 筆", Style = (Style)FindResource("Commit"), IsEnabled = false };
        AutomationProperties.SetAutomationId(submit, "EvidenceNamesConfirm");
        submit.Click += (_, _) => dialog.DialogResult = true;
        DockPanel.SetDock(cancel, Dock.Right);
        DockPanel.SetDock(submit, Dock.Right);
        footer.Children.Add(cancel);
        footer.Children.Add(submit);
        footer.Children.Add(new TextBlock { Text = "核准不會開放跨卷引用。", VerticalAlignment = VerticalAlignment.Center, TextWrapping = TextWrapping.Wrap });
        var list = new StackPanel();
        panel.Children.Add(new ScrollViewer { Content = list, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled });
        var selected = new List<(CheckBox Check, J Row)>();
        foreach (J row in candidates)
        {
            string label = Form(Field(row, "item"));
            var box = new CheckBox { Content = new TextBlock { Text = label, TextWrapping = TextWrapping.Wrap }, Margin = new Thickness(2, 10, 14, 4), Foreground = Foreground };
            AutomationProperties.SetName(box, label);
            AutomationProperties.SetAutomationId(box, $"EvidenceName{selected.Count}");
            selected.Add((box, row));
            box.Click += (_, _) =>
            {
                int count = selected.Count(x => x.Check.IsChecked == true);
                submit.IsEnabled = count > 0;
                submit.Content = $"核准 {count} 筆";
            };
            list.Children.Add(box);
            foreach (var p in A(row, "evidence"))
            {
                string volume = N(p, "volume") > 0 ? $" · 卷 {N(p, "volume")}" : "";
                list.Children.Add(new TextBlock
                {
                    Text = $"{SourceLanguage(S(p, "language"))}　{S(p, "edition")}{volume} · 第 {N(p, "number")} 段\n{S(p, "quote")}",
                    TextWrapping = TextWrapping.Wrap, Margin = new Thickness(24, 0, 14, 9)
                });
            }
        }
        if (dialog.ShowDialog() != true) return;
        var rows = selected.Where(x => x.Check.IsChecked == true).Select(x => x.Row).ToArray();
        if (rows.Length == 0) return;
        var saved = await Save("decide", new { batch = rows.Select(Pin).ToArray() });
        var receipts = A(saved, "items");
        if (receipts.Length != rows.Length || receipts.Where((r, i) => S(r, "id") != S(rows[i], "id")
            || S(r, "state") != "approved" || N(r, "revision") != N(rows[i], "revision") + 1).Any())
        {
            uncertain = true;
            throw new InvalidOperationException("核准回執與勾選項目不符，未重送。請重新整理並查閱紀錄。");
        }
        groupFilter = null;
        await LoadClaims(N(inventory, "offset"));
        Notice.Text = $"已核准 {rows.Length} 筆全名。未勾選項目維持原狀。要在後卷使用，請分別指定引用範圍。";
    });
}
