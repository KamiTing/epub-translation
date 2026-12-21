using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Automation.Peers;
using System.Windows.Automation.Provider;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

namespace Workshop.Desktop;

// In-process checks of the compiled WPF sample. Only --check writes these
// synthetic events. Normal reading doesn't log keystrokes, text or timing.
internal partial class TrialWindow
{
    private static void Require(bool ok, string reason)
    {
        if (!ok) throw new InvalidOperationException(reason);
    }

    private static async Task Click(Button button)
    {
        var peer = UIElementAutomationPeer.CreatePeerForElement(button)!;
        ((IInvokeProvider)peer.GetPattern(PatternInterface.Invoke)!).Invoke();
        await Dispatcher.Yield(DispatcherPriority.ApplicationIdle);
    }

    private void CapturePage(string path)
    {
        Page.UpdateLayout();
        var image = new RenderTargetBitmap((int)Page.ActualWidth, (int)Page.ActualHeight, 96, 96, PixelFormats.Pbgra32);
        image.Render(Page);
        var png = new PngBitmapEncoder();
        png.Frames.Add(BitmapFrame.Create(image));
        using var output = File.Open(path, FileMode.CreateNew);
        png.Save(output);
    }

    internal async Task Check(string folder)
    {
        var events = new List<object>();
        string scenario = "harbour";
        var baseline = Paper.EditorText;
        Paper.Edited += edit => events.Add(new { scenario, edit, after = Paper.EditorText });
        var provider = (ITextProvider)UIElementAutomationPeer.CreatePeerForElement(Paper)!
            .GetPattern(PatternInterface.Text)!;
        var seam = baseline.IndexOf("霧的另一頭", StringComparison.Ordinal);
        Require(seam > 0 && baseline[seam - 1] == '\n', "找不到樣稿的接縫");
        void CheckHit()
        {
            Page.UpdateLayout();
            var range = provider.DocumentRange.FindText("霧的另一頭", false, false)!;
            var bounds = range.GetBoundingRectangles();
            Require(bounds.Length >= 4, "看不到樣稿接縫");
            var point = Paper.PointFromScreen(new Point(bounds[0] + bounds[2] * (vertical ? .5 : .03),
                bounds[1] + bounds[3] * (vertical ? .03 : .5)));
            Require(Paper.HitOffset(point) == seam, "首字命中位置不符");
            var caret = Paper.CaretBounds;
            Require(!caret.IsEmpty && Paper.EditCaret == seam && caret.IntersectsWith(new Rect(Paper.RenderSize))
                && Paper.HitOffset(new Point(caret.Left+.5, caret.Top+.5)) == seam, "游標偏移");
        }
        Paper.SelectOffsets(seam, seam);
        CheckHit();
        CapturePage(Path.Combine(folder, "horizontal.png"));
        Paper.EditKey(Key.Back, ModifierKeys.None);
        Require(Paper.EditorText == baseline.Remove(seam - 1, 1) && Paper.EditCaret == seam - 1, "合段變更了正文");
        await Click(Undo);
        Require(Paper.EditorText == baseline && Paper.EditCaret == seam, "復原後位置不同");
        await Click(Vertical);
        await Click(Larger);
        Require(vertical && size == 25, "直排或放大未生效");
        CheckHit();
        Paper.SelectOffsets(seam-1, seam-1);
        Paper.EditKey(Key.Delete, ModifierKeys.None);
        Require(Paper.EditorText == baseline.Remove(seam-1, 1), "直排合段範圍錯誤");
        Paper.EditKey(Key.Enter, ModifierKeys.None);
        Require(Paper.EditorText == baseline, "拆回後不一致");
        Paper.EditKey(Key.Enter, ModifierKeys.Shift);
        Require(Paper.EditorText == baseline.Insert(seam, "\u2028"), "段內換行和換段混用");
        Paper.EditKey(Key.Z, ModifierKeys.Control);
        CheckHit();
        provider.DocumentRange.FindText("老人舉起提燈。", false, false)!.Select();
        CapturePage(Path.Combine(folder, "vertical.png"));
        await Click(Horizontal);
        Require(!vertical && Paper.SelectedText == "老人舉起提燈。", "換方向後遺失選文");
        int count = events.Count;
        Paper.ScrollToEdge(true);
        Require(events.Count == count && Paper.EditorText == baseline && Paper.EditCaret == -1, "捲動誤改或保留隱藏游標");
        Paper.ScrollToEdge(false);
        scenario = "three";
        Paper.SetEditableText("甲乙\n丙丁\n戊己", false, size);
        Paper.SelectOffsets(7, 1);
        Require(Paper.SelectedText == "乙\n丙丁\n戊", "逆向選取偏移");
        Paper.InsertText("新句\r\n下句");
        Require(Paper.EditorText == "甲新句\n下句己", "跨段改寫錯誤");
        Paper.EditKey(Key.Z, ModifierKeys.Control);
        Require(Paper.SelectedText == "乙\n丙丁\n戊" && Paper.EditCaret == 1, "一次復原沒有回到原選文");
        await Click(Redo);
        Require(Paper.EditorText == "甲新句\n下句己", "重做錯誤");
        scenario = "repeat";
        var rows = Enumerable.Repeat("𠀀e\u0301晴", 42).ToArray();
        Paper.SetEditableText(string.Join('\n', rows), false, size);
        int start = (rows[0].Length + 1) * 39 + 4;
        Paper.SelectOffsets(start, start + 4);
        Require(Paper.SelectedText == "晴\n𠀀", "補充字元或跨段位置錯誤");
        Paper.InsertText("雨");
        Require(Paper.EditorText == string.Join('\n', rows).Remove(start, 4).Insert(start, "雨"), "同字句替換錯位");
        scenario = "combined";
        Paper.SetEditableText("A👩🔧雨", false, size);
        Paper.SelectOffsets(1, 1);
        Paper.InsertText("\u030a");
        Paper.SelectOffsets(4, 4);
        Paper.InsertText("\u200d");
        Require(Paper.EditCaret == 7 && Paper.EditorText == "A\u030a👩‍🔧雨", "游標切開合成字");
        Paper.EditKey(Key.Z, ModifierKeys.Control);
        Require(Paper.EditorText == "A\u030a👩🔧雨" && Paper.EditCaret == 4, "合成字復原錯位");
        // The old page path must never acquire the sample editor's input state.
        Paper.SetPage([new("test", "原文", "唯讀", default, default)], new Dictionary<string, byte[]>(),
            ReaderView.Translation, false, 23, [], []);
        Require(!Paper.CanUndoEdit && !Paper.EditKey(Key.Back, ModifierKeys.None)
            && provider.DocumentRange.GetText(-1) == "唯讀"
            && Equals(provider.DocumentRange.GetAttributeValue(TextPatternIdentifiers.IsReadOnlyAttribute.Id), true),
            "原有唯讀路徑被試作影響");
        File.WriteAllText(Path.Combine(folder, "edits.json"), JsonSerializer.Serialize(new { baseline, events }));
    }
}
