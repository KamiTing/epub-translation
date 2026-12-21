using System;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;

namespace Workshop.Desktop;

internal partial class SessionWindow
{
    // A separate scenario avoids running the R03 transport suite for every
    // change to the editorial toolbar. Always starts with a clean sample.
    internal static async Task<int> CheckReview(string folder)
    {
        if (Directory.Exists(folder) || File.Exists(folder)) return 2;
        Directory.CreateDirectory(folder);
        try
        {
            string root = Path.Combine(folder, "review");
            var w = await Hidden(root);
            var paper = w.Paper;
            string initial = paper.EditorText;
            int at = initial.IndexOf("老人一看就笑了。", StringComparison.Ordinal);
            async Task<ReviewState> Plan() => await w.host.Call<ReviewState>(
                new { op = "resume", chapter = w.ChapterIndex, expected = w.Version });
            Require((await Plan()).Checks.Single().Status == "reuse", "legacy confirmed");
            paper.SelectOffsets(at+2,at+2);
            paper.EditKey(Key.Enter,ModifierKeys.None);
            await w.Ready();
            Require(w.Version == 1 && paper.EditorText == initial.Insert(at+2,"\n") &&
                (await Plan()).Checks.Single().Status == "reuse", "confirmed layout");
            paper.EditKey(Key.Back,ModifierKeys.None);
            await w.Ready();
            Require(w.Version == 2 && paper.EditorText == initial &&
                (await Plan()).Checks.Single().Status == "reuse","confirmed rejoin");
            paper.SelectOffsets(at+2,at);
            paper.InsertText("旅");
            Require(w.RevisionStrip.IsVisible && w.Replacement.Text == "旅" &&
                w.Version == 2 && paper.EditorText == initial, "first character retained");
            w.CancelRevision(w,new RoutedEventArgs());
            Require(!w.RevisionStrip.IsVisible && w.Version == 2, "cancel draft");
            paper.SelectOffsets(at,at+2);
            paper.PasteText("老船長");
            w.Capture(Path.Combine(folder,"draft.png"));
            await w.Click(w.SaveRevision);
            Require(w.Version == 2 && !w.RevisionStrip.IsVisible && paper.EditorText == initial,
                "separate draft " + w.RevisionHint.Text);
            await w.CloseChecked();
            w = await Hidden(root);
            paper = w.Paper;
            paper.SelectOffsets(0,0);
            await w.Click(w.More);
            await w.Click(w.Item("修訂與候選"));
            await w.Click(w.Item("定案修訂"));
            Require(paper.EditStart == at && paper.SelectedText == "老人", "locate correct occurrence");
            w.Capture(Path.Combine(folder,"compare.png"));
            await w.Click(w.Item("採用修訂"));
            Require(w.Version == 3 && paper.EditorText.Contains("老船長一看就笑了") &&
                (await Plan()).Checks.Single().Status == "pending", "adoption " + w.Status.Text);
            await w.Click(w.Undo);
            Require(w.Version == 4 && paper.EditorText == initial &&
                (await Plan()).Checks.Single().Status == "reuse", "undo approval");
            await w.Click(w.More);
            await w.Click(w.Item("修訂與候選"));
            await w.Click(w.Item("比較備選稿"));
            await w.Click(w.Item("採用這份譯稿"));
            Require(paper.EditorText.Contains("「終於來了啊。」") &&
                (await Plan()).Checks.Single().Status == "reuse","workspace adoption " + w.Status.Text);
            await w.Click(w.Undo);
            int del = initial.IndexOf("我攤開地圖",StringComparison.Ordinal);
            int end = initial.IndexOf('\n',del);
            paper.SelectOffsets(del,end);
            paper.EditKey(Key.Delete, ModifierKeys.None);
            await w.Ready();
            await w.Click(w.More);
            await w.Click(w.Item("審核與沿用"));
            await w.Click(w.Item("可能缺譯"));
            Require(w.Items.Children.OfType<TextBlock>().Any(t => t.Text.Contains("地図を広げても")),
                    "original evidence");
            w.Items.Children.OfType<TextBox>().Single().Text = "自寫教材的節錄";
            await w.Click(w.Item("確認刻意刪節"));
            Require(w.Version == 8 && (await Plan()).Gaps.Single().Status == "omitted", "omission " + w.Status.Text);
            await w.Click(w.Undo);
            Require((await Plan()).Gaps.Single().Status == "missing", "coverage undo");
            await w.Click(w.Undo);
            Require(paper.EditorText == initial && (await Plan()).Gaps.Length == 0, "restore sentence");
            int a = initial.IndexOf("「等雨停了",StringComparison.Ordinal);
            int b = initial.IndexOf("我回頭",a,StringComparison.Ordinal)-1;
            paper.SelectOffsets(a,b);
            await w.Ready();
            await w.ReadSource(true);
            Require(w.lookupCard.IsVisible && w.excerpt?.Grouped == true, "local lookup");
            w.Capture(Path.Combine(folder,"lookup.png"));
            w.HideLookup();
            await w.CloseChecked();
            File.WriteAllText(Path.Combine(folder,"passed.txt"),
                "Legacy final, layout, separate draft, reopen, adopt/undo, workspace, gap and source, disposition and undo, lookup.");
            return 0;
        }
        catch (Exception ex)
        {
            File.WriteAllText(Path.Combine(folder, "failure.txt"), ex.ToString());
            return 1;
        }
    }
}
