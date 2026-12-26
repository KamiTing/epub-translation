using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;

namespace Workshop.Desktop;

// The core owns the rules and the stable group identifiers. A dialog only
// replaces these three choices, never the source or any manual exclusions.
internal sealed record CleanupPlan(CleanupPlan.Profile Info, bool Extras, bool Spacing, string[] Kept)
{
    internal sealed record Item(int Node, int? Line, string Text);
    internal sealed record Group(string Id, string Label, string Document, string Path, Item[] Items, Item[] Context)
    {
        internal string Location => Items[0].Line is int line
            ? Items.Length > 1 ? $"第 {line}–{Items[^1].Line} 行" : $"第 {line} 行"
            : Path;
    }
    internal sealed record Sample(string Path, int Node, int? Line, string Before, string After)
    {
        internal string Location => Line is int line ? $"第 {line} 行" : $"{Path} · 節點 {Node}";
    }
    internal sealed record Profile(Group[] Groups, Sample[] Samples, int Padding, int Spacers, int Limited,
        bool Dense, bool Indent);
    private static readonly JsonSerializerOptions Options = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
    private string[] HiddenDocuments { get; init; } = [];
    private Dictionary<string, int[]> HiddenParagraphs { get; init; } = [];
    internal bool HasSpacing => Info.Padding > 0 || Info.Spacers > 0;
    internal bool HasChanges => HasSpacing || Info.Groups.Length > 0;
    internal bool Excluded(Group group) => Extras && !Kept.Contains(group.Id);
    internal bool Hidden(Group group, Item item) => HiddenDocuments.Contains(group.Document)
        || HiddenParagraphs.TryGetValue(group.Document, out var nodes) && nodes.Contains(item.Node);

    internal static CleanupPlan Read(JsonElement detail)
    {
        var scan = detail.GetProperty("scan");
        if (!scan.TryGetProperty("formatter", out var formatter))
            throw new InvalidOperationException("這份舊稿沒有清理對照紀錄。原稿保持不變。");
        var info = formatter.Deserialize<Profile>(Options) ?? throw new JsonException();
        var settings = detail.GetProperty("settings");
        return new(info, settings.GetProperty("clean_extras").GetBoolean(), settings.GetProperty("clean_spacing").GetBoolean(),
            settings.GetProperty("keep_groups").Deserialize<string[]>() ?? throw new JsonException())
        {
            HiddenDocuments = settings.GetProperty("hidden_documents").Deserialize<string[]>() ?? [],
            HiddenParagraphs = settings.GetProperty("hidden_paragraphs").Deserialize<Dictionary<string, int[]>>() ?? []
        };
    }

    internal string Summary
    {
        get
        {
            int count = Info.Groups.Count(Excluded);
            var parts = new List<string>();
            if (Info.Groups.Length > 0) parts.Add($"自動排除 {count} 組 · 保留 {Info.Groups.Length - count} 組");
            if (HasSpacing) parts.Add(Spacing ? "整理換行與縮排" : "保留換行與縮排");
            if (!HasChanges) parts.Add("沒有符合自動清理規則的內容");
            if (Info.Limited > 0) parts.Add($"另有 {Info.Limited} 組超出上限，已保留");
            return string.Join("　", parts);
        }
    }
}
