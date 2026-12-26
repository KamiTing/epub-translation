using System;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;

namespace Workshop.Desktop;

internal partial class SessionWindow
{
    private static async Task Until(Func<bool> condition, string failure)
    {
        for (int n = 0; n < 250; n++)
        {
            if (condition()) return;
            await Task.Delay(20);
        }
        throw new InvalidOperationException(failure);
    }

    internal static async Task<int> CheckSuggestions(string folder)
    {
        if (Directory.Exists(folder) || File.Exists(folder)) return 2;
        Directory.CreateDirectory(folder);
        try
        {
            var root = Path.Combine(folder, "suggestions");
            var w = await Hidden(root);
            await w.CheckLookup();
            const string phrase = "老人舉起提燈。";
            const string alternative = "老人把提燈高高舉起。";
            var original = w.Paper.EditorText;
            int a = original.IndexOf(phrase, StringComparison.Ordinal);
            TaskCompletionSource gate = new();
            w.waitForSample = token => gate.Task.WaitAsync(token);
            Button CardButton(string caption)
            {
                var rootPanel = (Panel)w.lookupCard.Child;
                return rootPanel.Children.OfType<Button>()
                    .Concat(rootPanel.Children.OfType<StackPanel>().SelectMany(p => p.Children.OfType<Button>()))
                    .Single(b => (string)b.Content == caption);
            }
            Task<Offer[]> ListOffers() => w.host.Call<Offer[]>(
                new { op = "offers", chapter = w.ChapterIndex, expected = w.Version });
            async Task Show(bool capture = false)
            {
                w.Paper.SelectOffsets(a + phrase.Length, a);
                w.Page.UpdateLayout();
                w.ShowSelectionTools();
                if (capture) w.Capture(Path.Combine(folder,"selection.png"));
                var pos = w.Paper.DocumentPosition;
                if (capture) Require(w.LookupKey(Key.R, ModifierKeys.Alt), "shortcut");
                else await w.Click(CardButton("重譯"));
                await Until(() => w.lookupCard.IsVisible && w.lookupCard.Child is DockPanel, "preview " + w.Status.Text);
                w.Page.UpdateLayout();
                var rect = w.lookupCard.TransformToAncestor(w.lookupLayer).TransformBounds(new Rect(w.lookupCard.RenderSize));
                Require(!rect.IntersectsWith(w.Paper.SelectionBounds(w.lookupLayer)) && w.Paper.DocumentPosition == pos,
                    "preview covers selection or moved reader");
                if (capture) w.Capture(Path.Combine(folder,"scope.png"));
            }
            async Task Send(bool shortcut = false)
            {
                gate = new(TaskCreationOptions.RunContinuationsAsynchronously);
                if (shortcut)
                {
                    Require(w.LookupKey(Key.Enter, ModifierKeys.Alt), "preview confirmation shortcut");
                    await w.Ready();
                }
                else await w.Click(CardButton("取得試讀建議"));
                Require(!w.lookupCard.IsVisible && w.Suggestion.IsVisible && w.suggestions[0].State == "waiting" &&
                    w.Paper.IsEnabled && w.Paper.SelectedText == phrase, "submit " + w.Status.Text);
            }
            async Task Receive()
            {
                var pos = w.Paper.DocumentPosition;
                var focus = Keyboard.FocusedElement;
                var version = w.Version;
                gate.SetResult();
                await Until(() => w.suggestions[0].State != "waiting", "late suggestion");
                Require(!w.Drawer.IsVisible && w.Version == version && w.Paper.DocumentPosition == pos &&
                    Keyboard.FocusedElement == focus && !w.queue.Dirty, "reply changed reader");
            }
            await Show(true);
            await w.Click(CardButton("取消"));
            Require(!w.LookupKey(Key.Enter, ModifierKeys.Alt) && (await ListOffers()).Length == 0 &&
                w.Paper.SelectedText == phrase, "preview side effect");
            await Show();
            await Send(true);
            await w.Click(w.Suggestion);
            gate.SetResult();
            Require((await ListOffers()).Length == 0 && !w.Suggestion.IsVisible && w.Version == 0,
                    "cancel pending response " + w.Status.Text);
            await Show();
            await Send();
            int far = original.IndexOf("我回頭一看", StringComparison.Ordinal);
            w.Paper.SelectOffsets(far, far+3);
            await w.Ready();
            var reading = w.Paper.DocumentPosition;
            await Receive();
            await w.Click(w.Suggestion);
            Require(w.Drawer.IsVisible && w.Paper.SelectedText == phrase && w.Paper.EditorText == original &&
                !w.Suggestion.IsVisible && !w.Status.Text.Contains("已取消"), "before adoption");
            w.Capture(Path.Combine(folder,"compare.png"));
            await w.Click(w.Item("回到閱讀"));
            Require(w.Paper.DocumentPosition == reading,"return to reading");
            await w.Click(w.Suggestion);
            await w.Click(w.Item("採用這個建議"));
            Require(w.Paper.EditorText == original.Replace(phrase, alternative) && w.Version == 1 &&
                w.Paper.SelectedText == "我回頭" && !w.Suggestion.IsVisible, "explicit adoption " + w.Status.Text);
            await w.Click(w.Undo);
            Require(w.Paper.EditorText == original && w.Version == 2, "undo");
            await Show();
            await Send();
            w.Paper.InsertText("老船長舉起提燈。");
            await w.Ready();
            await Receive();
            await w.Click(w.Suggestion);
            Require(w.Paper.EditorText == original.Replace(phrase,"老船長舉起提燈。") && w.Version == 3 &&
                w.Items.Children.OfType<Button>().Count() == 2 && w.Items.Children.OfType<TextBlock>()
                  .Any(t => t.Text.Contains("只供比較")), "stale candidate");
            w.Capture(Path.Combine(folder,"stale.png"));
            await w.Click(w.Item("略過建議"));
            await w.Click(w.Undo);
            await Show();
            await Send();
            await w.CloseChecked();
            w = await Hidden(root);
            await w.Click(w.More);
            await w.Click(w.Item("修訂與候選"));
            await w.Click(w.Item("重譯建議"));
            await w.Click(w.Item("接回試讀建議"));
            await w.Click(w.Item("在原句手改"));
            Require(!w.Drawer.IsVisible && w.Paper.SelectedText == phrase && w.Version == 4,
                "recovered offer " + w.Status.Text);
            w.Paper.InsertText("老人把提燈舉高。");
            await w.Ready();
            Require(w.Paper.EditorText == original.Replace(phrase, "老人把提燈舉高。"), "manual edit");
            await w.CloseChecked();
            File.WriteAllText(Path.Combine(folder,"passed.txt"),
                "Horizontal and vertical lookup, preview, cancel, delayed/local response, focus, comparison, reading anchor, adopt, undo, stale, reopen, direct typing.");
            return 0;
        }
        catch (Exception ex)
        {
            File.WriteAllText(Path.Combine(folder,"failure.txt"), ex.ToString());
            return 1;
        }
    }
}
