using System;
using System.Globalization;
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

            var keys = KeysFor(plan);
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

    private JsonObject KeysFor(Preview plan)
    {
        var keys = new JsonObject();
        if (!plan.Dispatch) return keys;
        var decision = plan.Decision!;
        var args = decision["actions"]![plan.Action]!["body"]!;
        var policy = decision["workflow"];
        var preview = decision["preview"];
        var routes = preview?["chapter_languages"];
        if (IsChinese(routes)) return keys; // Breeze uses its own local service.
        var current = models.Profiles();
        var secrets = models.Secrets();
        var pipeline = Text(decision, "mode") == "pipeline";
        foreach (var role in new[] { "translation", "understanding", "audit" })
        {
            if (!pipeline && role != "translation" || role == "audit" && !Flag(policy, "audit")) continue;
            if (pipeline && plan.Action == "start" && !PlannedRole(preview, role)) continue;
            var effective = pipeline ? args["profiles"]?[role] : args["config"];
            if (secrets[role] == null || Text(effective, "backend") is not ("chat" or "responses")) continue;
            // The core strips task from persisted profiles. Never lend a
            // newly configured credential to another model or destination.
            var supplied = current[role]!.AsObject();
            var frozen = effective!.DeepClone().AsObject();
            supplied.Remove("task");
            frozen.Remove("task");
            if (JsonNode.DeepEquals(supplied, frozen)) keys[role] = secrets[role]!.DeepClone();
        }
        return keys;
    }

    private static bool PlannedRole(JsonNode? preview, string role)
    {
        foreach (var plan in Rows(preview?["execution_plan"]))
        {
            var chapter = Text(plan, "chapter");
            if (Text(preview?["chapter_languages"], chapter) is "zh-Hans" or "zh-Hant") continue;
            if (role == "translation")
            {
                if (plan["drafts"]?["translate"] is JsonArray { Count: > 0 }) return true;
            }
            else if (Text(plan, "next_stage") is "understand" or "audit" or "recheck" or "resolve") return true;
        }
        return false;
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
                Note(Text(receipt, "action") == "change_policy" ? "已儲存審查方式，原工作仍暫停。" : "");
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
