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
        CheckPlannedRoles();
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

internal sealed partial class CoreHost
{
    internal const string Fake = "sample-credential-451";
    internal string CoreRoot => throw new InvalidOperationException("離線測試禁止啟動 CLI");
    internal JsonObject? Submitted { get; private set; }
    internal Task<JsonElement> CallAsync(string method, string path, object? body, CancellationToken token)
    {
        if (method != "POST" || path != "/models") throw new InvalidOperationException("未預期的連線");
        Submitted = (JsonObject)body!;
        return Task.FromResult(JsonSerializer.SerializeToElement(new
        {
            models = new object[]
            {
                new { id = "catalog-example", name = Fake, efforts = new[]{"high"}, default_effort = Fake },
                new { id = Fake }, new { id = "sk-ant-example" }, new { id = "qwen4" }
            }
        }));
    }
}
