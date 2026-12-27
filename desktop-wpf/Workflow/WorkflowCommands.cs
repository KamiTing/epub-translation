using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;

namespace Workshop.Desktop;

internal sealed partial class WorkflowPanel
{
    private sealed record Preview(string Action, JsonObject Spec, JsonObject? Decision, Button Origin, bool Dispatch);

    private JsonObject NewSpec()
    {
        var profiles = models.Profiles();
        var translateOnly = Translate.IsChecked == true;
        bool manual = Changes.IsChecked == true || Every.IsChecked == true;
        bool checks = Machine.IsChecked == true || Every.IsChecked != true;
        profiles.Remove("reference");
        if (translateOnly) profiles.Remove("understanding");
        if (translateOnly || !checks) profiles.Remove("audit");
        var routes = new JsonObject();
        foreach (var (number, value) in languages)
            if (All || number == chapter) routes[number.ToString(CultureInfo.InvariantCulture)] = value;
        var result = new JsonObject
        {
            ["mode"] = translateOnly ? "translate" : "pipeline",
            ["scope"] = "hierarchy", ["selection"] = selection!.DeepClone(),
            ["profiles"] = profiles, ["language_overrides"] = routes
        };
        if (!translateOnly)
        {
            // Start from the dormant human settings. Let workflow_policy.switch
            // choose the effective adoption scope and preserve the human stops.
            result["workflow"] = new JsonObject
            {
                ["review_mode"] = "human", ["adoption"] = manual ? "manual" : "automatic",
                ["manual_scope"] = Every.IsChecked == true ? "all_units" : "changes_and_issues",
                ["audit"] = checks, ["recheck"] = checks,
                ["max_repair_rounds"] = Machine.IsChecked == true && NewSecondRound.IsChecked == true ? 2 : 1,
                ["pause_at"] = StopAtDraft.IsChecked == true ? new JsonArray("draft") : new JsonArray()
            };
            result["review_mode"] = Machine.IsChecked == true ? "machine" : "human";
        }
        return result;
    }

    private async void PreviewClick(object sender, RoutedEventArgs e) => await PreviewAsync("start", PreviewWork);

    internal event Action? ReviewRequested;
    private void OpenRecord(object sender, RoutedEventArgs e) => ReviewRequested?.Invoke();

    internal async Task PreviewMissingAsync()
    {
        if (!Ready() || State == "paused" || selection == null) return;
        Translate.IsChecked = true;
        await PreviewAsync("start", PreviewWork);
    }

    internal bool CanPreviewMissing => !Busy && State != "paused" && string.IsNullOrEmpty(Unknown)
        && Number(work, "unresolved") == 0;

    private async void ResumeClick(object sender, RoutedEventArgs e) =>
        await PreviewAsync(PipelineRun ? "resume" : State == "interrupted" ? "start" : "continue_job", Resume);

    private async void ChangeClick(object sender, RoutedEventArgs e) => await PreviewAsync("change_policy", ChangePolicy);

    private async void RepairClick(object sender, RoutedEventArgs e) => await PreviewAsync("change_policy", PreviewRepair);

    private async void FinishClick(object sender, RoutedEventArgs e) => await PreviewAsync("cancel", Finish);

    private bool Ready()
    {
        if (Busy || disposed || !string.IsNullOrEmpty(Unknown) || Number(work, "unresolved") != 0) return false;
        if (mayStart()) return true;
        Note("請先保存或捨棄未存稿，並等章段載入完成。");
        Scroller.ScrollToTop();
        return false;
    }

    private async Task PreviewAsync(string action, Button origin)
    {
        if (!Ready()) return;
        sending = true;
        Note("正在核對原稿與已存結果…");
        Render();
        var version = revision;
        try
        {
            if (reading is { IsCompleted: false }) await reading;
            if (version != revision || failedRead) return;
            JsonObject spec = action switch
            {
                "start" when origin == Resume => work!["restart_spec"]!.DeepClone().AsObject(),
                "start" => NewSpec(),
                "change_policy" when origin == PreviewRepair => new JsonObject
                {
                    ["run"] = Text(work, "id"), ["repair_options"] = new JsonObject
                    {
                        ["max_repair_rounds"] = SecondRound.IsChecked == true ? 2 : 1,
                        ["retry_unresolved"] = RetryUnresolved.IsChecked == true
                    }
                },
                "change_policy" => new JsonObject
                {
                    ["run"] = Text(work, "id"),
                    ["review_mode"] = Text(work?["config"]?["workflow"], "review_mode") == "machine" ? "human" : "machine"
                },
                _ => new JsonObject { ["run"] = Text(work, "id") }
            };
            JsonObject? decision = null;
            if (action is not ("cancel" or "continue_job"))
                decision = await ContractAsync("workflow", new { api_version = 1, spec });
            if (version != revision || disposed) return;
            Note("");
            proposed = ShowDecision(action, spec, decision, origin);
        }
        catch (Exception ex) { if (!disposed) Note(ex.Message); }
        finally
        {
            sending = false;
            if (!disposed)
            {
                if (version != revision) Note("內容已變更，請重新預覽。");
                Render();
                Scroller.ScrollToTop();
                if (proposed != null) PlanTitle.Focus();
            }
        }
    }

    private void BackClick(object sender, RoutedEventArgs e)
    {
        if (Locked || proposed == null) return;
        var origin = proposed.Origin;
        proposed = null;
        Note("");
        Render();
        origin.Focus();
    }

    private void ConsentClick(object sender, RoutedEventArgs e) => SetConfirm();

    private void SetConfirm()
    {
        Commit.IsEnabled = Consent.Visibility != Visibility.Visible || Consent.IsChecked == true;
        Commit.Opacity = Commit.IsEnabled ? 1 : .45;
    }

    private async void CommitClick(object sender, RoutedEventArgs e)
    {
        if (proposed is not { } plan || (plan.Dispatch && Consent.IsChecked != true) || !Ready() || proposed != plan) return;
        proposed = null;
        await MutateAsync(async () =>
        {
            if (plan.Action is "cancel" or "continue_job")
            {
                if (Text(work, "id") != Text(plan.Spec, "run") || State != "paused")
                    throw new InvalidOperationException("原工作已變動，請重新確認。");
                await CallAsync(ActionPath, new { action = plan.Action == "cancel" ? "cancel" : "resume" });
                return;
            }

            var keys = new JsonObject();
            PrepareCredentials(plan, keys);
            var commandId = Guid.NewGuid().ToString("N");
            awaiting = commandId;
            missingReceipt = false;
            try
            {
                var result = await ContractAsync("confirm", new
                {
                    api_version = 1, command_id = commandId, action = plan.Action, spec = plan.Spec,
                    preview_revision = Text(plan.Decision, "preview_revision"), api_keys = keys
                });
                AcceptReceipt(result, commandId);
            }
            catch (Exception ex)
            {
                Note(ex.Message);
                // A timeout is ambiguous. Never call confirm again, even with a new key.
                await LookupAsync(commandId);
            }
        });
    }

    private void PrepareCredentials(Preview plan, JsonObject? keys, List<string>? windowsRoles = null)
    {
        if (!plan.Dispatch) return;
        void Include(string role, JsonNode? effective)
        {
            if (models.AddCredential(keys, role, effective) is string title) windowsRoles?.Add(title);
        }
        var decision = plan.Decision!;
        var args = decision["actions"]![plan.Action]!["body"]!;
        var policy = decision["workflow"];
        var preview = decision["preview"];
        var routes = preview?["chapter_languages"];
        if (IsChinese(routes)) return; // Breeze uses its own local service.
        if (Text(decision, "mode") == "translate")
        {
            Include("translation", args["config"]);
            return;
        }
        var needed = PlannedRoles.From(preview, policy);
        var profiles = args["profiles"]!;
        if (needed.Translation) Include("translation", profiles["translation"]);
        if (needed.Understanding || needed.Audit && profiles["audit"] == null)
            Include("understanding", profiles["understanding"]);
        if (needed.Audit && profiles["audit"] != null) Include("audit", profiles["audit"]);
    }

    private async Task LookupAsync(string id)
    {
        var result = await ContractAsync("receipt", new { api_version = 1, command_id = id });
        AcceptReceipt(result, id);
    }

    private void AcceptReceipt(JsonObject receipt, string id)
    {
        if (Text(receipt, "command_id") != id) throw new InvalidOperationException("操作回執不符，請重新查詢。");
        // A completed lookup with no record still forbids re-sending, but must
        // not trap the user in the window if the core confirms it is idle.
        missingReceipt = Text(receipt, "state") == "not_found";
        switch (Text(receipt, "state"))
        {
            case "accepted":
                awaiting = null;
                Note(Text(receipt, "action") == "change_policy" ? "已儲存設定，原工作仍暫停。" : "");
                break;
            case "blocked":
                awaiting = null;
                if (Notice.Text.Length == 0) Note("核心已阻止這項操作，請重新預覽。");
                break;
            default:
                awaiting = id;
                Note("尚無確定回執，請查詢原操作。");
                break;
        }
    }

    private async void RecoverCodexClick(object sender, RoutedEventArgs e)
    {
        string request = Text(work, "codex_lookup");
        if (Busy || Locked || !string.IsNullOrEmpty(Unknown) || !Guid.TryParseExact(request, "N", out _)) return;
        if (!mayStart()) { Note("請先儲存編輯中的內容，再查回原結果。"); return; }
        await MutateAsync(async () =>
        {
            Note("正在核對本機回執與原 Codex 工作，不會重新派送。");
            var result = await CallAsync($"{BookPath}/dispatches/{request}/recover", new { });
            var row = Rows(result["results"]).FirstOrDefault(x => Text(x, "request") == request);
            Note(Text(row, "state") == "recovered" ? "已確認保存原結果，未重新派送。"
                : Text(row, "reason") is { Length: > 0 } reason ? reason : "尚未確認原結果，請更新進度。");
        });
    }

    private async void PauseClick(object sender, RoutedEventArgs e)
    {
        if (Locked || !Running) return;
        await MutateAsync(async () =>
        {
            if (Running) await CallAsync(ActionPath, new { action = "pause" });
        });
    }

    private async Task MutateAsync(Func<Task> command)
    {
        sending = true;
        Note("");
        Render();
        Scroller.ScrollToTop();
        try
        {
            if (reading is { IsCompleted: false }) await reading;
            try { await command(); }
            catch (Exception ex) { if (!disposed) Note(ex.Message); }
            await ReadWorkAsync(false);
        }
        catch (Exception ex) { ReadFailure(ex); }
        finally
        {
            sending = false;
            Render();
            StateChanged?.Invoke();
        }
    }
}
