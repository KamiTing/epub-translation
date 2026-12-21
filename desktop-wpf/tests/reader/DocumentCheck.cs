// Headless STA check. Build ReaderTrial.csproj -c DocumentCheck
// -p:DefineConstants=DOCUMENT_CHECK -p:StartupObject=Workshop.Desktop.DocumentCheck
// and run the produced DLL with dotnet. Never creates a window or opens a book.
#if DOCUMENT_CHECK
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Windows;
using System.Windows.Input;
using System.Windows.Threading;
using System.Threading.Tasks;

namespace Workshop.Desktop;

internal static class DocumentCheck
{
    [STAThread]
    public static int Main()
    {
        int status = 1;
        var dispatcher = Dispatcher.CurrentDispatcher;
        dispatcher.InvokeAsync(async () =>
        {
            try
            {
                var surface = new ReaderSurface();
                await surface.CheckDocument();
                status = 0;
            }
            catch (Exception error) { Console.Error.WriteLine(error); }
            finally { dispatcher.InvokeShutdown(); }
        });
        Dispatcher.Run();
        return status;
    }
}

internal sealed partial class ReaderSurface
{
    internal async Task CheckDocument()
    {
        static void Require(bool ok, string reason)
        {
            if (!ok) throw new InvalidOperationException(reason);
        }

        var edits = new List<ReaderEdit>();
        var history = new List<bool>();
        var rejections = new List<string>();
        Edited += edits.Add;
        HistoryRequested += history.Add;
        EditRejected += rejections.Add;
        var viewport = new Size(700, 450);
        const string sample = "𠀀e\u0301晴";
        var chapter = string.Join('\n', Enumerable.Repeat(sample, 4096));
        SetEditableDocument(chapter, false, 21, []);
        Measure(viewport);
        Arrange(new Rect(viewport));
        UpdateLayout();
        Require(EditCaret == -1 && !AtEnd && AtStart, "初次閱讀位置");
        int seam = (sample.Length + 1) * 39 + 4;
        var suffix = bands[^1];
        var first = bands[0];
        SelectOffsets(seam + 4, seam);
        var before = DocumentPosition;
        Require(SelectedText == "晴\n𠀀" && SelectionVisible && !AtStart, "跨第 40、41 段反向選取");
        PasteText("新句\r\n下句");
        var after = DocumentPosition;
        var changed = chapter.Remove(seam, 4).Insert(seam, "新句\n下句");
        Require(EditorText == changed && edits is [{ Kind: "paste", Old: "晴\n𠀀" } edit] &&
            edit.Start == seam && edit.End == seam + 4 && edit.Before == before && edit.After == after &&
            edit.Before.Active == seam && edit.Before.Anchor == seam + 4, "跨段貼上或位置交付");
        EditKey(Key.Z, ModifierKeys.Control);
        Require(history is [true] && !CanUndoEdit && !CanRedoEdit && EditorText == changed, "本機保留復原紀錄");
        SetEditableDocument(chapter, false, 21, [], before);
        Require(DocumentPosition == before && SelectedText == "晴\n𠀀", "反向選取或捲動復原");
        var reopened = new ReaderSurface();
        reopened.SetEditableDocument(chapter, false, 21, [], before);
        reopened.Measure(viewport);
        reopened.Arrange(new Rect(viewport));
        reopened.UpdateLayout();
        Require(reopened.DocumentPosition == before && reopened.SelectedText == "晴\n𠀀" &&
            reopened.SelectionVisible, "首度顯示前載入的閱讀位置");
        EditKey(Key.Y, ModifierKeys.Control);
        SetEditableDocument(changed, false, 21, [], after);
        Require(DocumentPosition == after && history is [true, false] && edits.Count == 1, "重做位置或重複提交");
        var timer = Stopwatch.StartNew();
        for (int i = 0; i < 100; i++) InsertText("字");
        timer.Stop();
        Require(edits.Skip(1).All(e => e.Kind == "typing") && undo.Count == 0 && redo.Count == 0 &&
            ReferenceEquals(bands[0], first) && ReferenceEquals(bands[^1], suffix) &&
            bands[^1].End == EditorText.Length, "未沿用原有段落或保留整章歷史");
        Console.WriteLine($"4096 paragraphs, 100 edits in {timer.ElapsedMilliseconds} ms, prefix/suffix bands retained");
        EditKey(Key.Enter, ModifierKeys.None);
        EditKey(Key.Enter, ModifierKeys.Shift);
        EditKey(Key.Back, ModifierKeys.None);
        Require(edits[^3].Kind == "paragraph" && edits[^2].Kind == "line" && edits[^1].Kind == "delete" &&
            edits[^1].Old == "\u2028", "編輯種類");
        ReflowEditor(true, 24);
        SelectOffsets(EditorText.Length, EditorText.Length - sample.Length);
        Require(SelectedText == sample && SelectionVisible && CaretBounds.IntersectsWith(new Rect(RenderSize)), "直排末段");
        var last = DocumentPosition;
        ScrollToEdge(false);
        Require(EditCaret == -1, "捲離後保留隱藏游標");
        RestorePosition(last);
        Require(DocumentPosition == last && SelectedText == sample, "書籤位置");

        const string guarded = "頭霧尾\n鎖\n圖\uFFFC位";
        SetEditableDocument(guarded, false, 21, [new(1, 2, Kind: "注音"), new(4, 5, true)]);
        int count = edits.Count;
        foreach (var (a, b, value) in new[] { (1, 2, "改"), (2, 2, "\u030A"), (1, 1, "\u200D"),
            (4, 4, "字"), (5, 5, "字"), (1, 9, "字"), (7, 8, ""), (7, 7, "字"), (8, 8, "字"),
            (0, 0, "\uFFFC"), (0, 0, "\u2029"), (0, 0, "\uD800") })
        {
            SelectOffsets(a, b);
            int prior = rejections.Count;
            PasteText(value);
            Require(EditorText == guarded && edits.Count == count && RejectedInput == value &&
                EditCaret == b && rejections.Count == prior + 1, $"保護邊界 {a}/{b}");
        }
        SelectOffsets(0, 1);
        InsertText("長頭");
        SelectOffsets(2, 3);
        EditKey(Key.Delete, ModifierKeys.None);
        Require(EditorText == "長" + guarded && edits.Count == count + 1 && edits[^1].Kind == "replace",
            "改動後保護範圍偏移");

        SetEditableDocument(chapter, false, 21, [], before);
        count = edits.Count;
        await CheckBuffer("ㄌㄧ", false);
        Require(IsComposing && DocumentPosition == before && EditorText == chapter &&
            !EditKey(Key.Z, ModifierKeys.Control) && edits.Count == count, "組字中誤存");
        await CheckBuffer("", true);
        Require(!IsComposing && DocumentPosition == before && SelectedText == "晴\n𠀀" &&
            edits.Count == count, "取消組字未還原");
        await CheckBuffer("ㄌㄧ", false);
        await CheckBuffer("離", true);
        Require(!IsComposing && EditorText == chapter.Remove(seam, 4).Insert(seam, "離") &&
            edits.Count == count + 1 && edits[^1].Before == before && edits[^1].Kind == "replace", "組字重複提交");

        // A full layout is the reference for each localized split, merge or reflow.
        var random = new Random(314159);
        var reference = new ReaderSurface();
        reference.Measure(viewport);
        reference.Arrange(new Rect(viewport));
        string expected = "甲乙\n丙丁\n戊己";
        string[] tokens = ["", "字", "𠀀", "\n", "\n\n", "\u2028", "e\u0301", "新句\n下句", "甲乙丙丁"];
        foreach (bool direction in new[] { false, true })
        {
            SetEditableDocument(expected, direction, 22, []);
            for (int i = 0; i < 160; i++)
            {
                int a = random.Next(expected.Length + 1);
                SelectOffsets(a, random.Next(3) == 0 ? a + random.Next(-2, 3) : a);
                int low = EditStart, high = EditEnd;
                string value = tokens[random.Next(tokens.Length)];
                expected = expected.Remove(low, high - low).Insert(low, value);
                PasteText(value);
                reference.SetEditableText(expected, direction, 22);
                reference.Measure(viewport);
                reference.Arrange(new Rect(viewport));
                reference.UpdateLayout();
                Require(EditorText == expected && reference.bands.Count == bands.Count &&
                    reference.bands.Zip(bands).All(pair => pair.First.Start == pair.Second.Start &&
                    pair.First.End == pair.Second.End && Math.Abs(pair.First.Top - pair.Second.Top) < .001),
                    $"局部重排與全章排版不一致 {direction}/{i}");
            }
        }
        SetEditableText("甲乙", false, 20);
        SelectOffsets(1, 1);
        InsertText("丙");
        EditKey(Key.Z, ModifierKeys.Control);
        Require(EditorText == "甲乙" && CanRedoEdit && history.Count == 2, "R01 復原路徑");
        SetPage([new("test", "", "唯讀", default, default)], new Dictionary<string, byte[]>(),
            ReaderView.Translation, false, 20, [], []);
        Require(!CanUndoEdit && !CanRedoEdit && !EditKey(Key.Back, ModifierKeys.None) && EditorText == "唯讀",
            "唯讀路徑");
        Console.WriteLine("Document checks passed.");
    }
}
#endif
