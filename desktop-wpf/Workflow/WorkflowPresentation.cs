using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json.Nodes;
using System.Windows.Controls;

namespace Workshop.Desktop;

internal sealed partial class WorkflowPanel
{
    private static string Text(JsonNode? item, string key) => item?[key]?.ToString() ?? "";
    private static int Number(JsonNode? item, string key) => item?[key]?.GetValue<int>() ?? 0;
    private static bool Flag(JsonNode? item, string key) => item?[key]?.GetValue<bool>() == true;
    private static IEnumerable<JsonObject> Rows(JsonNode? items) => (items as JsonArray)?.OfType<JsonObject>() ?? [];
    private static bool IsChinese(JsonNode? languages) => languages is JsonObject { Count: > 0 } routes &&
        routes.All(x => x.Value?.ToString() is "zh-Hans" or "zh-Hant");

    private static string StateLabel(string state) => state switch
    {
        "queued" => "等待中", "running" => "執行中", "paused" => "已暫停", "pausing" => "正在暫停",
        "completed" => "本次工作已完成", "completed_with_issues" => "結束時有待辦，請看目前章節狀態",
        "completed_with_warnings" => "已結束，請查看提醒", "cancelled" => "已結束",
        "failed" => "未完成", "interrupted" => "已中斷", _ => "待確認"
    };

    private static string Stage(string stage) => stage switch
    {
        "translate" => "初譯", "understand" => "理解", "audit" => "審核", "recheck" => "複查",
        "resolve" => "處理疑點", "apply" => "套用", "await_human" => "待人工確認", "done" => "完成", _ => "待處理"
    };

    private static string LanguageName(string language) => language switch
    {
        "ja" => "日文", "zh-Hans" => "簡中", "zh-Hant" => "繁中", _ => "請核對原文並指定語言"
    };

    private static string Conversion(JsonNode? profile, string language) =>
        (Text(profile, "conversion_policy"), language) switch
        {
            ("breeze_mixed", _) or ("breeze", "zh-Hans") => "本機 Breeze2 轉繁，會使用模型。",
            (_, "zh-Hant") => "本機保留繁中原文，模型派送 0 次。",
            ("glyphs", _) => "本機轉換字形，模型派送 0 次。",
            _ => "本機 OpenCC 轉繁，模型派送 0 次。"
        };

    private static string RoleName(string title, JsonNode? profile)
    {
        var model = Text(profile, "model");
        var backend = Text(profile, "backend");
        var service = ModelRole.DestinationLabel(backend, Text(profile, "base_url"));
        var effort = Text(profile, "reasoning_effort");
        var recheck = Text(profile, "recheck_effort");
        return $"{title}　{(model == "" ? "尚未選擇模型" : model)} {service}".TrimEnd() +
            (effort is not ("" or "auto") ? $" · {effort}" : "") +
            (recheck.Length > 0 && title.Contains("複查") ? $" · 複查 {recheck}" : "");
    }

    private static string PolicyName(JsonNode? workflow)
    {
        var human = Text(workflow, "review_mode") != "machine";
        var choice = !human ? "機器自動採用"
            : Text(workflow, "adoption") != "manual" ? "由我確認疑點"
            : Text(workflow, "manual_scope") == "all_units" ? "每一段都由我確認" : "由我確認所有修改";
        bool recheck = Flag(workflow, "recheck");
        string checks = Flag(workflow, "audit")
            ? (recheck ? "啟用審核與複查" : "只啟用審核")
            : (recheck ? "只啟用複查" : "不做例行審核或複查");
        return $"{choice}，{checks}。";
    }

    private static string Describe(JsonNode? profiles, JsonNode? workflow, JsonNode? languages, bool pipeline)
    {
        var rows = new List<string>();
        var draft = profiles?["translation"];
        if (languages is JsonObject routes)
        {
            foreach (var group in routes.GroupBy(pair => pair.Value?.ToString() ?? ""))
            {
                var route = group.Key;
                rows.Add($"{LanguageName(route)} {group.Count()} 章" +
                    (route == "ja" ? "" : $"　{Conversion(draft, route)}"));
            }
        }
        if (!IsChinese(languages))
        {
            rows.Add(RoleName("初譯", draft));
            if (pipeline)
            {
                rows.Add(PolicyName(workflow));
                rows.Add(RoleName(Flag(workflow, "recheck") ? "理解／複查" : "理解", profiles?["understanding"]));
                if (Flag(workflow, "audit")) rows.Add(RoleName("審核", profiles?["audit"] ?? profiles?["understanding"]));
            }
            if (Text(draft, "conversion_policy") is "breeze" or "breeze_mixed" &&
                Text(draft, "output_mode") is "galtransl" or "sakura") rows.Add("初譯後用本機 Breeze2 轉繁。");
        }
        else rows.Add("不執行模型審核與複查。");
        if (pipeline && workflow?["pause_at"] is JsonArray stops && stops.Count > 0)
            rows.Add("自動暫停　" + string.Join("、", stops.Select(s => s?.ToString() switch
            {
                "draft" => "每章初譯後", "names" => "稱呼衝突時", _ => "下一卷前"
            })));
        return string.Join("\n", rows);
    }

    private string ProgressText()
    {
        var bookProgress = $"全書流程完成 {Number(work,"complete_chapters")}／{Number(work,"book_chapters")} 章";
        if (Text(work, "id").Length == 0) return bookProgress;
        var saved = Number(work, "saved_paragraphs");
        var total = Number(work, "paragraphs");
        return $"本次已存 {saved}／{total} 段　·　待補 {total - saved} 段\n" +
            $"完整選稿 {Number(work,"selected_units")}／{Number(work,"units")} 區塊　·　派送 {Number(work,"dispatches")} 次\n" + bookProgress;
    }

    private string CurrentDetails()
    {
        var config = work?["config"];
        var left = Number(work, "total") - Number(work, "done");
        var next = Rows(work?["chapters"]).FirstOrDefault(c => Text(c, "stage") != "done");
        string progress = PipelineRun ? $"原範圍尚餘 {left} 章" :
            left > 0 ? $"尚餘 {left} 個工作區塊" : "只翻譯記錄存稿進度，整章流程另計。";
        if (next != null && PipelineRun) progress += $"　·　第 {Number(next,"chapter")+1} 章{Stage(Text(next,"stage"))}";
        var partial = Flag(work, "paragraph_only");
        var original = Describe(config, config?["workflow"], config?["chapter_languages"], PipelineRun && !partial);
        if (partial) original += "\n本次只處理指定段落，未執行長篇理解、審核或複查。";
        return progress + "\n" + original;
    }

    private static string DraftCounts(JsonNode? preview)
    {
        var plans = preview?["draft_actions"] != null ? new[] { preview }.AsEnumerable() :
            Rows(preview?["execution_plan"]).Where(c => c["draft_actions"] != null);
        int Parts(string group)
        {
            int count = 0;
            foreach (var plan in plans)
                if (plan["draft_actions"]?[group] is JsonObject units)
                    foreach (var unit in units) count += (unit.Value as JsonArray)?.Count ?? 0;
            return count;
        }
        return $"新增 {Parts("new")}、重做 {Parts("redo")}、沿用 {Parts("reuse")}、保護 {Parts("protected")} 段";
    }

    private Preview ShowDecision(string action, JsonObject spec, JsonObject? decision, Button origin)
    {
        var target = decision?["actions"]?[action];
        var preview = decision?["preview"];
        bool change = action == "change_policy", cancel = action == "cancel";
        bool pipeline = decision == null ? PipelineRun : Text(decision, "mode") == "pipeline";
        bool enabled = decision == null || Flag(target, "enabled");
        var policy = decision?["workflow"] ?? work?["config"]?["workflow"];
        var profiles = spec["profiles"] ?? work?["config"];
        var languages = action == "start" ? preview?["chapter_languages"] : work?["config"]?["chapter_languages"];
        bool local = IsChinese(languages);
        var conversion = Text(profiles?["translation"], "conversion_policy");
        bool breeze = conversion == "breeze_mixed" || (conversion == "breeze" &&
            languages is JsonObject routes && routes.Any(x => x.Value?.ToString() == "zh-Hans"));
        var plans = Rows(preview?["execution_plan"]).ToList();
        var needed = PlannedRoles.From(preview, policy);
        bool draftOnly = pipeline && !local && (action == "start" && plans.Count > 0 &&
            !needed.Understanding && !needed.Audit && !plans.Any(p => Text(p,"next_stage") == "apply")
            || action == "resume" && Flag(work, "paragraph_only"));
        bool dispatch = enabled && !cancel && !change &&
            (breeze || !local && (!pipeline || needed.Any));
        PlanTitle.Text = action switch
        {
            "cancel" => "結束原工作", "change_policy" => "預覽變更審查方式",
            "start" when origin == Resume => "依原設定補譯　·　只補未完成",
            "start" => pipeline ? "預覽完整流程" : "預覽只翻譯",
            _ => "依原設定續跑　·　只續未完"
        };
        PlanScope.Text = ProgressText();
        if (action == "start" && preview?["counts"] is JsonNode counts)
        {
            var chapters = preview["chapters"]!.AsArray();
            var chapterRange = chapters.Count == 1 ? $"第 {chapters[0]!.GetValue<int>()+1} 章" : $"共 {chapters.Count} 章";
            PlanScope.Text = $"{Number(counts,"paragraphs")} 段　·　{Number(counts,"units")} 區塊　·　{chapterRange}\n" +
                DraftCounts(preview);
            if (pipeline && !local && !draftOnly)
                PlanScope.Text += $"\n需親閱 {Number(counts,"personal")} 區塊　·　受阻 {Number(counts,"waiting")} 區塊";
        }
        else if (change && enabled)
        {
            var impacts = Rows(preview?["chapters"]).Select(c => c["impact"]).ToList();
            PlanScope.Text += $"\n新增親閱 {impacts.Sum(i => Number(i,"new_personal"))} 區塊　·　" +
                $"保留定案 {impacts.Sum(i => Number(i,"confirmed"))} 區塊";
        }
        else if (action == "resume" && plans.Count > 0)
        {
            var first = plans.First();
            PlanScope.Text += $"\n從第 {Number(first,"chapter")+1} 章{Stage(Text(first,"next_stage"))}接續。";
            if (plans.Any(p => p["draft_actions"] != null)) PlanScope.Text += "\n" + DraftCounts(preview);
        }
        PlanDetails.Text = cancel ? "保留已存譯稿與回執。結束後無法續跑原工作，可另選範圍與模型。"
            : !enabled && preview == null ? "" : Describe(profiles, policy, languages, pipeline && !draftOnly);
        if (draftOnly && enabled && dispatch)
            PlanDetails.Text += "\n未選完整區塊的部分只保存局部稿。本次無需派送長篇理解、審核或複查。";
        if (draftOnly && enabled && !dispatch)
            PlanDetails.Text = "本次沒有待派送的段落。保留已定案內容，其餘依上方範圍處理。";
        var draftUnits = Number(preview?["draft_counts"], "translate");
        var calls = Number(preview, "long_calls_minimum");
        static bool OnMachine(JsonNode? role) =>
            Text(role, "backend") == "convert" ||
            (Text(role, "backend") is "chat" or "responses" && Flag(role, "local_only") &&
             Uri.TryCreate(Text(role, "base_url"), UriKind.Absolute, out var url) && url.IsLoopback);
        var audit = profiles?["audit"] ?? profiles?["understanding"];
        bool localModelsOnly = local || ((pipeline && !needed.Translation || OnMachine(profiles?["translation"])) &&
            (!needed.Understanding || OnMachine(profiles?["understanding"])) && (!needed.Audit || OnMachine(audit)));
        bool metered = (!pipeline || needed.Translation) && ModelRole.MeteredApi(profiles?["translation"]) ||
            needed.Understanding && ModelRole.MeteredApi(profiles?["understanding"]) ||
            needed.Audit && ModelRole.MeteredApi(audit);
        Consent.Content = localModelsOnly ? "同意派送到本機端點" : "同意派送及可能產生的費用";
        PlanCost.Text = !enabled ? models.SafeMessage(Text(target, "reason")) : cancel ? "這項操作無法復原。"
            : change ? Text(preview, "message")
            : !dispatch ? "預計模型派送 0 次。存稿不代表已通過審核或人工定案。"
            : (action == "start" ? $"初譯 {draftUnits} 區塊" + (pipeline && calls > 0 ? $"，長篇預估至少 {calls} 次" : "") + "。\n" : "") +
              (localModelsOnly ? "本次只連線到本機端點。若為轉送服務，請確認資料去向。"
                               : "將依上述設定派送原文與所需上下文。" +
                                 (metered ? "API 可能按量計費，與訂閱分開。" : "可能使用額度。") +
                                 "實際次數依分批、沿用與修正而定。");
        var plan = new Preview(action, spec, decision, origin, dispatch);
        if (dispatch && decision != null)
        {
            try
            {
                var windowsRoles = new System.Collections.Generic.List<string>();
                PrepareCredentials(plan, null, windowsRoles);
                if (windowsRoles.Count > 0)
                    PlanCost.Text += "\n" + string.Join("、", windowsRoles) + "將使用 Windows 測試金鑰。";
            }
            catch (InvalidOperationException ex)
            {
                PlanCost.Text += "\n" + models.SafeMessage(ex.Message);
                enabled = false;
            }
        }
        Commit.Content = action switch
        {
            "cancel" => "確認結束原工作", "change_policy" => "儲存並保持暫停",
            "start" when origin == Resume => "確認補譯", "start" => "確認開始", _ => "確認續跑"
        };
        Show(Commit, enabled);
        Show(Consent, dispatch && enabled);
        Consent.IsChecked = false;
        SetConfirm();
        return plan;
    }
}
