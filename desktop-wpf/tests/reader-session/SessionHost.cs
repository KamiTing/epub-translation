using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;

namespace Workshop.Desktop;

internal record SavedPosition(int Anchor, int Active, int Reading, double Relative = 0)
{
    internal ReaderPosition Position => new(Anchor, Active, Reading, Relative);
    internal static SavedPosition From(ReaderPosition pos) => new(pos.Anchor, pos.Active, pos.ReadingOffset, pos.Relative);
}
internal record Chapter(int Index, string Title);
internal record Book(string Title, Chapter[] Chapters, Snapshot Page, bool Vertical, int Size);
internal record Patch(int Start, int End, string Old, string Replacement);
internal record Change(string Command, int Expected, string Kind, int? Target, SavedPosition Before,
    SavedPosition? After, Patch[] Edits);
internal record Snapshot(int Chapter, int Version, string Text, ReaderProtection[] Protections,
    bool CanUndo, bool CanRedo, SavedPosition Position, Dictionary<string,int> Marks, Change[] Pending);
internal record Receipt(int Chapter, int Version, string? Command, string Kind, int? Target,
    bool CanUndo, bool CanRedo, double Created, int TextVersion, int LayoutVersion,
    string? Actor = null, string? Offer = null);
internal record Source(string Text, string Protection);
internal record Row(int Start, int End, string Text, Source[] Sources, string Precision);
internal record Hit(int Start, int End, string Text);

internal sealed class SessionHost : IDisposable
{
    private readonly string path;
    private readonly bool prepared;
    private readonly FileStream lease;
    private Process? engine;
    internal Process? ActiveCore => engine;
    private string? owner;
    private readonly SemaphoreSlim serial = new(1,1);
    private static readonly JsonSerializerOptions Options = new(JsonSerializerDefaults.Web);
    internal SessionHost(string path)
    {
        this.path = Path.GetFullPath(path);
        prepared = Directory.Exists(this.path);
        Directory.CreateDirectory(Path.GetDirectoryName(this.path)!);
        try
        {
            lease = new FileStream(this.path + ".lock", FileMode.OpenOrCreate,
                FileAccess.ReadWrite, FileShare.None, 1, FileOptions.DeleteOnClose);
        }
        catch (IOException ex)
        {
            throw new IOException("這份試讀本正在使用中，請回到已開啟的閱讀器。", ex);
        }
    }

    private Process Launch()
    {
        if ((prepared || owner != null) && (!File.Exists(Path.Combine(path, "book.json")) ||
            !File.Exists(Path.Combine(path, "reader.sqlite"))))
            throw new IOException("找不到原試讀副本，請確認原目錄和檔案。");
        string root = AppContext.BaseDirectory;
        var exe = File.ReadAllText(Path.Combine(root, "python.path")).Trim();
        var script = Path.Combine(root, "engine", "experiments", "reader", "reader_session.py");
        if (!Path.IsPathFullyQualified(exe) || !File.Exists(exe) || !File.Exists(script))
            throw new FileNotFoundException("找不到試讀器核心或本機 Python 環境，請重新建置。");
        var utf8 = new UTF8Encoding(false, true);
        var info = new ProcessStartInfo(exe)
        {
            UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = root,
            RedirectStandardInput = true, StandardInputEncoding = utf8,
            RedirectStandardOutput = true, StandardOutputEncoding = utf8,
            ArgumentList = { "-I", "-B", "-X", "utf8", "-u", script, path }
        };
        return Process.Start(info) ?? throw new IOException("無法啟動試讀器核心。");
    }

    internal async Task<T> Call<T>(object args)
    {
        await serial.WaitAsync().ConfigureAwait(false);
        try
        {
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(35));
            try
            {
                if (engine?.HasExited == true) Stop();
                var p = engine ??= Launch();
                var request = JsonSerializer.SerializeToNode(args, Options)!.AsObject();
                if (owner != null) request["owner"] = owner;
                var line = request.ToJsonString(Options);
                await p.StandardInput.WriteLineAsync(line.AsMemory(), timeout.Token).ConfigureAwait(false);
                var msg = await p.StandardOutput.ReadLineAsync(timeout.Token).ConfigureAwait(false)
                    ?? throw new EndOfStreamException("儲存服務中斷。");
                using var doc = JsonDocument.Parse(msg);
                var reply = doc.RootElement;
                if (!reply.GetProperty("ok").GetBoolean())
                    throw new InvalidDataException(reply.GetProperty("error").GetString());
                var data = reply.GetProperty("data");
                if (request["op"]!.GetValue<string>() == "start")
                    owner = data.GetProperty("book").GetString();
                return data.Deserialize<T>(Options)!;
            }
            catch (InvalidDataException) { throw; }
            catch
            {
                // Never reconnect and resend a mutation. The caller can query only its receipt.
                Stop();
                throw;
            }
        }
        finally { serial.Release(); }
    }

    private void Stop()
    {
        if (engine is not Process p) return;
        engine = null;
        using (p)
        {
            try { p.StandardInput.Close(); } catch (IOException) { }
            try { if (!p.WaitForExit(1500)) { p.Kill(); p.WaitForExit(1500); } }
            catch (InvalidOperationException) { }
        }
    }

    public void Dispose()
    {
        try { Stop(); }
        finally { lease.Dispose(); serial.Dispose(); }
    }
}
