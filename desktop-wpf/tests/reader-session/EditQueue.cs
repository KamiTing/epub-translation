using System;
using System.Collections.Generic;
using System.IO;
using System.Threading.Tasks;
using System.Windows.Threading;

namespace Workshop.Desktop;

// Only the UI dispatcher mutates the queue. Submitted values are immutable,
// including the prefix of a typing group that may still grow during an await.
internal sealed class EditQueue
{
    private readonly Func<object,Task<Receipt?>> send;
    private readonly DispatcherTimer pause = new() { Interval = TimeSpan.FromMilliseconds(550) };
    private readonly List<Change> edits = [];
    private Change? staged;
    private bool typing;
    private Task? pump;
    internal event Action? Updated;
    internal int Chapter { get; private set; }
    internal int Version { get; private set; }
    internal bool CanUndo { get; private set; }
    internal bool CanRedo { get; private set; }
    internal bool Dirty => edits.Count != 0;
    internal bool Unknown { get; private set; }
    internal string? Error { get; private set; }
    internal bool Recovery { get; private set; }
    internal bool NeedPage { get; private set; }
    internal Change First => edits[0];
    internal Change? LastStaged => staged;

    internal EditQueue(Func<object,Task<Receipt?>> send)
    {
        this.send = send;
        pause.Tick += (_, _) => Seal();
    }

    internal void Load(Snapshot page)
    {
        if (Dirty) throw new InvalidOperationException("輸入尚未處理。");
        Chapter = page.Chapter;
        Version = page.Version;
        CanUndo = page.CanUndo;
        CanRedo = page.CanRedo;
        Recovery = page.Pending.Length > 0;
        Error = null;
        Unknown = NeedPage = false;
        staged = null;
        if (Recovery)
        {
            edits.Add(staged = page.Pending[0]);
            Error = First.Expected == Version
                ? "發現上次未完成的修改。可接回暫存，或保留現稿。"
                : "這份暫存來自較舊的版本。請先另存文字，避免覆蓋新稿。";
        }
        Updated?.Invoke();
    }

    internal void Edited(ReaderEdit edit)
    {
        pause.Stop();
        bool join = typing && edit.Kind == "typing" && edit.Start == edit.End &&
            edits[^1].After?.Active == edit.Start && edit.Before.Active == edit.Start &&
            edit.Before.Anchor == edit.Start && edits[^1].Edits.Length < 100;
        var patch = new Patch(edit.Start, edit.End, edit.Old, edit.Replacement);
        if (join)
        {
            var tail = edits[^1];
            edits[^1] = tail with { Edits = [..tail.Edits, patch], After = SavedPosition.From(edit.After) };
        }
        else
            edits.Add(new(Guid.NewGuid().ToString("N"), Version + edits.Count, "edit", null,
                SavedPosition.From(edit.Before), SavedPosition.From(edit.After), [patch]));
        typing = edit.Kind == "typing" && edit.Start == edit.End && Error == null;
        if (typing) pause.Start();
        Updated?.Invoke();
        Start();
    }

    internal void Moved(ReaderPosition pos)
    {
        if (typing && (edits[^1].After?.Active != pos.Active || pos.Active != pos.Anchor)) Seal();
    }

    internal void Pause() => Seal();

    internal async Task Jump(string kind, int? target, ReaderPosition position)
    {
        if (Dirty || NeedPage) throw new InvalidOperationException("請先完成上次修改。");
        edits.Add(new(Guid.NewGuid().ToString("N"), Version, kind, target, SavedPosition.From(position), null, []));
        Updated?.Invoke();
        await Flush();
    }

    private void Seal()
    {
        pause.Stop();
        typing = false;
        Start();
    }

    private void Start()
    {
        if (Dirty && Error == null && pump is not { IsCompleted: false }) pump = Drain();
    }

    internal async Task Flush()
    {
        Seal();
        if (pump != null) await pump;
    }

    private async Task Drain()
    {
        while (Dirty && Error == null)
        {
            var item = First;
            if (staged != item)
            {
                try
                {
                    await send(new { op = "stage", chapter = Chapter, change = item });
                    staged = item;
                }
                catch (Exception ex)
                {
                    Error = "無法暫存，輸入仍保留在視窗。 " + ex.Message;
                    Updated?.Invoke();
                    return;
                }
                continue;
            }
            if (typing && edits.Count == 1) return;
            try
            {
                var result = await send(new { op = "commit", chapter = Chapter, change = item });
                Accept(result);
            }
            catch (Exception ex)
            {
                // A failed write response can also mean a lost acknowledgement.
                // Do not resubmit even when the transport reconnects.
                await CheckReceipt(ex is InvalidDataException ? ex.Message : null);
                if (Error != null) return;
            }
        }
    }

    private void Accept(Receipt? result)
    {
        if (result == null || result.Chapter != Chapter || result.Command != First.Command ||
            result.Version != First.Expected + 1 || result.Kind != First.Kind)
            throw new InvalidDataException("存檔回執不符。");
        Version = result.Version;
        CanUndo = result.CanUndo;
        CanRedo = result.CanRedo;
        NeedPage = Recovery || result.Kind != "edit";
        edits.RemoveAt(0);
        staged = null;
        Unknown = Recovery = false;
        Error = null;
        Updated?.Invoke();
    }

    private async Task CheckReceipt(string? reason = null)
    {
        try
        {
            var found = await send(new { op = "receipt", chapter = Chapter, command = First.Command });
            if (found != null) { Accept(found); return; }
            Unknown = false;
            Error = (reason ?? "這次修改還沒存入副本。") + " 已保留輸入，可重試或另存文字。";
        }
        catch
        {
            Unknown = true;
            Error = "還無法確認這次是否儲存成功。查詢結果不會重複寫入。";
        }
        Updated?.Invoke();
    }

    internal async Task Resolve()
    {
        if (!Dirty || Error == null) return;
        if (Unknown) await CheckReceipt();
        else Error = null;
        if (Error == null) await Flush();
    }

    internal void Discarded()
    {
        if (!Dirty || Unknown) throw new InvalidOperationException("請先查詢存檔結果。");
        edits.Clear();
        pause.Stop();
        typing = false;
        Error = null;
        NeedPage = true;
    }
}
