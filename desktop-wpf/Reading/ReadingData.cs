using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace Workshop.Desktop;

internal sealed record ReadingTarget(string Book, int Chapter, string Id, string Unit,
    int? Start = null, int Length = 0, string? Selected = null, int? Version = null);
internal sealed record ReaderChapter(int Id, string Title, int Total, string Volume, string ChapterId);
internal sealed record ReaderTerm(string Source, string Target, string Kind);
internal sealed record ReaderToc(string Title, ReaderChapter[] Chapters, ReaderTerm[] Terms, bool Draft,
    bool Bilingual, string? Revision);
internal sealed record ReaderLine(string Id, int Chapter, int Order, string Unit, int Version, int DraftVersion,
    string? Selected, string Status, string Reason, string Source, string? Target, JsonElement SourceNodes,
    JsonElement TargetNodes, int BlankLinesBefore, string Tag, bool Editable, bool Locked,
    bool JoinPrevious = false, bool JoinNext = false, bool CanSplitPrevious = false, bool CanSplitNext = false)
{
    internal bool LinkedBefore => JoinPrevious || CanSplitPrevious;
    internal bool LinkedAfter => JoinNext || CanSplitNext;
    internal string Label => Status switch
    {
        "partial" => "局部稿　·　尚未合成選稿",
        "fallback" => "原文　·　" + (string.IsNullOrWhiteSpace(Reason) ? "本段尚未譯出" : Reason),
        _ => ""
    };
    internal string Text(bool original) => original ? Source : Target ?? "";
}
internal sealed record ReaderArt(string? Anchor, string Placement, string Resource, string Alt);
internal sealed record ReaderPage(int Chapter, int Offset, int Total, ReaderLine[] Items, ReaderArt[] Illustrations,
    string? JoinsRevision = null, int? PreviousOffset = null);
internal sealed record SourceMatch(bool Available, bool Changed, string Reason, string Book, int Chapter,
    string Id, string Unit, int Version, string? Selected, string? Target);
internal sealed record MissingLine(int Chapter, string? Id);

internal sealed class ReadingData(CoreHost host, string id, bool edition, CancellationToken token)
{
    private readonly string route = $"/{(edition ? "editions" : "books")}/{id}/native-reader";
    internal static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };

    internal async Task<T> Get<T>(object request) where T : class =>
        (await host.CallAsync("POST", route, request, token)).Deserialize<T>(Json) ?? throw new JsonException();

    internal async Task<ReaderPage> Page(int chapter, int offset, string? anchor)
    {
        var query = new Dictionary<string,object> {
            ["action"]="page", ["chapter"]=chapter, ["offset"]=offset, ["limit"]=40
        };
        if (anchor != null) query["anchor"] = anchor;
        var result = await Get<ReaderPage>(query);
        if (result.Chapter != chapter || result.Offset < 0 || result.Total < 0 ||
            result.PreviousOffset is int previous && (previous < 0 || previous >= result.Offset) ||
            result.Items == null || result.Illustrations == null || result.Items.Length > 40 ||
            result.Items.Length + result.Offset > result.Total ||
            result.Total > 0 && result.Items.Length == 0 ||
            result.Items.Any(r => r.Chapter != chapter || string.IsNullOrWhiteSpace(r.Id)) ||
            anchor != null && !result.Items.Any(r => r.Id == anchor))
            throw new InvalidDataException("章段與閱讀位置不符，請重選章節。");
        return result;
    }

    // A page retains only validated book resources. Failed images leave a labelled placeholder.
    internal async Task<Dictionary<string,byte[]>> Pictures(ReaderPage page)
    {
        var bytes = new Dictionary<string,byte[]>(StringComparer.Ordinal);
        var resources = new HashSet<string>(page.Illustrations.Select(i => i.Resource), StringComparer.Ordinal);
        void Visit(JsonElement nodes)
        {
            if (nodes.ValueKind != JsonValueKind.Array) return;
            foreach (var node in nodes.EnumerateArray())
            {
                if (node.ValueKind != JsonValueKind.Object) continue;
                if (node.TryGetProperty("resource", out var src) && src.GetString() is {Length: >0} path)
                    resources.Add(path);
                if (node.TryGetProperty("children", out var nested)) Visit(nested);
            }
        }
        foreach (var line in page.Items) { Visit(line.SourceNodes); Visit(line.TargetNodes); }
        long budget = 48L * 1024 * 1024;
        foreach (var resource in resources)
        {
            token.ThrowIfCancellationRequested();
            if (budget <= 0) break;
            try
            {
                var reply = await host.CallAsync("POST", route, new { action = "image", resource }, token);
                var url = reply.GetProperty("data_url").GetString();
                if (url == null || !url.StartsWith("data:image/", StringComparison.Ordinal)) continue;
                int split = url.IndexOf(";base64,", StringComparison.Ordinal);
                if (split < 0 || (url.Length - split - 8) * 3L / 4 > budget + 2) continue;
                var image = Convert.FromBase64String(url[(split + 8)..]);
                if (image.Length > budget) continue;
                bytes[resource] = image;
                budget -= image.Length;
            }
            catch (Exception e) when (e is InvalidOperationException or FormatException or JsonException or KeyNotFoundException)
            { /* An unavailable picture must not hide the surrounding paragraphs. */ }
        }
        return bytes;
    }
}

internal sealed record ReadingMark(int Chapter, string ChapterId, string Id, int Order, bool Source,
    int Start, int Length, string? Selected, int Version, int DraftVersion)
{
    internal ReaderAnchor Anchor => new(Id, Source, Start, Length);
    public bool Matches(ReaderLine? row) => row != null && row.Id == Id && row.Selected == Selected &&
        row.Version == Version && row.DraftVersion == DraftVersion;
}

// The reader never serializes quotations, drafts or model credentials. A work,
// its editions, and the editor each have a separate cursor.
internal sealed class ReadingState
{
    public ReadingMark? Position { get; set; }
    public List<ReadingMark> Marks { get; set; } = [];
    public ReaderView View { get; set; } = ReaderView.Translation;
    public bool People { get; set; }
    public bool Terms { get; set; }
    public bool Vertical { get; set; }
    public double Size { get; set; } = 21;

    internal static ReadingState Read(string file)
    {
        if (!File.Exists(file)) return new();
        if (new FileInfo(file).Length > 4 * 1024 * 1024) throw new InvalidDataException();
        var data = JsonSerializer.Deserialize<ReadingState>(File.ReadAllBytes(file), ReadingData.Json);
        if (data == null || !Enum.IsDefined(data.View) || data.Marks == null ||
            data.Marks.Any(m => m == null || string.IsNullOrEmpty(m.Id))) throw new InvalidDataException();
        data.Size = Math.Clamp(data.Size, 16, 36);
        return data;
    }

    internal void Save(string file)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(file)!);
        var temp = file + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            using (var stream = new FileStream(temp, FileMode.CreateNew, FileAccess.Write))
                JsonSerializer.Serialize(stream, this, ReadingData.Json);
            File.Move(temp, file, true);
        }
        finally { if (File.Exists(temp)) File.Delete(temp); }
    }
}
