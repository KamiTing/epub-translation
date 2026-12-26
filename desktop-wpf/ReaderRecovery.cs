using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace Workshop.Desktop;

// A per-book write-ahead copy. It never acts as a selected translation.
// Submitted is a prefix of Edits: a lost reply must be reconciled by command
// id before restoring any later keystrokes. Do not replay a request on open.
internal sealed record ReaderRecovery(int Chapter, string Expected, string Command, string Operation,
    ReaderPatch[] Edits, string Text, ReaderPosition Position, int Submitted = 0)
{
    private sealed record Envelope(int Format, string Work, ReaderRecovery Pending);
    private const long MaxBytes = 32 * 1024 * 1024;
    private static readonly JsonSerializerOptions Options = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
        AllowDuplicateProperties = false
    };

    private static string Location(string statePath)
    {
        string file = Path.GetFileNameWithoutExtension(statePath);
        if (!file.StartsWith("work-", StringComparison.Ordinal) || !Guid.TryParseExact(file[5..], "N", out _))
            throw new IOException("未取得工作稿識別碼，無法安全保存。");
        var folder = Directory.CreateDirectory(Path.GetDirectoryName(statePath)!);
        var path = Path.ChangeExtension(statePath, ".reader-pending");
        if ((folder.Attributes & FileAttributes.ReparsePoint) != 0 ||
            File.Exists(path) && (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
            throw new IOException("暫存路徑是連結，無法安全讀寫。");
        return path;
    }

    private bool Valid() => Chapter >= 0 && !string.IsNullOrWhiteSpace(Expected) &&
        Command != null && (Command.Length == 0 || Guid.TryParseExact(Command, "N", out _)) &&
        Operation is "commit" or "undo" or "redo" && Text != null && Position != null &&
        double.IsFinite(Position.Relative) && Edits != null && Submitted >= 0 && Submitted <= Edits.Length &&
        (Command.Length != 0 || Submitted == 0) &&
        Edits.All(p => p != null && p.Start >= 0 && p.End >= p.Start &&
            p.Old != null && p.Replacement != null && p.Old.Length == p.End - p.Start);

    internal static ReaderRecovery? Read(string statePath)
    {
        try
        {
            string path = Location(statePath);
            if (!File.Exists(path)) return null;
            using var stream = File.OpenRead(path);
            if (stream.Length <= MaxBytes &&
                JsonSerializer.Deserialize<Envelope>(stream, Options) is { Format: 1, Pending: { } value } envelope &&
                envelope.Work == Path.GetFileNameWithoutExtension(statePath) && value.Valid()) return value;
            throw new IOException("暫存與這本書或本版程式不符，原檔已保留。");
        }
        catch (Exception e) when (e is JsonException or UnauthorizedAccessException)
        {
            throw new IOException("無法核對閱讀器暫存，原檔已保留。", e);
        }
    }

    internal void Save(string statePath)
    {
        try
        {
            string path = Location(statePath);
            if (!Valid()) throw new IOException("無法核對這次修改，請先保留手稿。");
            // One writer owns the library. Do not overwrite a newer format,
            // another book's recovery file, or a different pending chapter.
            if (Read(statePath) is { } previous && previous.Chapter != Chapter)
                throw new IOException("另有未確認的章節，請先處理先前的暫存。");
            string temp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                using (var stream = new FileStream(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                {
                    JsonSerializer.Serialize(stream, new Envelope(1, Path.GetFileNameWithoutExtension(statePath), this), Options);
                    if (stream.Length > MaxBytes) throw new IOException("修改內容超出暫存上限，請先另存手稿。");
                    stream.Flush(true);
                }
                File.Move(temp, path, true);
            }
            finally { if (File.Exists(temp)) File.Delete(temp); }
        }
        catch (Exception e) when (e is JsonException or UnauthorizedAccessException)
        {
            throw new IOException("暫存寫入失敗，請先保留手稿。", e);
        }
    }

    internal static void Clear(string statePath)
    {
        try
        {
            if (Read(statePath) != null) File.Delete(Location(statePath));
        }
        catch (UnauthorizedAccessException e) { throw new IOException("暫存尚未清除，請核對工作稿。", e); }
    }
}
