using System;
using System.IO;
using System.Linq;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using System.Windows.Controls;
using System.Windows.Threading;

namespace Workshop.Desktop;

internal partial class SessionWindow
{
    // Generate a separate self-written book for each check. No user workspace is accepted.
    internal static async Task<int> CheckChapterNames(string folder)
    {
        if (Directory.Exists(folder) || File.Exists(folder)) return 2;
        Directory.CreateDirectory(folder);
        try
        {
            string root = Path.Combine(folder, "sample");
            var initial = await Hidden(root);
            await initial.CloseChecked();
            string file = Path.Combine(root, "book.json");
            var info = JsonNode.Parse(File.ReadAllText(file))!;
            const string first = "００　霧裡的燈", second = "xx.5　回信";
            info["chapters"]![0]!["title"] = first;
            info["chapters"]![1]!["title"] = second;
            File.WriteAllText(file, info.ToJsonString());
            var w = await Hidden(root);
            Require(!w.NextSection.IsVisible && w.ChapterTitle.Text == first, "initial heading");
            await w.Click(w.Contents);
            Require(w.Item(first) != w.Item(second) && !w.HasAction("第 1 章") && !w.HasAction("第 2 章"),
                "the catalogue must not prepend a second chapter number");
            w.Capture(Path.Combine(folder, "catalogue.png"));
            await w.Click(w.Item(first));
            w.Paper.ScrollToEdge(true);
            await w.Ready();
            Require(w.NextSection.IsVisible && w.NextLabel.Text.Contains(second), "next entry at bottom");
            w.Capture(Path.Combine(folder, "next.png"));
            await w.Click(w.Display);
            await w.Click(w.Item("改為直排"));
            w.Paper.ScrollToEdge(true);
            await w.Ready();
            Require(w.NextSection.IsVisible && w.vertical, "vertical next entry");
            await w.Click(w.NextSection);
            w.Paper.ScrollToEdge(true);
            await w.Ready();
            Require(w.ChapterIndex == 1 && w.ChapterTitle.Text == second &&
                w.SampleEnd.IsVisible && !w.NextSection.IsVisible, "last chapter");
            w.Capture(Path.Combine(folder, "end.png"));
            await w.CloseChecked();
            w = await Hidden(root);
            Require(w.ChapterIndex == 1 && w.ChapterTitle.Text == second, "resume by internal index");
            await w.Click(w.Editions);
            Require(w.HasAction("前往　" + first) && w.HasLabel("目前　" + second), "export scope");
            await w.Click(w.Item("前往　" + first));
            Require(w.ChapterIndex == 0, "return");
            await w.BeginObservation("first-read", "自然初讀");
            await w.Click(w.Record);
            Require(w.HasLabel(first) && w.HasLabel("後面還有章節"), "reading scope");
            w.Capture(Path.Combine(folder, "scope.png"));
            w.EndRecord();
            w.Collapse();
            await w.CloseChecked();

            info["chapters"]![0]!["title"] = second;
            File.WriteAllText(file, info.ToJsonString());
            w = await Hidden(root);
            await w.Click(w.Contents);
            var sameTitle = w.Items.Children.OfType<Button>().Where(b =>
                ((StackPanel)b.Content).Children.OfType<TextBlock>().First().Text == second).ToArray();
            Require(sameTitle.Length == 2, "do not deduplicate titles");
            await w.Click(sameTitle[1]);
            Require(w.ChapterIndex == 1, "second occurrence");
            await w.CloseChecked();
            File.WriteAllText(Path.Combine(folder, "passed.txt"),
                "Author labels, catalogue, horizontal and vertical chapter end, resume, EPUB panel, reading scope, duplicate labels");
            return 0;
        }
        catch (Exception e)
        {
            File.WriteAllText(Path.Combine(folder, "failure.txt"), e.ToString());
            return 1;
        }
    }
}
