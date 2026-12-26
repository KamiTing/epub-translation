using System;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows.Controls;

namespace Workshop.Desktop;

internal partial class SessionWindow
{
    internal static async Task<int> CheckWithdrawal(string folder)
    {
        if (Directory.Exists(folder) || File.Exists(folder)) return 2;
        Directory.CreateDirectory(folder);
        try
        {
            // Set up one adopted batch via the same reader commands. Its creation
            // and immediate Ctrl+Z are covered separately by the term UI check.
            var root = Path.Combine(folder, "withdraw");
            var w = await Hidden(root);
            string text = w.Paper.EditorText;
            int first = text.IndexOf("老人舉", StringComparison.Ordinal);
            int last = text.IndexOf("老人沒有", StringComparison.Ordinal);
            var id = await w.host.Call<string>(new { op = "termOffer", chapter = 0, expected = 0,
                start = first, end = first+2, scope = "chapter", selected = new[]{first,last},
                id = "reader-withdraw", replacement = "老船長" });
            await w.Saved(() => w.WriteDecision(id));
            Require(w.Version == 1,"initial batch " + w.Status.Text);
            int changed = w.Paper.EditorText.IndexOf("老船長沒有", StringComparison.Ordinal);
            w.Paper.SelectOffsets(changed, changed+3);
            w.Paper.InsertText("同行的人");
            await w.Ready();
            await w.CloseChecked();
            w = await Hidden(root);
            await w.Click(w.More);
            await w.Click(w.Item("修改紀錄"));
            await w.Click(w.Item("查看第 1 版的稱呼修改"));
            Require(w.Items.Children.OfType<TextBlock>().Any(x => x.Text.Contains("可撤回 1 處，保留 1 處")) &&
                w.Version == 2, "wrong withdrawal preview " + w.Status.Text);
            w.Capture(Path.Combine(folder, "preserve.png"));
            await w.Click(w.Item("確認撤回 1 處"));
            Require(w.Paper.EditorText == text.Replace("老人沒有", "同行的人沒有") && w.Version == 3,
                "manual edits or protected final lost " + w.Status.Text);
            await w.CloseChecked();
            File.WriteAllText(Path.Combine(folder,"passed.txt"),
                "Withdraw one surviving replacement; keep the manual edit and the protected sentence after reopening.");
            return 0;
        }
        catch (Exception ex)
        {
            File.WriteAllText(Path.Combine(folder,"failure.txt"), ex.ToString());
            return 1;
        }
    }
}
