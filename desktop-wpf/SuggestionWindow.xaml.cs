#nullable enable
using System;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;

namespace Workshop.Desktop;

internal sealed partial class SuggestionWindow : Window
{
    private readonly CoreHost host;
    private readonly string book;
    private readonly ModelSettings profiles;
    private readonly JsonObject? spec;
    private JsonObject? data;
    private bool sending;
    internal JsonObject? Applied { get; private set; }

    internal SuggestionWindow(CoreHost service, string id, ModelSettings settings, JsonObject? selection, JsonObject? result)
    {
        host = service;
        book = id;
        profiles = settings;
        spec = selection;
        data = result;
        InitializeComponent();
        Height = Math.Min(Height, SystemParameters.WorkArea.Height - 20);
        Closing += (_, e) => e.Cancel = sending;
    }

    internal static async Task<JsonObject> CallAsync(CoreHost client, string id, string operation, object body,
        CancellationToken token = default)
    {
        var response = await client.CallAsync("POST", $"/desktop/v1/books/{id}/{operation}",body,token);
        if (response.GetProperty("api_version").GetInt32() != 1 || response.GetProperty("book_id").GetString() != id
            || response.GetProperty("operation").GetString() != operation)
            throw new InvalidOperationException("回執與本次操作不符，請重新核對。");
        return JsonNode.Parse(response.GetProperty("data").GetRawText())!.AsObject();
    }

    internal static Task<JsonObject> ReadAsync(CoreHost host,string id,CancellationToken token) =>
        CallAsync(host,id,"suggestion",new { api_version = 1 },token);

    private async void Load(object sender,RoutedEventArgs args)
    {
        try
        {
            if (spec != null)
            {
                BeforeTitle.Text = "只替換選取範圍";
                Before.Text = spec["before"]!.ToString();
                AfterTitle.Visibility = After.Visibility = Visibility.Collapsed;
                data = await PlanAsync();
                if (!IsLoaded) return;
                var backend = data["backend"]!.ToString();
                var service = ModelRole.DestinationLabel(backend, data["endpoint"]!.ToString());
                string effort = ModelRole.IsNative(backend) ? "" : $"　·　{data["effort"]}";
                Model.Text = $"長篇理解模型　{data["model"]}{effort}\n{service}";
                Info.Text = "送出這個區塊的原文、現稿、選文、修正要求及適用的前文和詞條。" +
                    (ModelRole.MeteredApi(spec["profile"]) ? "API 可能按量計費，與訂閱分開。" : "可能使用訂閱或 API 額度。") +
                    "回覆後由你比較與採用。";
                if (profiles.AddCredential(null, "understanding", spec["profile"]) != null)
                    Info.Text += " 這次會使用 Windows 測試金鑰。";
                Input.Visibility = SendSuggestion.Visibility = Visibility.Visible;
                SendSuggestion.Content = "送出重譯";
                RequestText.Focus();
                return;
            }
            var state = data!["state"]!.ToString();
            bool running = state == "running";
            Heading.Text = state switch
            {
                "running" => "局部重譯中", "stale" => "稿件已更新，無法套用舊建議", "ready" => "比較重譯建議",
                "unchanged" => "模型保留原句", "name_conflict" => "新稱呼有分歧，請先核對",
                _ => "未收到可用的重譯結果"
            };
            Model.Text = $"第 {data["chapter"]!.GetValue<int>() + 1} 章　·　{data["model"]}　·　派送 {data["dispatches"]} 次　·　Token {data["tokens"]?.ToString() ?? "未知"}";
            if (data["before"] == null) Comparison.Visibility = Visibility.Collapsed;
            Before.Text = data["before"]?.ToString();
            After.Text = data["after"]?.ToString();
            Info.Text = running ? "可返回編輯。收到建議時只更新工具列，不會自動換稿。停止後仍可能計費。" :
                data["unresolved"]!.GetValue<int>() > 0 ? "尚有未確認的派送。請先核對，關閉提示不會重送。" :
                state == "ready" ? "採用只替換這一處，回到原句後可以復原。" : "現稿未變更。";
            DismissSuggestion.Content = running ? "停止這次重譯" : state == "ready" ? "駁回並保留現稿" : "關閉這則提示";
            DismissSuggestion.Visibility = Visibility.Visible;
            SendSuggestion.Content = "採用這一處";
            SendSuggestion.Visibility = state == "ready" ? Visibility.Visible : Visibility.Collapsed;
        }
        catch (Exception ex) { Feedback.Text = profiles.SafeMessage(ex.Message); }
    }

    private async Task<JsonObject> PlanAsync()
    {
        var preview = await CallAsync(host,book,"suggestion",new { api_version = 1, spec });
        ModelRole.VerifySuggestion(spec!["profile"]!, preview);
        return preview;
    }
    private async void Send(object sender,RoutedEventArgs args) => await SubmitAsync(spec != null ? "suggest" : "adopt");
    private async void Dismiss(object sender,RoutedEventArgs args) => await SubmitAsync("dismiss");

    private async Task SubmitAsync(string action)
    {
        if (sending || data == null) return;
        sending = true;
        Buttons.IsEnabled = Input.IsEnabled = false;
        try
        {
            if (data["state"]?.ToString() == "running")
                await host.CallAsync("POST",$"/jobs/{data["job_id"]}/action",new { action = "cancel" },CancellationToken.None);
            else
            {
                var keys = new JsonObject();
                if (spec != null)
                {
                    if (RequestText.Text != spec["instruction"]!.ToString())
                    {
                        spec["instruction"] = RequestText.Text;
                        data = await PlanAsync();
                    }
                    profiles.AddCredential(keys, "understanding", spec["profile"]);
                }
                var command = Guid.NewGuid().ToString("N");
                JsonObject receipt;
                try
                {
                    receipt = await CallAsync(host,book,"confirm",new
                    {
                        api_version = 1, action, command_id = command, api_keys = keys,
                        preview_revision = data["preview_revision"]!.ToString(),
                        spec = spec ?? new JsonObject { ["suggestion_id"] = data["suggestion_id"]!.ToString() }
                    });
                }
                catch (InvalidOperationException)
                {
                    receipt = await CallAsync(host,book,"receipt",new { api_version = 1, command_id = command });
                    if (receipt["state"]?.ToString() is not ("accepted" or "saved")) throw;
                }
                if (receipt["command_id"]?.ToString() != command ||
                    receipt["state"]?.ToString() != (action == "suggest" ? "accepted" : "saved"))
                    throw new InvalidOperationException("請先查詢原回執，避免重複操作。");
                if (action == "adopt") Applied = receipt;
            }
            sending = false;
            DialogResult = true;
        }
        catch (Exception ex)
        {
            sending = false;
            Feedback.Text = profiles.SafeMessage(ex.Message);
            SendSuggestion.IsEnabled = DismissSuggestion.IsEnabled = false;
            Buttons.IsEnabled = true;
        }
    }
}
