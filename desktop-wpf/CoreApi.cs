using System;
using System.Net.Http;
using System.Net.Http.Json;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;

namespace Workshop.Desktop;

// A local validation refusal is distinct from a timeout after a write.
internal sealed class CoreRefusal(string message) : InvalidOperationException(message);

internal sealed partial class CoreHost
{
    internal string LibraryRoot => libraryRoot;
    private const string Key = "[a-f0-9]{32}";
    private static readonly Regex ReadRoutes = new(
        $@"\A/(?:library/series(?:/{Key}(?:/sources)?)?|codex/status|models/test/{Key}|books/{Key}/(?:hierarchy|desktop-work|layout)|editions/{Key}/file|imports/(?:{Key}|batches/{Key}(?:/entries/{Key}(?:/paragraphs\?section={Key})?)?))\z");
    private static readonly Regex WriteRoutes = new(
        $@"\A/(?:library/series/(?:new|{Key})/sources|library/series/{Key}/sources/(?:alignment|paragraphs|reference/(?:page|preview|start|runs|batches|items|detail|usage|lookup))|imports/batches/{Key}/entries/{Key}/source-preview|books/{Key}/native-lookup|models(?:/test(?:/{Key}/cancel)?)?|codex/login|imports(?:/{Key}/cancel|/batches(?:/{Key}/(?:publish|cancel))?)?|desktop/v1/books/{Key}/(?:snapshot|workflow|confirm|receipt|correction|draft|suggestion|events)|books/{Key}/(?:native-review|native-knowledge|native-publication|context-preview|analysis-preview|context-history|editions)|(?:books|editions)/{Key}/native-reader|books/{Key}/dispatches/{Key}/recover|books/{Key}/pipeline/{Key}/action|jobs/{Key}/action)\z");

    // POST requests are deliberately never retried. For ambiguous confirmations
    // the caller queries the durable command receipt using the original id.
    internal async Task<JsonElement> CallAsync(string method, string path, object? body, CancellationToken token)
    {
        if (!((method == "GET" && body == null && ReadRoutes.IsMatch(path)) ||
              (method == "POST" && WriteRoutes.IsMatch(path))))
            throw new InvalidOperationException("原生介面不支援此操作。");
        HttpClient http;
        lock (gate)
        {
            if (!connected || shutdown != null || child!.HasExited) throw new CoreHostException("core_exited");
            http = client!;
        }
        using var request = new HttpRequestMessage(method == "GET" ? HttpMethod.Get : HttpMethod.Post, path);
        if (method == "POST") request.Content = JsonContent.Create(body ?? new { }, options: Json);
        try
        {
            using var response = await http.SendAsync(request, token).ConfigureAwait(false);
            using var stream = await response.Content.ReadAsStreamAsync(token).ConfigureAwait(false);
            using var document = await JsonDocument.ParseAsync(stream, cancellationToken: token).ConfigureAwait(false);
            var root = document.RootElement;
            if (!response.IsSuccessStatusCode)
            {
                string? reason = root.ValueKind == JsonValueKind.Object && root.TryGetProperty("error", out var text)
                    && text.ValueKind == JsonValueKind.String ? text.GetString() : null;
                if (string.IsNullOrWhiteSpace(reason) || reason.Length > 500 ||
                    Regex.IsMatch(reason, @"(?i)bearer\s|authorization|api[_ -]?key\s*[:=]|token\s*[:=]|https?://\S+\?"))
                    reason = "核心拒絕了這項操作，請重新檢查設定和工作狀態。";
                if ((int)response.StatusCode is 400 or 403 or 404 or 409 or 422)
                    throw new CoreRefusal(reason);
                throw new InvalidOperationException(reason);
            }
            return root.Clone();
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested) { throw; }
        catch (Exception ex) when (ex is HttpRequestException or OperationCanceledException or JsonException or System.IO.IOException)
        {
            throw new InvalidOperationException(method == "POST"
                ? "未收到完整回覆，請先核對工作紀錄，切勿重複送出。"
                : "暫時無法讀取資料，請重新檢查連線。");
        }
    }
}
