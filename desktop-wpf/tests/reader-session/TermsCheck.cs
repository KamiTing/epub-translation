using System;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;

namespace Workshop.Desktop;

internal partial class SessionWindow
{
    // Only a fresh copy of 霧港來信. Exercise the same buttons, checkboxes,
    // version barriers and undo command as the reader, without system input.
    internal static async Task<int> CheckTerms(string folder)
    {
        if (Directory.Exists(folder) || File.Exists(folder)) return 2;
        Directory.CreateDirectory(folder);
        try
        {
            string root = Path.Combine(folder, "terms");
            var w = await Hidden(root);
            string initial = w.Paper.EditorText;
            int first = initial.IndexOf("老人舉起提燈。", StringComparison.Ordinal);
            int locked = initial.IndexOf("老人一看就笑了。", StringComparison.Ordinal);
            int last = initial.IndexOf("老人沒有回答。", StringComparison.Ordinal);
            Require(first >= 0 && locked > first && last > locked, "sample occurrences");
            const string name = "老船長";
            string single = initial.Remove(first, 2).Insert(first, name);
            string batch = initial.Remove(last, 2).Insert(last, name).Remove(first, 2).Insert(first, name);
            CheckBox[] Choices() => w.Items.Children.OfType<CheckBox>().ToArray();
            TextBox Input() => w.Items.Children.OfType<TextBox>().Single();
            bool Shows(string s) => w.Items.Children.OfType<TextBlock>().Any(t => t.Text.Contains(s));
            async Task Open(int start)
            {
                w.Paper.SelectOffsets(start + 2, start);
                w.Page.UpdateLayout();
                w.ShowSelectionTools();
                var buttons = (Panel)w.lookupCard.Child;
                if (start == locked)
                {
                    Require(w.LookupKey(Key.T, ModifierKeys.Alt), "term shortcut");
                    await w.Ready();
                }
                else await w.Click(buttons.Children.OfType<Button>().Single(
                    b => AutomationProperties.GetName(b) == "稱呼與術語"));
                Require(w.PanelTitle.Text == "稱呼與術語" && w.Drawer.IsVisible && Choices().Length == 0 &&
                    w.Paper.SelectedText == "老人" && w.Paper.DocumentPosition.Active == start,
                    "local preview and reverse selection " + w.Status.Text);
                Input().Text = name;
            }
            bool captured = false;
            async Task PreviewBatch()
            {
                await Open(first);
                await w.Click(w.Item("查看本章"));
                var boxes = Choices();
                Require(Input().Text == name && boxes.Length == 3 && boxes[0].IsChecked == true &&
                    !boxes[1].IsEnabled && boxes[1].IsChecked == false && boxes[2].IsEnabled &&
                    boxes[2].IsChecked == false && AutomationProperties.GetName(boxes[1]).Contains("一看就笑了"),
                    "only original checked, final protected " + w.Status.Text);
                boxes[0].IsChecked = false;
                Require(!w.Item("核對勾選").IsEnabled, "no targets");
                boxes[0].IsChecked = boxes[2].IsChecked = true;
                Require(Shows("2 處"), "number of selected targets");
                if (!captured) w.Capture(Path.Combine(folder, "preview.png"));
                captured = true;
                await w.Click(w.Item("核對勾選"));
                Require(w.Paper.EditorText == initial && w.PanelTitle.Text == "確認稱呼與術語" &&
                    Shows("舉起提燈") && Shows("沒有回答") && Shows("一看就笑了") &&
                    w.Item("確認套用 2 處").IsEnabled, "actual targets and exception before commit " + w.Status.Text);
            }
            await Open(locked);
            Require(!w.Item("只改這裡").IsEnabled && Shows("保留這裡"), "protected local occurrence");
            w.HideTool(w, new RoutedEventArgs());
            await Open(first);
            w.Capture(Path.Combine(folder, "local.png"));
            await w.Click(w.Item("只改這裡"));
            Require(w.Version == 1 && w.Paper.EditorText == single && w.Paper.SelectedText == name &&
                w.Paper.DocumentPosition.Active == first, "single occurrence adopted " + w.Status.Text);
            await w.Click(w.Undo);
            Require(w.Version == 2 && w.Paper.EditorText == initial && w.Paper.SelectedText == "老人",
                "local undo");
            await PreviewBatch();
            w.Capture(Path.Combine(folder, "confirm.png"));
            await w.Click(w.Item("取消這份修改"));
            Require(w.Version == 2 && w.Paper.EditorText == initial && w.Paper.SelectedText == "老人" &&
                (await w.host.Call<Offer[]>(new { op = "offers", chapter = w.ChapterIndex, expected = w.Version }))
                .All(o => o.Actor != "terms"), "cancel and dismiss");
            await PreviewBatch();
            await w.Click(w.Item("確認套用 2 處"));
            Require(w.Version == 3 && w.Paper.EditorText == batch && w.Paper.SelectedText == name &&
                w.Paper.DocumentPosition.Active == first, "one atomic batch " + w.Status.Text);
            w.Paper.EditKey(Key.Z, ModifierKeys.Control);
            await w.Ready();
            Require(w.Version == 4 && w.Paper.EditorText == initial && w.Paper.SelectedText == "老人" &&
                w.Paper.DocumentPosition.Active == first, "one Ctrl+Z restores both and selection");

            await PreviewBatch();
            await w.Click(w.Item("稍後處理"));
            w.Paper.SelectOffsets(last, last + 2);
            w.Paper.InsertText("旅人");
            await w.Ready();
            await w.CloseChecked();
            w = await Hidden(root);
            await w.Click(w.More);
            await w.Click(w.Item("修訂與候選"));
            await w.Click(w.Item("稱呼與術語"));
            Require(Shows("無法套用") && w.Version == 5 &&
                w.Paper.EditorText == initial.Remove(last, 2).Insert(last, "旅人") &&
                w.Items.Children.OfType<Button>().Count() == 2, "stale offer after reopen " + w.Status.Text);
            w.Capture(Path.Combine(folder, "stale.png"));
            await w.Click(w.Item("取消這份修改"));
            await w.CloseChecked();
            File.WriteAllText(Path.Combine(folder, "passed.txt"),
                "Local only, protected exception, reverse selection, checked targets, explicit confirmation, " +
                "cancel, atomic batch, Ctrl+Z, deferred offer after conflicting edit and reopen.");
            return 0;
        }
        catch (Exception ex)
        {
            File.WriteAllText(Path.Combine(folder, "failure.txt"), ex.ToString());
            return 1;
        }
    }
}
