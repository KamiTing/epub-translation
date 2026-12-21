using System.Text.Json;
using System.Text.Json.Nodes;

namespace Workshop.Desktop;

internal static partial class Program
{
    private static void Refuses(Action action)
    {
        try { action(); }
        catch (Exception e) when (e is InvalidOperationException or JsonException) { return; }
        throw new InvalidOperationException("預期拒絕無效的模型設定或金鑰");
    }

    private static async Task CheckModelServices()
    {
        var roles = ModelRole.Defaults();
        Check(roles.Select(r => r.Key).SequenceEqual(["sakura","codex","antigravity","basalt"]),
            "四角色預設不可改變");
        Check(roles[3].Options.Length == 1 && roles[3].LocalOnly, "提取只允許本機 Basalt");
        Refuses(() => roles[3].Use("gemini"));
        foreach (var role in roles.Take(3))
        {
            foreach (var (backend, protocol, address) in new[]
            {
                ("gemini", "gemini_generate_content", "https://generativelanguage.googleapis.com/v1beta"),
                ("anthropic", "anthropic_messages", "https://api.anthropic.com/v1")
            })
            {
                role.Use(backend);
                Check(role.Native && !role.Subscription && role.Api && !role.LocalOnly &&
                    role.Label.Contains("API Key") && role.Output == "legacy", "原生 API 設定有誤");
                Refuses(() => role.ConnectTo(address, true));
                Refuses(() => role.ConnectTo("https://other.invalid/v1", false));
                Refuses(role.UseOpenAiAddress);
                var host = new CoreHost();
                var connection = new ModelConnection(host);
                bool blocked = false;
                try { await connection.Catalog(role, CancellationToken.None); }
                catch (InvalidOperationException) { blocked = true; }
                Check(blocked && host.Submitted == null, "不可無金鑰查詢原生 API");
                role.Secret = CoreHost.Fake;
                var (catalog, _) = await connection.Catalog(role, CancellationToken.None);
                var request = host.Submitted!;
                Check(request["api_key"]!.ToString() == CoreHost.Fake && request["protocol"]!.ToString() == protocol &&
                    request["base_url"]!.ToString() == address && request["backend"]!.ToString() == backend,
                    "清單應使用指定原生協定、網址與暫用金鑰");
                Check(catalog.Length == 1 && catalog[0].Option.Label == "catalog-example" &&
                    catalog[0].Levels.Length == 0 && catalog[0].Default == "", "清單不得顯示金鑰或提供思考檔位");
                role.SelectModel(catalog[0].Option.Id);
                foreach (var bad in new[] { "../id", "a..b", "x?q", "x#f", "x\ny", "Qwen4",
                    "prefix-" + CoreHost.Fake, "sk-ant-example", "AIza000000000000", "sk-proj-example" })
                    Refuses(() => role.SelectModel(bad));
                role.SelectModel("manual-example.v1");
                var profile = role.Profile();
                Check(!profile.ToJsonString().Contains(CoreHost.Fake) && !profile.ContainsKey("api_key") &&
                      profile["output_contract"]!.ToString() == "json", "持久設定僅可含非機密欄位");
                var restored = role.Copy();
                restored.Restore(JsonSerializer.SerializeToElement(profile));
                Check(restored.Secret == "" && JsonNode.DeepEquals(profile, restored.Profile()), "還原不得保留金鑰");
                Refuses(() => restored.AddCredential(new(), profile));
                foreach (var (key, value) in new[]{("protocol", "openai_chat"), ("model", "different"),
                    ("base_url", "https://other.invalid/v1"), ("profile_role", "reference"), ("api_key", CoreHost.Fake)})
                {
                    var changed = profile.DeepClone().AsObject();
                    changed[key] = value;
                    Refuses(() => role.AddCredential(new(), changed));
                    if (key != "model") Refuses(() => restored.Copy().Restore(JsonSerializer.SerializeToElement(changed)));
                }
                if (role.Id == "understanding")
                {
                    var suggestion = new JsonObject { ["backend"] = backend, ["endpoint"] = address,
                        ["model"] = role.Model, ["effort"] = "auto" };
                    ModelRole.VerifySuggestion(profile, suggestion);
                    suggestion["endpoint"] = "https://other.invalid/v1";
                    Refuses(() => ModelRole.VerifySuggestion(profile, suggestion));
                }
                profile.Remove("task");
                var keys = new JsonObject();
                role.AddCredential(keys, profile);
                Check(keys.Count == 1 && keys[role.Id]!.ToString() == CoreHost.Fake, "限相符的原角色借用金鑰");
                role.Output = "structured";
                Check(role.Profile()["output_contract"]!.ToString() == "schema", "結構化輸出");
                Refuses(() => role.AddCredential(new(), profile));
                role.Output = "plain";
                if (role.Id == "translation") Check(role.Profile()["output_contract"]!.ToString() == "lines", "純文字初譯");
                else Refuses(() => role.Profile());
                role.Output = "legacy";
                role.Effort = "high";
                Refuses(() => role.Profile());
                role.Use("chat");
                Check(role.Secret == "" && role.Model == "" && role.LocalOnly, "改服務應清除金鑰與原模型");
                Refuses(() => role.AddCredential(new(), profile));
                await connection.Catalog(role, CancellationToken.None);
                Check(!host.Submitted!.ContainsKey("api_key"), "相容服務應可無金鑰查詢");
            }
        }
        foreach (var service in new[] { "chat", "responses" })
        {
            var role = roles[0];
            role.Use(service);
            var local = role.Profile();
            Check(role.LocalOnly && !ModelRole.MeteredApi(local), "相容服務預設僅本機");
            role.Secret = CoreHost.Fake;
            role.SelectModel("local-example");
            role.UseOpenAiAddress();
            Check(role.Endpoint == "https://api.openai.com/v1" && !role.LocalOnly && role.Key == service &&
                role.Model == "" && role.Secret == "" && ModelRole.MeteredApi(role.Profile()),
                "官方網址捷徑必須重設模型／金鑰並保留協定");
            role.Secret = CoreHost.Fake;
            role.SelectModel("remote-example");
            var keys = new JsonObject();
            role.AddCredential(keys, local);
            Check(keys.Count == 0, "不可將官方金鑰交給其他相容端點");
            role.ConnectTo("https://custom.invalid/v1", false);
            Check(role.Secret == "" && role.Model == "", "仍可改用自訂服務，清除原金鑰和模型");
        }
        Check(OpenAiTestCredential.Reads == 0, "原生與本機流程不應讀取 Windows 測試金鑰");
        await CheckOpenAiTestKey();
        CheckPlannedRoles();
    }

    private static async Task CheckOpenAiTestKey()
    {
        foreach (var role in ModelRole.Defaults().Take(3))
        foreach (var service in new[] { "chat", "responses" })
        {
            int reads = OpenAiTestCredential.Reads;
            var host = new CoreHost();
            var connection = new ModelConnection(host);
            role.Use(service);
            role.UseOpenAiAddress();
            role.SelectModel("example-model");
            var profile = role.Profile();
            Check(role.OfficialOpenAi && !role.UseWindowsTestKey, "官方服務不可預勾派送授權");
            Refuses(() => role.AddCredential(null, profile));
            Refuses(() => role.AddCredential(new(), profile));
            Check(OpenAiTestCredential.Reads == reads, "選擇服務、預覽與未授權派送不得讀取金鑰");

            var (models, status) = await connection.Catalog(role, CancellationToken.None);
            Check(OpenAiTestCredential.Reads == ++reads && host.Submitted!["api_key"]!.ToString() == OpenAiTestCredential.Fake &&
                models.Single().Option.Id == "catalog-example" && status.Contains("Windows") &&
                !status.Contains(OpenAiTestCredential.Fake) && role.Secret == "" && !role.UseWindowsTestKey,
                "清單限本次使用 Windows 金鑰，不可顯示、回填或自動允許派送");
            Refuses(() => role.AddCredential(new(), profile));

            role.UseWindowsTestKey = true;
            Check(JsonNode.DeepEquals(profile, role.Profile()), "派送授權不可存入設定或預覽");
            var restored = role.Copy();
            restored.Restore(JsonSerializer.SerializeToElement(profile));
            Check(!restored.UseWindowsTestKey && restored.Secret == "", "重開時不可保留授權");
            Check(role.AddCredential(null, profile), "預覽需標示此角色派送使用 Windows 測試金鑰");
            var keys = new JsonObject();
            foreach (var (field, value) in new[] { ("model", "another"), ("protocol", "other"),
                ("profile_role", "reference"), ("output_mode", "legacy"), ("api_key", "unexpected") })
            {
                var mismatch = profile.DeepClone();
                mismatch[field] = value;
                Refuses(() => role.AddCredential(keys, mismatch));
            }
            var custom = profile.DeepClone();
            custom["base_url"] = "https://other.invalid/v1";
            Check(!role.AddCredential(keys, custom), "其他網址不應標示使用 Windows 金鑰");
            Check(OpenAiTestCredential.Reads == reads && keys.Count == 0, "預覽與不符的工作不應讀取或傳送金鑰");
            profile.Remove("task");
            Check(role.AddCredential(keys, profile), "派送金鑰來源應與預覽一致");
            Check(OpenAiTestCredential.Reads == ++reads && keys.Count == 1 &&
                keys[role.Id]!.ToString() == OpenAiTestCredential.Fake && role.Secret == "", "只允許相符且授權的角色派送");

            role.Secret = CoreHost.Fake;
            await connection.Catalog(role, CancellationToken.None);
            keys.Clear();
            Check(!role.AddCredential(null, profile) && !role.AddCredential(keys, profile),
                "手填金鑰不可標示成 Windows 金鑰");
            Check(OpenAiTestCredential.Reads == reads && keys[role.Id]!.ToString() == CoreHost.Fake &&
                host.Submitted!["api_key"]!.ToString() == CoreHost.Fake, "手填金鑰應優先於 Windows 金鑰");
            foreach (var endpoint in new[] { "https://api.openai.com.invalid/v1", "https://api.openai.com/v1/",
                "https://api.openai.com:8443/v1", "http://localhost:1234/v1" })
            {
                role.ConnectTo(endpoint, endpoint.StartsWith("http:"));
                Check(!role.OfficialOpenAi && !role.UseWindowsTestKey && role.Secret == "", "變更網址必須清空金鑰與授權");
                Refuses(() => role.AddCredential(new(), profile));
                await connection.Catalog(role, CancellationToken.None);
                Check(OpenAiTestCredential.Reads == reads && !host.Submitted!.ContainsKey("api_key"),
                    "近似網址或本機服務不可讀取或收到 Windows 金鑰");
            }
            role.UseOpenAiAddress();
            role.UseWindowsTestKey = true;
            role.Use("codex");
            Check(!role.OfficialOpenAi && !role.UseWindowsTestKey && !role.AddCredential(null, role.Profile()),
                "切換服務必須清空派送授權");
        }

        var official = ModelRole.Defaults()[0];
        official.Use("responses");
        official.UseOpenAiAddress();
        official.UseWindowsTestKey = true;
        var offline = new CoreHost();
        OpenAiTestCredential.Unavailable = true;
        try
        {
            bool blocked = false;
            try { await new ModelConnection(offline).Catalog(official, CancellationToken.None); }
            catch (OpenAiCredentialException) { blocked = true; }
            Check(blocked && offline.Submitted == null, "讀取失敗不得送出清單查詢");
            Refuses(() => official.AddCredential(new(), official.Profile()));
        }
        finally { OpenAiTestCredential.Unavailable = false; }
    }

    private static void CheckPlannedRoles()
    {
        static PlannedRoles Plan(string stage, string mode = "human", bool drafts = false, int calls = 0,
            string route = "ja", bool audit = true, bool recheck = true)
        {
            var item = new { chapter = 1, next_stage = stage, long_calls = calls,
                drafts = new { translate = drafts ? new[] { "unit" } : Array.Empty<string>() } };
            var preview = JsonSerializer.SerializeToNode(new { execution_plan = new[] { item },
                chapter_languages = new Dictionary<string,string> { ["1"] = route } });
            var policy = JsonSerializer.SerializeToNode(new { review_mode = mode, audit, recheck });
            return PlannedRoles.From(preview, policy);
        }
        Check(Plan("translate", drafts:true) == new PlannedRoles(true,false,false), "局部初譯只需初譯角色");
        Check(Plan("translate", drafts:true, calls:3) == new PlannedRoles(true,true,true), "從初譯接續的完整流程");
        Check(Plan("understand", audit:false,recheck:false) == new PlannedRoles(false,true,false), "人工精譯");
        Check(Plan("audit", recheck:false) == new PlannedRoles(false,false,true), "只審核");
        Check(Plan("recheck") == new PlannedRoles(false,true,false), "人工複查不再傳送審核金鑰");
        Check(Plan("recheck","machine") == new PlannedRoles(false,true,true) &&
            Plan("resolve","machine") == new PlannedRoles(false,true,true), "機器修正與再檢查");
        Check(!Plan("apply").Any && !Plan("done").Any &&
              !Plan("understand",drafts:true,route:"zh-Hans").Any, "無派送或中文轉換不得附帶金鑰");
    }
}

internal sealed class CoreHostException(string code) : Exception(code);

// CatalogCheck links selected sources only and cannot access Windows credentials.
internal sealed class OpenAiCredentialException() : InvalidOperationException("測試金鑰不存在");

internal static class OpenAiTestCredential
{
    internal const string BaseUrl = "https://api.openai.com/v1";
    internal const string Fake = "fictional-windows-test-value";
    internal static int Reads { get; private set; }
    internal static bool Unavailable { get; set; }
    internal static bool IsOfficial(string backend, string endpoint, bool localOnly) =>
        backend is "chat" or "responses" && endpoint == BaseUrl && !localOnly;
    internal static string Read()
    {
        Reads++;
        return Unavailable ? throw new OpenAiCredentialException() : Fake;
    }
}

internal sealed partial class CoreHost
{
    internal const string Fake = "sample-credential-451";
    internal string CoreRoot => throw new InvalidOperationException("離線測試禁止啟動 CLI");
    internal JsonObject? Submitted { get; private set; }
    internal Task<JsonElement> CallAsync(string method, string path, object? body, CancellationToken token)
    {
        if (method != "POST" || path != "/models") throw new InvalidOperationException("未預期的連線");
        Submitted = (JsonObject)body!;
        string echo = Submitted["api_key"]?.ToString() ?? Fake;
        return Task.FromResult(JsonSerializer.SerializeToElement(new
        {
            models = new object[]
            {
                new { id = "catalog-example", name = echo, efforts = new[]{"high"}, default_effort = echo },
                new { id = echo }, new { id = "prefix-" + echo }, new { id = "sk-ant-example" }, new { id = "qwen4" }
            }
        }));
    }
}
