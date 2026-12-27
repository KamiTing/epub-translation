using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace Workshop.Desktop;

internal sealed partial class EditorPanel
{
    internal WorkflowPanel? ContextOwner { private get; set; }
    private void PreviewContext(object sender, RoutedEventArgs e)
    {
        if (!ContextPreview.IsEnabled || Busy || Dirty || stale || phrase != null || unit == null) return;
        ContextOwner?.Inspect(Window.GetWindow(this), page.Chapter, unit.Id, current.Block, unit.Version, current.Order);
    }
}

internal sealed partial class WorkflowPanel
{
    internal void Inspect(Window owner, int index, string unit, string block, int version, int order)
    {
        if (disposed || chapter != index) return;
        var pinned = (State is "paused" or "running" or "queued" or "pausing") &&
            Rows(work?["chapters"]).Any(c => Number(c, "chapter") == index) && work?["config"] != null;
        var profiles = pinned ? work!["config"]!.AsObject() : models.Profiles();
        var language = profiles["chapter_languages"]?[index.ToString(CultureInfo.InvariantCulture)]?.ToString()
            ?? CurrentLanguage;
        new ContextWindow(host, BookPath, index, unit, block, version, order, profiles, pinned, language, Labels)
            { Owner = owner }.ShowDialog();
    }
}

internal sealed partial class ContextWindow : Window
{
    private readonly CoreHost host;
    private readonly string path, language;
    private readonly int chapter;
    private readonly JsonObject anchor, profiles;
    private readonly CancellationTokenSource lifetime = new();
    private JsonNode? where;
    private string stage = "translate";

    internal ContextWindow(CoreHost host, string path, int chapter, string unit, string block,
        int version, int order, JsonObject profiles, bool pinned, string language, ChapterLabels labels)
    {
        InitializeComponent();
        this.host = host;
        this.path = path;
        this.chapter = chapter;
        this.profiles = profiles;
        this.language = language;
        var profile = Profile();
        StageDraft.Content = language is "zh-Hans" or "zh-Hant" ? "中文轉換" :
            T(profile, "output_mode") == "sakura" ? "Sakura 初譯" : "初譯主稿";
        anchor = new() { ["chapter"] = chapter, ["unit"] = unit, ["part"] = block, ["version"] = version };
        ChapterHeading.Set(Heading, HeadingDetail, labels, chapter,
            $"第 {order} 段　·　" + (pinned ? "原工作設定" : "目前模型設定"));
        Closed += (_, _) => { lifetime.Cancel(); lifetime.Dispose(); };
    }

    // No keys, credential references, request headers or custom instructions.
    private JsonObject Profile(bool longPlan = false)
    {
        if (!longPlan && stage == "preread") return new JsonObject();
        var role = longPlan ? "understanding" : stage switch
        {
            "translate" => "translation", "audit" => "audit", _ => "understanding"
        };
        var source = profiles[role] ?? (role == "audit" ? profiles["understanding"] : null);
        var fields = new JsonObject();
        if (source is not JsonObject values) return fields;
        foreach (var (key, value) in values)
        {
            if (value == null) continue;
            if (key is "protocol" or "service_kind" or "backend" or "model" or "local_only" or
                "output_mode" or "draft_policy" or "max_source_chars" or "context_window_tokens" or
                "output_reserve_tokens" or "input_budget_tokens" or "max_total_input_tokens" or "max_integrity_rounds"
                || longPlan && key is ("instruction_role" or "input_presentation" or "term_analysis" or "reasoning_effort"))
                fields[key] = value.DeepClone();
            if (key == "base_url" && Uri.TryCreate(value.ToString(), UriKind.Absolute, out var url)
                && url.Scheme is "http" or "https" && string.IsNullOrEmpty(url.UserInfo))
                fields[key] = url.GetLeftPart(UriPartial.Path);
        }
        if (language is "zh-Hans" or "zh-Hant" && stage == "translate" && !longPlan)
        {
            var conversion = values["conversion_policy"]?.ToString();
            if (conversion != "breeze_mixed" && !(conversion == "breeze" && language == "zh-Hans"))
                return new JsonObject { ["backend"] = "convert" };
        }
        return fields;
    }

    private async Task<JsonObject> ReadAsync(string route, object body)
    {
        var reply = await host.CallAsync("POST", $"{path}/{route}", body, lifetime.Token);
        lifetime.Token.ThrowIfCancellationRequested();
        return JsonNode.Parse(reply.GetRawText())!.AsObject();
    }

    private static string T(JsonNode? row, string key) => row?[key]?.ToString() ?? "";
    private static IEnumerable<JsonObject> Items(JsonNode? rows) => (rows as JsonArray)?.OfType<JsonObject>() ?? [];
    private static string Join(JsonNode? rows) => rows is JsonArray array ? string.Join("、", array.Select(i => i?.ToString())) : "";
    private Brush ColorOf(string key) => (Brush)FindResource(key);
    private TextBlock Line(string text, string color = "Ink", bool bold = false)
    {
        var label = new TextBlock { Text = text, Foreground = ColorOf(color), Margin = new Thickness(0, 2, 0, 4),
            FontWeight = bold ? FontWeights.SemiBold : FontWeights.Normal, TextWrapping = TextWrapping.Wrap };
        Cards.Children.Add(label);
        return label;
    }

    private void Section(string text)
    {
        var label = Line(text, "Mint", true);
        label.Margin = new Thickness(0,14,0,4);
        label.FontSize = 16;
    }

    private void Link(string text, Func<Task> click)
    {
        var button = new Button { Content = text, HorizontalAlignment = HorizontalAlignment.Left };
        button.Click += async (_, _) => await Display(History, click);
        Cards.Children.Add(button);
    }

    private async Task Display(Button view, Func<Task> show)
    {
        if (!Controls.IsEnabled || lifetime.IsCancellationRequested) return;
        Controls.IsEnabled = Cards.IsEnabled = false;
        Cards.Children.Clear();
        Scroller.ScrollToTop();
        StageControls.Visibility = view == Estimate ? Visibility.Visible : Visibility.Collapsed;
        foreach (Button button in new[] { Estimate, Windows, History }.Concat(Stages.Children.OfType<Button>()))
        {
            bool chosen = button == view || button.Tag?.ToString() == stage;
            button.Foreground = ColorOf(chosen ? "Mint" : "Ink");
            button.BorderBrush = ColorOf(chosen ? "Mint" : "Line");
        }
        StateLine.Text = "正在讀取本機資料…";
        Position.Text = "";
        try { await show(); }
        catch (Exception ex) when (!lifetime.IsCancellationRequested)
        {
            Cards.Children.Clear();
            StateLine.Text = "無法顯示這次資料。沒有派送模型。";
            Line(ex.Message, "Gold");
        }
        catch (Exception) when (lifetime.IsCancellationRequested) { }
        finally
        {
            if (!lifetime.IsCancellationRequested) Controls.IsEnabled = Cards.IsEnabled = true;
        }
    }

    private async void Start(object sender, RoutedEventArgs e) => await EstimateAt(null);
    private void JumpToAnchor(object sender, RoutedEventArgs e) =>
        Cards.Children.OfType<TextBlock>().FirstOrDefault(item => item.Name == "CurrentAnchor")?.BringIntoView();

    private async void ChangeStage(object sender, RoutedEventArgs e)
    {
        stage = (string)((Button)sender).Tag;
        await EstimateAt(where?["cursor"]);
    }

    private async void Navigate(object sender, RoutedEventArgs e) =>
        await EstimateAt(sender == ResetFocus ? null : where?[(string)((Button)sender).Tag]);

    private async void OpenView(object sender, RoutedEventArgs e)
    {
        if (sender == History) await Display(History, () => HistoryList(0));
        else if (sender == Windows) await Display(Windows, LongPlan);
        else await EstimateAt(where?["cursor"]);
    }
}

