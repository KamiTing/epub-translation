using System;
using System.IO;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Input;
using System.Windows.Threading;

namespace Workshop.Desktop;

internal partial class SessionWindow
{
    // Called only in --check, before editing the self-written sample. The window
    // stays off screen. No system input, focus activation or clipboard access.
    private async Task CheckLookup()
    {
        var original = Paper.DocumentPosition;
        var direction = vertical;
        var text = Paper.EditorText;
        int version = Version;
        const string target = "雨停了，\n就把藍色";
        int a = text.IndexOf(target, StringComparison.Ordinal), b = a + target.Length;
        Require(a > 0, "sample lookup span");
        try
        {
            void CheckPlacement()
            {
                Page.UpdateLayout();
                var card = lookupCard.TransformToAncestor(lookupLayer).TransformBounds(new Rect(lookupCard.RenderSize));
                Require(lookupCard.IsVisible && card.Width > 0 && card.Height > 0 &&
                    !card.IntersectsWith(Paper.SelectionBounds(lookupLayer)) &&
                    new Rect(lookupLayer.RenderSize).Contains(card), $"selection overlay {card}");
            }
            foreach (bool upright in new[] { false, true })
            {
                Paper.ReflowEditor(vertical = upright, size);
                Paper.SelectOffsets(b, a);
                Page.UpdateLayout();
                var focus = Keyboard.FocusedElement;
                var pos = Paper.DocumentPosition;
                void Unchanged() => Require(Paper.DocumentPosition == pos && Paper.SelectedText == target &&
                    Keyboard.FocusedElement == focus && !queue.Dirty && Version == version && Paper.EditorText == text,
                    "lookup changed selection, focus, viewport or text");
                DelayLookup();
                Require(!lookupCard.IsVisible && !LookupKey(Key.B, ModifierKeys.None) && !lookupDelay.IsEnabled,
                    "typing during delay");
                DelayLookup();
                await Task.Delay(500);
                await Dispatcher.Yield(DispatcherPriority.ApplicationIdle);
                CheckPlacement();
                Require(!LookupKey(Key.B, ModifierKeys.None) && !lookupCard.IsVisible, "typing through tools");
                Require(LookupKey(Key.F10, ModifierKeys.Shift), "selection menu");
                string? copy = null;
                CopySelection(s => copy = s);
                Require(copy == target.Replace("\n", "\r\n") && !lookupCard.IsVisible, "local copy");
                Require(LookupKey(Key.F8, ModifierKeys.None) && LookupKey(Key.Escape, ModifierKeys.None),
                    "cancel keyboard lookup without clearing selection");
                Unchanged();
                await ReadSource(false);
                Require(excerpt is { Grouped: true, More: true, Before: "", After: "",
                    Text: "「雨がやんだら、\n青い扉を開けてね」" }, "compact lookup " + excerpt + Status.Text);
                CheckPlacement();
                Unchanged();
                var compact = excerpt;
                await ReadSource(true);
                Require(excerpt is { Before: "鐘が一度鳴った。", After: "振り向くと、そこに扉があった。" } &&
                    excerpt.Text == compact!.Text, "context lookup " + excerpt);
                CheckPlacement();
                Unchanged();
                await ReadSource(false);
                Require(excerpt == compact && LookupKey(Key.Escape, ModifierKeys.None) &&
                    !lookupCard.IsVisible, "dismiss lookup first");
                Unchanged();
                var pending = ReadSource(false);
                Paper.SelectOffsets(a, a);
                Paper.SelectOffsets(b, a);
                await pending;
                Require(excerpt == null, "late lookup after reselection");
                HideLookup();
            }
            try
            {
                await host.Call<Excerpt>(new { op = "lookup", chapter = ChapterIndex,
                    expected = version + 1, start = a, end = b, context = 0 });
                Require(false, "lookup accepted stale version");
            }
            catch (InvalidDataException e) when (e.Message.Contains("版本")) { }
        }
        finally
        {
            HideLookup();
            Paper.ReflowEditor(vertical = direction, size);
            Paper.RestorePosition(original);
        }
        Require(Paper.EditorText == text && !queue.Dirty && Version == version &&
            Paper.DocumentPosition == original, "lookup teardown");
    }
}
