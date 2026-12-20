using System;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows.Threading;

namespace Workshop.Desktop;

internal sealed partial class EditorPanel
{
    private sealed record Destination(string? ParagraphId, string? UnitId)
    {
        internal bool Matches(Paragraph part) =>
            (ParagraphId == null || part.Id == ParagraphId) && (UnitId == null || part.Unit == UnitId);
    }

    internal (int Chapter, string Paragraph, string Unit, string SelectedText, int Start, int Length) Anchor =>
        current == null ? (-1, "", "", "", 0, 0) :
        (page.Chapter, current.Id, current.Unit, TargetText.SelectedText, TargetText.SelectionStart, TargetText.SelectionLength);

    internal (string? Selected, int Version, int DraftVersion) SelectionBasis =>
        unit == null ? (null, 0, 0) : (unit.Selected, unit.Version, unit.DraftVersion);

    internal async Task<bool> GoToAsync(int chapter, string? paragraphId, string? unitId,
        int? start = null, int? length = null,string? expectedSelected = null,int? expectedVersion = null)
    {
        if (Busy || lifetime.IsCancellationRequested) return false;
        var next = catalog.Volumes.SelectMany(v => v.Chapters)
            .FirstOrDefault(c => c.Number == chapter && c.Paragraphs > 0);
        if (next == null) return false;
        moving = true;
        ++generation;
        try
        {
            if (!await PrepareCloseAsync() || lifetime.IsCancellationRequested) return false;
            HideContext();
            TargetText.IsReadOnly = true;
            ChapterTree.IsEnabled = ScopeRow.IsEnabled = false;
            SetWordActions();
            var previous = page;
            await LoadAsync(next, destination: new Destination(paragraphId, unitId));
            if (ReferenceEquals(previous, page) || lifetime.IsCancellationRequested) return false;
            if (expectedVersion != null && (unit.Version != expectedVersion || unit.Selected != expectedSelected))
            {
                TargetText.Select(0, 0);
                Notice.Text = "稿件已變更，請重新核對原段。";
                return false;
            }
            if (start.HasValue && !SelectRange(start.Value, length ?? 0))
            {
                TargetText.Select(0, 0);
                Notice.Text = "已回原段，原選取範圍無法對應，請重新框選。";
                return false;
            }
            TargetText.Focus();
            RestoreViewport(null);
            return true;
        }
        finally
        {
            moving = false;
            ScopeRow.IsEnabled = true;
            SetButtons();
        }
    }

    // Position files must never contain a passage, a search term or an unsaved draft.
    private sealed record Position(string ChapterId, string Paragraph, string Unit, string? Selected,
        int Version, int DraftVersion, int Start, int Length, double Offset, string? UndoCommand = null);

    private string PositionPath => Path.Combine(host.LibraryRoot, "desktop-positions", bookId + ".json");

    private Position? ReadPosition()
    {
        try
        {
            var path = PositionPath;
            if (new FileInfo(path) is { Exists: true, Length: <= 4096 })
                return JsonSerializer.Deserialize<Position>(File.ReadAllBytes(path), Reader);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException) { }
        return null;
    }

    private void WritePosition()
    {
        if (current == null || Dirty || composing || stale) return;
        var position = new Position(page.ChapterId, current.Id, unit.Id, unit.Selected, unit.Version, unit.DraftVersion,
            TargetText.SelectionStart, TargetText.SelectionLength, TargetText.VerticalOffset,
            HasMatchingUndo ? undoPoint!.Command : null);
        try
        {
            var path = PositionPath;
            Directory.CreateDirectory(Path.GetDirectoryName(path)!);
            File.WriteAllBytes(path + ".tmp", JsonSerializer.SerializeToUtf8Bytes(position, Reader));
            File.Move(path + ".tmp", path, true);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            Notice.Text += " 無法記錄閱讀位置。";
        }
    }

    private void RestorePosition(Position position)
    {
        if (position.Unit != unit.Id || position.Selected != unit.Selected || position.Version != unit.Version ||
            position.DraftVersion != unit.DraftVersion || !SelectRange(position.Start, position.Length))
        {
            Notice.Text = "稿件已變更，已回原段，請重新框選。";
            return;
        }
        // Store only the receipt ID. The core checks the book, source, paragraph and
        // current revision once more before restoring the previous text.
        if (unit.Selected != null && Guid.TryParseExact(position.UndoCommand, "N", out _))
            undoPoint = new UndoPoint(position.UndoCommand!, current.Id, unit.Selected, unit.Version, unit.DraftVersion);
        RestoreViewport(position.Offset);
    }

    private static bool ValidRange(string text, int start, int length)
    {
        if (start < 0 || length < 0 || start > text.Length - length) return false;
        var edges = StringInfo.ParseCombiningCharacters(text);
        bool Edge(int index) => index == text.Length || Array.BinarySearch(edges, index) >= 0;
        return Edge(start) && Edge(start + length);
    }

    private bool SelectRange(int start, int length)
    {
        if (!ValidRange(TargetText.Text, start, length)) return false;
        TargetText.Select(start, length);
        return TargetText.SelectionStart == start && TargetText.SelectionLength == length;
    }

    private void RestoreViewport(double? offset)
    {
        var paragraph = current.Id;
        var start = TargetText.SelectionStart;
        Dispatcher.InvokeAsync(() =>
        {
            if (lifetime.IsCancellationRequested || current.Id != paragraph || composing ||
                !TargetText.IsVisible || TargetText.SelectionStart != start) return;
            var box = TargetText.GetRectFromCharacterIndex(start);
            var height = TargetText.ViewportHeight;
            var y = TargetText.VerticalOffset + box.Top;
            var top = Math.Clamp(offset ?? TargetText.VerticalOffset, 0, TargetText.ExtentHeight);
            if (!box.IsEmpty && (y < top || y + box.Height > top + height))
                top = Math.Max(0, y - height * .35);
            TargetText.ScrollToVerticalOffset(top);
        }, DispatcherPriority.Loaded);
    }
}
