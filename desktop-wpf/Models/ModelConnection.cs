using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;

namespace Workshop.Desktop;

internal sealed record CatalogModel(ModelOption Option, string[] Levels, string Default);

internal sealed class ModelConnection(CoreHost host)
{
    internal static string Read(JsonElement obj, string key) =>
        obj.ValueKind == JsonValueKind.Object && obj.TryGetProperty(key, out var v) &&
        v.ValueKind == JsonValueKind.String ? v.GetString()! : "";

    private static bool Flag(JsonElement obj, string key) =>
        obj.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.True;

    internal static CatalogModel[] ParseCatalog(ModelRole role, JsonElement result, string catalogKey = "")
    {
        if (role.Subscription && !Flag(result, "logged_in"))
            throw new InvalidOperationException(role.Key == "codex"
                ? "請按「登入 Codex」授權工房專用環境。桌面版的登入狀態不會自動帶入。"
                : "尚未確認登入。請確認已安裝官方 CLI，登入後再取得清單。");
        var models = new Dictionary<string, CatalogModel>();
        foreach (var item in result.GetProperty("models").EnumerateArray())
        {
            string id = Read(item, "id"), name = Read(item, "name");
            if (string.IsNullOrWhiteSpace(id) || !role.AllowedModel(id) ||
                catalogKey.Length > 0 && id.Contains(catalogKey, StringComparison.Ordinal) ||
                !role.Api && !role.Dedicated && !role.AllowedModel(name)) continue;
            if (role.Api || name.Length > 200 || name.Any(char.IsControl)) name = "";
            // The OpenAI model list provides IDs, not a reliable effort capability list.
            var levels = new List<string>(role.OpenAiLevels(id));
            if (role.Subscription && item.TryGetProperty("efforts", out var options) && options.ValueKind == JsonValueKind.Array)
                foreach (var level in options.EnumerateArray())
                {
                    string value = level.ValueKind == JsonValueKind.String ? level.GetString()! : Read(level, "reasoningEffort");
                    if (value != "auto" && ModelRole.ValidLevel(value) && !levels.Contains(value)) levels.Add(value);
                }
            var label = name == "" || name == id ? id : name + " · " + id;
            models[id] = new(new(id, label), levels.ToArray(), role.Subscription ? Read(item, "default_effort") : "");
        }
        return models.Values.ToArray();
    }

    internal async Task<(CatalogModel[] Models, string Status)> Catalog(ModelRole role, CancellationToken token)
    {
        if (role.Native && role.Secret.Length == 0)
            throw new InvalidOperationException("請先填入本角色的 API Key。");
        var body = role.Profile();
        token.ThrowIfCancellationRequested();
        bool useWindows = role.OfficialOpenAi && role.Secret.Length == 0;
        var key = useWindows ? OpenAiTestCredential.Read() : role.Secret;
        if (role.Api && key.Length > 0) body["api_key"] = key;
        var reply = await host.CallAsync("POST", "/models", body, token);
        var list = ParseCatalog(role, reply, key);
        string status = role.Dedicated ? Read(reply, "status") switch
        {
            "offline" => "本機服務未啟動。查詢不會載入模型。",
            "idle" => "本機服務已開啟，尚未載入模型。",
            "loading" => "正在載入模型，請稍後重查。",
            "ready" => "本機服務已載入指定模型。",
            _ => "無法確認本機服務。"
        } : (role.Subscription ? "已登入。" : "") + $"此角色可選 {list.Length} 個模型。" +
            (role.Model.Length > 0 && !list.Any(m => m.Option.Id == role.Model)
                ? role.Api ? "清單不含目前的模型 ID，已保留輸入值。" : "清單不含原選擇，請重新選取。" : "");
        return (list, useWindows ? "已使用 Windows 測試金鑰。" + status : status);
    }

    internal async Task<string[]> Test(ModelRole role, Action<string> report, CancellationToken token)
    {
        if (!role.Dedicated) throw new InvalidOperationException("僅能測試本機專用模型。");
        // Even if the window closes during submission, obtain the ticket and cancel it.
        using var submit = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        var response = await host.CallAsync("POST", "/models/test", role.Profile(), submit.Token);
        var id = Read(response, "id");
        if (!Regex.IsMatch(id, @"\A[0-9a-f]{32}\z")) throw new InvalidOperationException("未取得本機測試識別碼。");
        var path = "/models/test/" + id;
        bool done = false;
        try
        {
            while (true)
            {
                token.ThrowIfCancellationRequested();
                var state = await host.CallAsync("GET", path, null, token);
                token.ThrowIfCancellationRequested();
                done = Flag(state, "done");
                if (done)
                {
                    if (Read(state, "state") != "passed")
                        throw new InvalidOperationException("本機測試未通過，請確認既有權重、服務與可用資源。");
                    report("推論通過　" + Read(state, "message"));
                    if (role.Id != "reference") return [];
                    return state.GetProperty("efforts").EnumerateArray().Select(x => x.GetString() ?? "")
                        .Where(v => v is "on" or "off").Distinct().ToArray();
                }
                report(Read(state, "message"));
                await Task.Delay(500, token);
            }
        }
        finally
        {
            if (!done)
            {
                using var stop = new CancellationTokenSource(TimeSpan.FromSeconds(5));
                try { await host.CallAsync("POST", path + "/cancel", new { }, stop.Token); }
                catch (Exception) { /* Core may already be shutting down. */ }
            }
        }
    }

    internal static Uri ApprovedUrl(string raw, bool google)
    {
        if (!Uri.TryCreate(raw, UriKind.Absolute, out var uri) || uri.Scheme != "https" ||
            !uri.IsDefaultPort || uri.UserInfo.Length > 0 || !uri.IsWellFormedOriginalString() ||
            (google ? uri.Host != "accounts.google.com" || uri.AbsolutePath is not ("/o/oauth2/auth" or "/o/oauth2/v2/auth")
                    : uri.Host is not ("auth.openai.com" or "chatgpt.com")))
            throw new InvalidOperationException("登入網址不在允許的官方網域，已停止操作。");
        return uri;
    }

    private static void OpenOfficial(string raw, bool google, CancellationToken token)
    {
        var uri = ApprovedUrl(raw, google);
        token.ThrowIfCancellationRequested();
        using var browser = Process.Start(new ProcessStartInfo(uri.AbsoluteUri) { UseShellExecute = true });
    }

    internal async Task Codex(Action<string> report, CancellationToken token)
    {
        var result = await host.CallAsync("POST", "/codex/login", new { }, token);
        if (Flag(result, "logged_in")) return;
        OpenOfficial(Read(result, "url"), false, token);
        report("請在瀏覽器登入工房專用的 Codex。完成後會重新取得模型。");
        do { await Task.Delay(2000, token); }
        while (!Flag(await host.CallAsync("GET", "/codex/status", null, token), "logged_in"));
    }

    // The CLI may emit a URL split across chunks, without a trailing newline.
    // Drain both streams for its entire lifetime. Neither is written to a log.
    private static async Task Drain(StreamReader reader, TaskCompletionSource<string> link, CancellationToken token)
    {
        char[] chunk = new char[2048];
        var pending = "";
        int read;
        while ((read = await reader.ReadAsync(chunk.AsMemory(), token)) > 0)
        {
            if (link.Task.IsCompleted) continue;
            pending += new string(chunk, 0, read);
            if (pending.Length > 32768) pending = pending[^32768..];
            var match = Regex.Match(pending, @"https://accounts\.google\.com/[^\s\x1b]+(?=[\s\x1b])");
            if (!match.Success) continue;
            link.TrySetResult(match.Value);
            pending = "";
        }
    }

    internal async Task Antigravity(Func<Task<string>> requestCode, CancellationToken token)
    {
        var cli = Path.Combine(host.CoreRoot, ".runtime", "agy", "agy.exe");
        if (!File.Exists(cli)) throw new InvalidOperationException("找不到 Antigravity CLI，請確認安裝內容。");
        var start = new ProcessStartInfo(cli)
        {
            WorkingDirectory = host.CoreRoot, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardInputEncoding = new UTF8Encoding(false), StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8, ArgumentList = { "acp", "--login" }
        };
        using var job = new OwnedJob();
        using var child = Process.Start(start) ?? throw new InvalidOperationException("無法開啟 Antigravity CLI。");
        try { job.Attach(child); }
        catch
        {
            if (!child.HasExited) child.Kill(true);
            throw;
        }
        using var lifetime = CancellationTokenSource.CreateLinkedTokenSource(token);
        var link = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
        var pipes = Task.WhenAll(Drain(child.StandardOutput, link, lifetime.Token), Drain(child.StandardError, link, lifetime.Token));
        var exit = child.WaitForExitAsync(token);
        try
        {
            if (await Task.WhenAny(exit, link.Task) == link.Task)
            {
                OpenOfficial(await link.Task, true, token);
                var input = requestCode();
                if (await Task.WhenAny(exit, input) == input)
                {
                    var code = await input;
                    token.ThrowIfCancellationRequested();
                    await child.StandardInput.WriteAsync((code + "\n").AsMemory(), token);
                    await child.StandardInput.FlushAsync(token);
                }
            }
            await exit;
            if (child.ExitCode != 0) throw new InvalidOperationException("登入未完成或授權碼失效，請重新登入。");
        }
        finally
        {
            lifetime.Cancel();
            job.Dispose();
            try { await pipes; }
            catch (Exception e) when (e is IOException or OperationCanceledException or ObjectDisposedException) { }
        }
    }
}
