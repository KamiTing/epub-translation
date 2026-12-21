using System;
using System.Collections.Generic;
using System.IO;
using System.Windows.Input;
using System.Windows.Threading;
using System.Threading.Tasks;

namespace Workshop.Desktop;

// These helpers exist only in ReaderTrial. Simulating the native input buffer
// tests commit/cancel behaviour, not the OS candidate list or its placement.
internal sealed partial class ReaderSurface
{
    internal async Task CheckBuffer(string value, bool finish)
    {
        var target = input ?? throw new InvalidOperationException("缺少原生組字緩衝");
        var context = new TextComposition(InputManager.Current, target, "", TextCompositionAutoComplete.Off);
        var args = new TextCompositionEventArgs(Keyboard.PrimaryDevice, context);
        if (finish) FinishComposition(target, args);
        else PreviewComposition(target, args);
        target.Text = value;
        target.CaretIndex = value.Length;
        await Dispatcher.Yield(DispatcherPriority.ApplicationIdle);
    }
}

internal partial class TrialWindow
{
    internal async Task CheckInput(string folder)
    {
        var edits = new List<ReaderEdit>();
        Paper.Edited += edits.Add;
        string original = Paper.EditorText;
        Require(Paper.EditCaret < 0 && Paper.EditKey(Key.Space, ModifierKeys.None)
            && !Paper.AtStart && Paper.EditorText == original, "開啟時空白鍵誤改正文");
        Paper.ScrollToEdge(false);
        Paper.SelectOffsets(4, 0);
        string? copied = null;
        Paper.EditKey(Key.C, ModifierKeys.Control, s => copied = s);
        Require(copied == "渡船離岸" && Paper.SelectedText == copied && !Paper.CanUndoEdit
            && edits.Count == 0 && Paper.EditorText == original, "複製不應變更原文或復原紀錄");
        await Paper.CheckBuffer("ㄌㄧ", false);
        Require(Paper.IsComposing && Paper.EditorText == original && !Paper.EditKey(Key.Enter, ModifierKeys.None)
            && !Paper.EditKey(Key.Escape, ModifierKeys.None) && edits.Count == 0, "未完成選字卻送出");
        await Paper.CheckBuffer("", true);
        Require(!Paper.IsComposing && Paper.SelectedText == copied && Paper.EditCaret == 0
            && Paper.EditorText == original && edits.Count == 0, "取消組字卻失去原本的反向選取");
        await Paper.CheckBuffer("ㄌㄧ", false);
        await Paper.CheckBuffer("離開碼頭", true);
        Require(!Paper.IsComposing && edits.Count == 1 && Paper.EditorText == "離開碼頭" + original[4..],
            "確認選字應只送出一次");
        Paper.EditKey(Key.Z, ModifierKeys.Control);
        Require(Paper.EditorText == original && Paper.SelectedText == copied, "組字復原失去選文");
        File.WriteAllText(Path.Combine(folder, "input.txt"), "Navigation, copy, simulated composition cancel, commit and undo passed.");
    }
}
