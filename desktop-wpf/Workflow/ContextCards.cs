using System;
using System.Linq;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;

namespace Workshop.Desktop;

internal sealed partial class ContextWindow
{
    private Task EstimateAt(JsonNode? position) => Display(Estimate, async () =>
    {
        var body = anchor.DeepClone().AsObject();
        body["stage"] = stage;
        body["profile"] = Profile();
        body["position"] = position?.DeepClone();
        var packet = await ReadAsync("context-preview", body);
        var point = where = packet["where"]!;
        PreviousWindow.IsEnabled = point["previous"] != null;
        NextWindow.IsEnabled = point["following"] != null;
        PreviousParagraph.IsEnabled = point["previous_paragraph"] != null;
        NextParagraph.IsEnabled = point["next_paragraph"] != null;
        Position.Text = $"第 {point["paragraph"]}／{point["total"]} 段　·　場景 {point["scene"]}";
        StateLine.Text = "送前試算　·　只讀取本機存稿，不派送。切換階段保留目前段落。";
        var permission = packet["hierarchy"];
        var budget = packet["budget"]!;
        bool chinese = language is "zh-Hans" or "zh-Hant";
        if (stage != "preread")
            Line($"{packet["destination"]}　{packet["model"]}　·　{packet["decision"]}", "Mint", true);
        if (packet["projection"] is JsonObject role)
        {
            Line($"{role["label"]}　·　{role["policy"]}", "Mint", true);
            Line($"原文 {role["targets"]} 段　初稿 {role["drafts"]} 段　同版候選 {role["candidates"]} 段　跨卷對應 {role["series_terms"]} 筆　譯例 {role["examples"]} 筆");
            foreach (var reason in role["omissions"]!.AsArray()) Line(reason!.ToString(), "Muted");
        }
        if (chinese)
            Line("這一章依中文轉換規則處理。下列視窗供比較，不會啟動日文的例行長篇流程。", "Gold");
        if (stage != "preread" && string.IsNullOrEmpty(T(body["profile"],"backend")))
            Line("尚未指定這個角色的模型，試算採用通用容量。", "Gold");
        foreach (var message in packet["blocked"]!.AsArray()) Line(message!.ToString(), "Gold", true);
        Line($"可讀　{permission?["read"]}\n可提出　{permission?["write"]}　·　可用前章 {permission?["prior_chapters"]} 章");
        if (permission?["volume_note"] != null) Line($"卷內提示　{permission["volume_note"]}");
        Line(T(packet,"restriction"), "Muted");
        var capacity = budget["model_context"] == null ? "未提供" : $"{budget["model_context"]} Token";
        Line($"首批 {budget["first_bytes"]}／{budget["available"]} B　·　封裝預留 {budget["allowance"]} B　·　另可補讀 {budget["lookup_bytes"]} B\n" +
            $"上下文容量 {capacity}　·　輸出預留 {budget["output_reserve"]} Token。輸入依 UTF-8 位元組估算，未計服務端額外用量。", "Muted");
        Section("本次處理範圍");
        foreach (var row in Items(packet["targets"]))
        {
            var focus = T(row,"paragraph") == T(point,"paragraph") && row["cp"] is JsonArray limits &&
                point["cursor"]?["cp"] is JsonNode start && limits[0]!.GetValue<int>() <= start.GetValue<int>()
                && limits[1]!.GetValue<int>() > start.GetValue<int>();
            Paragraph(row, focus);
        }
        Section("核准對應、證據與參考");
        foreach (var row in Items(packet["evidence"]))
            Line($"{row["kind"]}　{row["source"]} → {row["target"]}　·　{row["location"]}" +
                (row["required"]?.GetValue<bool>() == true ? "　·　必要" : ""));
        foreach (var row in Items(packet["references"]?["items"]))
        {
            var locations = Items(row["citations"]).Select(p => $"{p["edition"]} 第 {p["volume"]} 卷第 {p["paragraph"]} 段");
            var included = row["in_budget"]?.GetValue<bool>() == true;
            Line($"前卷譯例　{(included ? "已列入" : "未列入首批")}　{string.Join("、",locations)}");
            if (included && row["example"] is JsonObject example)
                Line(string.Join("\n", new[] { T(example,"source_quote"), T(example,"target_quote") }
                    .Where(s => s.Length != 0)), "Muted");
        }
        foreach (var message in packet["notices"]!.AsArray()) Line(message!.ToString(), "Muted");
        if (Items(packet["readonly"]).Any())
        {
            Section("只讀上下文");
            foreach (var row in Items(packet["readonly"])) Paragraph(row, false);
        }
        if (!Items(packet["lookups"]).Any()) return;
        Section("可按需補讀的原文");
        foreach (var row in Items(packet["lookups"]))
        {
            var button = new Button { HorizontalAlignment = HorizontalAlignment.Left };
            var label = $"第 {row["paragraph"]} 段　·　{row["reason"]}　·　{row["bytes"]} B";
            button.Content = "展開　" + label;
            Cards.Children.Add(button);
            var output = Line("", "Muted");
            var offset = 0;
            button.Click += async (_, _) =>
            {
                button.IsEnabled = false;
                var lookup = body.DeepClone().AsObject();
                lookup["plan_id"] = T(packet,"plan_id");
                lookup["lookup"] = T(row,"id");
                lookup["offset"] = offset;
                try
                {
                    var result = await ReadAsync("context-preview", lookup);
                    output.Text += T(result,"source");
                    if (result["next_offset"] is JsonNode more)
                    {
                        offset = more.GetValue<int>();
                        button.Content = "繼續讀取　" + label;
                        button.IsEnabled = true;
                    }
                    else button.Content = label;
                }
                catch (Exception ex) { if (!lifetime.IsCancellationRequested) output.Text = ex.Message; }
            };
        }
    });

    private void Paragraph(JsonObject row, bool focus)
    {
        var notes = new[] { T(row,"reason"), Join(row["flags"]), T(row,"missing"), T(row,"speaker_hint"), T(row,"verdict") }
            .Where(s => s.Length != 0);
        var header = Line($"{(focus ? "目前位置　" : "")}第 {row["paragraph"]} 段　{string.Join("　·　", notes)}", focus ? "Mint" : "Muted", true);
        if (focus) header.Name = "CurrentAnchor";
        Line(T(row,"source"));
        if (row["draft"] != null) Line("譯稿　" + row["draft"]);
        if (row["candidate"] != null) Line("候選　" + row["candidate"]);
    }

    private async Task LongPlan()
    {
        var config = Profile(true);
        if (language is "zh-Hans" or "zh-Hant")
            throw new InvalidOperationException("本章只執行中文轉換，沒有日文長篇分窗。");
        var data = await ReadAsync("analysis-preview", new { chapters = new[] { chapter }, config });
        StateLine.Text = "整章分窗試算　·　依目前初稿與長篇設定規劃，不派送模型。";
        Line($"共 {data["units"]} 區塊　·　{data["scene_count"]} 個場景　·　{data["source_windows"]} 個原文視窗", "Mint", true);
        Line(data["needs_synthesis"]!.GetValue<bool>() ? "需要另行整合各窗結果。" : "不需另一次分窗整合。");
        Line(T(data,"note"), "Muted");
        int i = 0;
        foreach (var window in Items(data["windows"]))
        {
            Section($"視窗 {++i}　·　原文 {window["source_chars"]} 字　·　{Items(window["scenes"]).Count()} 個場景");
            Line($"處理 {window["units"]!.AsArray().Count} 區塊　·　只讀 {window["readonly"]} 區塊　·　確認稿 {window["confirmed"]} 筆　·　跨卷對應 {window["series_forms"] ?? 0} 筆　·　譯例 {window["examples"]} 筆");
            if (window["unlinked_addresses"] is JsonObject pending && pending["count"]?.GetValue<int>() > 0)
            {
                var forms = string.Join("、", pending["forms"]!.AsArray().Select(n => n!.GetValue<string>()));
                if (pending["more"]!.GetValue<int>() > 0) forms += " 等";
                Line($"{forms} 共 {pending["count"]} 處稱呼與核准人名部分相同。尚未確認是否同一人，沒有套用全名規則。", "Gold");
            }
            Line($"記憶採用 {window["memory"]?["included_bytes"]} B　·　未共用 {window["memory"]?["unshared_bytes"]} B", "Muted");
        }
    }

    private async Task HistoryList(int offset)
    {
        var data = await ReadAsync("context-history", new { chapter, offset });
        StateLine.Text = "已保存的長篇輸入　·　只列有回執的請求，依派送工作時間由新到舊。";
        if (!Items(data["items"]).Any()) Line("本章尚無已保存回執的長篇輸入。");
        if (offset > 0) Link("上一批", () => HistoryList(Math.Max(0, offset-20)));
        foreach (var row in Items(data["items"]))
        {
            var date = DateTimeOffset.FromUnixTimeSeconds((long)row["created"]!.GetValue<double>()).ToLocalTime();
            var kind = T(row,"synthesis") == "1" ? "整合" : T(row,"windowed") == "1" ? "分窗" : "長篇理解";
            var id = T(row, "id");
            Link($"{date:yyyy-MM-dd HH:mm:ss}　·　{kind}　·　查看當次輸入", () => HistoryPage(id, offset, 0));
        }
        if (data["next_offset"] is JsonNode next) Link("下一批", () => HistoryList(next.GetValue<int>()));
    }

    private async Task HistoryPage(string request, int offset, int page)
    {
        var data = await ReadAsync("context-history", new { chapter, request, page });
        StateLine.Text = "當次保存的輸入　·　資料取自原請求，不反映後續改稿。保存頁面不代表模型已讀完每一頁。";
        Link("回到紀錄", () => HistoryList(offset));
        int pages = data["pages"]!.GetValue<int>();
        if (pages == 0) { Line("這筆舊回執未保存分頁原件，無法還原。", "Gold"); return; }
        Section($"第 {page+1}／{pages} 頁　·　{data["presentation"]}");
        if (page > 0) Link("上一頁", () => HistoryPage(request, offset, page-1));
        if (page+1 < pages) Link("下一頁", () => HistoryPage(request, offset, page+1));
        Line(T(data,"text"));
    }
}

