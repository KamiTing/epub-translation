using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using J = System.Text.Json.JsonElement;

namespace Workshop.Desktop;

internal sealed partial class SeriesEvidenceWindow
{
    private J volumePlan;
    private bool pauseRequested;

    private IEnumerable<(J Chapter, J Batch)> QueueRows() =>
        A(volumePlan, "chapters").SelectMany(c => A(c, "groups").Select(g => (c, g)));

    private async void ReadVolume(object sender, RoutedEventArgs e) => await Run(LoadVolumePlan);
    private async Task LoadVolumePlan()
    {
        ScopeChangedCore();
        Notice.Text = "正在核對可用章節、場景分隔及已保存的回執…";
        var scope = Pick(Scopes).Data;
        volumePlan = await Reference("batches", new { scope, profile = Profile, whole = true });
        var chapters = A(volumePlan, "chapters");
        var sections = chapters.Length > 0 ? SourceChapters(chapters[0]).ToArray() : [];
        var totals = A(volumePlan, "eligible");
        var included = A(volumePlan, "included");
        var stats = Field(volumePlan, "coverage");
        var saved = A(stats, "saved");
        var unmatched = A(stats, "unmatched");
        var coverage = string.Join(" ↔ ", sections.Select((s, i) =>
            $"{S(s.Meta, "edition")} · 卷{N(s.Meta, "volume")}　列入 {included[i]}/{totals[i]} 段" +
            (i < saved.Length ? $"，有回執 {saved[i]} 段" : "") +
            (i < unmatched.Length && unmatched[i].GetInt32() > 0 ? $"，未配對 {unmatched[i]} 段" : "")));
        var list = QueueRows().ToArray();
        var groups = list.GroupBy(row => S(row.Batch, "state")).ToArray();
        var count = groups.FirstOrDefault(g => g.Key == "ready")?.Count() ?? 0;
        string kind = Yes(volumePlan, "paired") ? "配對範圍內已確認的雙語段落" : "所選卷的可讀正文";
        ScopeSummary.Text = $"{kind}　{coverage}\n" + string.Join("　", groups.Select(g => $"{Status(g.Key)} {g.Count()} 批"));
        var config = Field(volumePlan, "profile");
        string service = $"{S(config, "model")} · {S(config, "base_url")}";
        VolumeNote.Text = $"{service}\n回執 {N(stats, "receipts")} 筆 · 零候選 {N(stats, "zero")} 批 · 滿額 {N(stats, "saturated")} 批 · 須補證 {N(stats, "unsupported")} 項\n" +
            "只送待提取批次，不自動核准。已有回執仍可能漏項。";
        var choices = list.Select((row, i) =>
        {
            J g = row.Batch;
            string title = string.Join(" ↔ ", SourceChapters(row.Chapter).Select(ch => ch.Title));
            string state = S(g, "state");
            string info = state switch
            {
                "ready" => $"{N(g, "chars")} 字",
                "completed" or "limit" => $"{N(Field(g, "metrics"), "candidates")} 項候選",
                _ => S(g, "reason")
            };
            string readings = N(g, "reading_count") > 0 ? $"　原註 {N(g, "reading_count")} 處" : "";
            return new Choice(i.ToString(), $"{i + 1}　{title}\n{Status(state)}　{A(g, "selected").Length} 組　{info}{readings}", g);
        }).ToArray();
        RowsPanel.Visibility = Visibility.Collapsed;
        VolumePanel.Visibility = Visibility.Visible;
        Fill(VolumeBatches, choices, choices.FirstOrDefault(c => S(c.Data, "state") == "ready")?.Id);
        BatchChanged(this, null!);
        StartVolume.Content = count > 0 ? $"提取剩餘 {count} 批" : "沒有待提取批次";
        StartVolume.IsEnabled = count > 0 && !uncertain && !groups.Any(g => Active(g.Key));
        Notice.Text = "僅預覽，尚未派送。整卷分批不含章名。雙語資料未配對的部分不會自動取用。";
    }

    private void BatchChanged(object sender, SelectionChangedEventArgs e)
    {
        if (VolumeBatches.SelectedItem is not Choice row)
        {
            BatchText.Text = "";
            PreviewBatch.IsEnabled = false;
            return;
        }
        var g = row.Data;
        var metrics = Field(g, "metrics");
        string reason = S(g, "reason");
        PreviewBatch.IsEnabled = S(g, "state") != "blocked";
        BatchText.Text = row.Caption + "\n\n" + (reason != "" ? reason : S(g, "state") switch
        {
            "unknown" => "上次已送出，結果尚未查明。整卷接續會跳過這批。此處只能查看目前的範圍。",
            "failed" => "上次提取失敗。請先查提取紀錄，再從該章選取要重試的範圍。整卷接續會跳過這批。",
            "cancelled" => "上次提取已取消。若仍需處理，請從該章重新選取與確認。整卷接續會跳過這批。",
            "limit" => "已保存，但候選達上限。請先核對原段是否有漏項。",
            "completed" when N(metrics, "candidates") == 0 => "已保存零候選回執，不會自動重送。仍可查看本批原文確認是否漏項。",
            "completed" => $"已保存，{N(metrics, "unsupported")} 項須補證。不會重新派送。",
            _ => "按「查看本批內容」可核對實際送出的段落與規則。"
        });
        BatchText.ScrollToHome();
    }

    private async void ReadBatch(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        var (chapter, batch) = QueueRows().ElementAt(VolumeBatches.SelectedIndex);
        string state = S(batch, "state");
        var selected = Strings(batch, "selected");
        bool saved = state is "completed" or "limit";
        if (saved)
        {
            // A manual selection can include a heading or span multiple rows in the plan.
            var run = await Reference("runs", new { id = S(batch, "id") });
            if (S(run, "id") != S(batch, "id") || S(run, "state") != "completed")
                throw new InvalidOperationException("提取紀錄已變更，請重新預覽整卷。");
            selected = Strings(run, "selected");
        }
        var result = await Reference("preview", new
        {
            scope = Field(chapter, "scope"), selected, profile = Field(volumePlan, "profile")
        });
        if ((state == "ready" && S(result, "signature") != S(batch, "signature")) ||
            (saved && S(Field(result, "previous"), "id") != S(batch, "id")))
            throw new InvalidOperationException("提取內容已變更，請重新預覽整卷。");
        BatchText.Text = (saved ? "依已保存回執還原的完整選取範圍" : "目前選取範圍的預覽") + LocalReadings(result) +
            "\n\n提取提示\n" + string.Join("\n\n", A(result, "messages").Select(m => S(m, "content")));
        BatchText.ScrollToHome();
    });

    private void PauseVolume(object sender, RoutedEventArgs e)
    {
        pauseRequested = true;
        PauseQueue.IsEnabled = false;
        Notice.Text = "本批保存後暫停，後續批次尚未派送。";
    }

    private async void DispatchVolume(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        var plan = QueueRows().Where(row => S(row.Batch, "state") == "ready").ToArray();
        if (uncertain || plan.Length == 0 || !Confirm("確認整卷本機提取",
            $"{ScopeSummary.Text}\n{VolumeNote.Text}\n\n依序派送 {plan.Length} 批，共 {plan.Sum(r => N(r.Batch, "chars")):N0} 字。關閉視窗將停止接續，已送出的批次仍會保存。確定開始？")) return;
        StartVolume.IsEnabled = false;
        PauseQueue.Visibility = Visibility.Visible;
        PauseQueue.IsEnabled = true;
        pauseRequested = false;
        int saved = 0, limits = 0;
        string message = "";
        try
        {
            foreach (var (chapter, batch) in plan)
            {
                lifetime.Token.ThrowIfCancellationRequested();
                if (pauseRequested) break;
                var label = string.Join(" ↔ ", SourceChapters(chapter).Select(ch => ch.Title));
                Notice.Text = $"本輪第 {saved + 1}/{plan.Length} 批　{label}　已保存 {saved} 批";
                var run = await Write("/reference/start", new
                {
                    scope = Field(chapter, "scope"), selected = Strings(batch, "selected"),
                    profile = Field(volumePlan, "profile"), signature = S(batch, "signature"),
                    request_key = Guid.NewGuid().ToString("N"), confirmed = true, planned = true
                });
                string id = S(run, "id");
                while (Active(S(run, "state")))
                {
                    await Task.Delay(700, lifetime.Token);
                    run = await Reference("runs", new { id });
                    if (S(run, "id") != id) throw new InvalidOperationException("回執不符，已停止接續。請查閱提取紀錄。");
                }
                if (S(run, "state") != "completed")
                {
                    message = $"已停止接續。{S(run, "message")}";
                    break;
                }
                saved++;
                if (Yes(Field(run, "metrics"), "saturated")) limits++;
            }
        }
        finally { PauseQueue.Visibility = Visibility.Collapsed; }
        if (message == "") message = pauseRequested && saved < plan.Length ? "已暫停。再按提取剩餘批次即可接續。" : "本輪結束。";
        await LoadVolumePlan();
        Notice.Text = $"{message} 本輪已保存 {saved}/{plan.Length} 批，達上限 {limits} 批。核准前請核對候選及缺口。";
    });
}
