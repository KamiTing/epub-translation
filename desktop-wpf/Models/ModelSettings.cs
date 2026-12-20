using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using System.Windows;

namespace Workshop.Desktop;

// Only the next job reads this per-library file. A resumed job belongs to the
// core's original snapshot. Credentials never enter either persisted profile.
internal sealed class ModelSettings
{
    private readonly CoreHost host;
    private readonly string file;
    private ModelRole[] roles;
    private string warning = "";

    internal ModelSettings(CoreHost host, string libraryRoot)
    {
        this.host = host;
        file = Path.Combine(libraryRoot, "wpf-models.json");
        roles = ModelRole.Defaults();
        if (!File.Exists(file)) return;
        try
        {
            using var document = JsonDocument.Parse(File.ReadAllBytes(file));
            foreach (var role in roles)
                role.Restore(document.RootElement.GetProperty(role.Id));
        }
        catch (Exception e) when (e is JsonException or IOException or UnauthorizedAccessException
            or InvalidOperationException or KeyNotFoundException or ArgumentException)
        {
            roles = ModelRole.Defaults();
            warning = "無法讀取上次設定，暫用正式預設。儲存後才會取代原檔。";
        }
    }

    internal JsonObject Profiles() => Export(roles);

    internal JsonObject Secrets()
    {
        var result = new JsonObject();
        foreach (var role in roles)
            if (role.Secret.Length > 0) result[role.Id] = role.Secret;
        return result;
    }

    internal string Summary => warning.Length > 0 ? warning :
        string.Join("　·　", roles.Select(r => $"{r.Title} {r.ShortSelection}"));

    internal bool Edit(Window owner)
    {
        var draft = roles.Select(r => r.Copy()).ToArray();
        var dialog = new ModelWindow(host, draft, warning, () => Save(draft)) { Owner = owner };
        if (dialog.ShowDialog() != true) return false;
        roles = draft;
        warning = "";
        return true;
    }

    private static JsonObject Export(ModelRole[] values)
    {
        var profiles = new JsonObject();
        foreach (var role in values) profiles[role.Id] = role.Profile();
        return profiles;
    }

    private void Save(ModelRole[] draft)
    {
        var data = Export(draft).ToJsonString(new JsonSerializerOptions { WriteIndented = true });
        var temp = file + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllText(temp, data);
            File.Move(temp, file, true);
        }
        finally { File.Delete(temp); }
    }
}

internal sealed record ModelOption(string Id, string Label)
{
    public override string ToString() => Label;
}

internal sealed class ModelRole
{
    private sealed record Service(string Label, string Backend, string Protocol,
        string Model = "", string Endpoint = "", string Output = "legacy");

    // Mirror demo/ui/modelProfiles.mjs. Basalt is reserved for extraction in WPF.
    private static readonly Dictionary<string, Service> Services = new()
    {
        ["sakura"] = new("Sakura 14B · NVFP4", "chat", "llama_completion",
            "sakura-14b-v2-nvfp4-fp8attn-q8embd.gguf", "http://127.0.0.1:8080/v1", "sakura"),
        ["galtransl"] = new("GalTransl 4B · Q6", "chat", "llama_completion",
            "galtransl", "http://127.0.0.1:18081/v1", "galtransl"),
        ["basalt"] = new("Basalt · Qwen4", "chat", "basalt_chat",
            "qwen4-mtp:128k", "http://127.0.0.1:11441/v1", "structured"),
        ["codex"] = new("Codex", "codex", "codex_mcp"),
        ["antigravity"] = new("Antigravity · ACP", "antigravity", "antigravity_acp", "gemini-4-neon"),
        ["chat"] = new("OpenAI 相容 Chat", "chat", "openai_chat", "", "http://127.0.0.1:1234/v1", "structured"),
        ["responses"] = new("OpenAI Responses", "responses", "openai_responses", "", "http://127.0.0.1:1234/v1", "structured"),
        ["external"] = new("外部 MCP · 手動領取", "external", "external_mcp", "antigravity"),
        ["convert"] = new("僅簡中轉繁", "convert", "local_text")
    };

    internal static ModelRole[] Defaults() =>
    [
        new("translation", "初譯", "Sakura 初譯、OpenCC 轉繁。簡中可在本機直接轉繁。",
            ["sakura", "galtransl", "codex", "antigravity", "chat", "responses", "external", "convert"]),
        new("understanding", "長篇理解／複查", "GPT-6.3-Astra Medium。複查共用長篇模型，可另選思考程度。",
            ["codex", "antigravity", "chat", "responses", "external"]),
        new("audit", "審核", "Gemini 4 Hydrogen Medium 首查。正式預設仍為 Gemini 4 Neon。",
            ["antigravity", "codex", "chat", "responses", "external"]),
        new("reference", "參考譯本提取", "Basalt · Qwen4 僅用於系列知識提取。須另選來源和段落，確認後才提取。",
            ["basalt"])
    ];

    private ModelRole(string id, string title, string candidate, string[] keys)
    {
        Id = id;
        Title = title;
        Candidate = candidate;
        Options = keys.Select(k => new ModelOption(k, Services[k].Label)).ToArray();
        Use(keys[0]);
    }

    internal string Id { get; }
    internal string Title { get; }
    internal string Candidate { get; }
    internal ModelOption[] Options { get; }
    internal string Key { get; private set; } = "";
    internal string Model { get; private set; } = "";
    internal string Endpoint { get; private set; } = "";
    internal string Secret { get; set; } = "";
    internal string Effort { get; set; } = "auto";
    internal string Recheck { get; set; } = "";
    internal string Conversion { get; set; } = "taiwan_phrases";
    internal string Output { get; set; } = "";
    internal bool LocalOnly { get; private set; }
    internal bool Subscription => Key is "codex" or "antigravity";
    internal bool Dedicated => Key is "sakura" or "galtransl" or "basalt";
    internal bool Api => Key is "chat" or "responses";
    internal string Label => Services[Key].Label;
    internal string ShortSelection => Api || Subscription ? Model.Length == 0 ? Label + "（未選模型）" : Model : Label;
    internal string Destination => Key switch
    {
        "convert" => "本機轉繁，無初譯模型。",
        "external" => "外部 MCP 手動領取，最多等候 20 分鐘。",
        "codex" or "antigravity" => "遠端服務，登入會開啟系統瀏覽器。",
        _ => (LocalOnly ? "僅本機　" : "允許遠端 HTTPS　") + Endpoint
    };

    internal ModelRole Copy() => (ModelRole)MemberwiseClone();

    internal void Use(string key)
    {
        if (!Options.Any(o => o.Id == key)) throw new InvalidOperationException("此角色不支援這項服務。");
        Key = key;
        var service = Services[key];
        Output = service.Output;
        ConnectTo(service.Endpoint, Dedicated || Api || key == "convert");
        SelectModel(service.Model);
    }

    internal void ConnectTo(string endpoint, bool local)
    {
        Endpoint = endpoint;
        LocalOnly = local;
        Secret = "";
        if (Api) SelectModel("");
    }

    internal void SelectModel(string id)
    {
        if (!AllowedModel(id)) throw new InvalidOperationException("請從此角色的服務清單選擇模型。");
        Model = id;
        Effort = "auto";
        Recheck = "";
    }

    internal bool AllowedModel(string id) =>
        id.Length <= 500 && !id.Any(char.IsControl) &&
        (Api || Subscription ? !Regex.IsMatch(id, @"qwen[ ._-]*4", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant)
            : id == Services[Key].Model);

    internal static bool ValidLevel(string level) => Regex.IsMatch(level, @"\A[A-Za-z0-9_-]{1,100}\z");

    internal void Validate()
    {
        if (Api)
        {
            if (!Uri.TryCreate(Endpoint, UriKind.Absolute, out var url) ||
                !url.IsWellFormedOriginalString() || url.Scheme is not ("https" or "http") ||
                Endpoint.IndexOfAny(['@', '?', '#', '\\']) >= 0 || url.UserInfo.Length != 0 ||
                url.Host.Length == 0 || url.Port == 0)
                throw new InvalidOperationException("請輸入有效的服務網址，不可包含帳密、查詢參數或片段。");
            if (url.Host is not ("localhost" or "127.0.0.1" or "[::1]") && (LocalOnly || url.Scheme != "https"))
                throw new InvalidOperationException("僅本機限用 localhost、127.0.0.1 或 [::1]。遠端服務須解除限制並使用 HTTPS。");
            if (Output is not ("legacy" or "structured") && !(Id == "translation" && Output == "plain"))
                throw new InvalidOperationException("此角色不支援選定的輸出格式。");
        }
        if (Conversion is not ("taiwan_phrases" or "glyphs" or "breeze" or "breeze_mixed"))
            throw new InvalidOperationException("請確認轉繁設定。");
        if (!ValidLevel(Effort) || !Subscription && Effort != "auto" && !(Key == "basalt" && Effort is "on" or "off")
            || Recheck.Length > 0 && (Id != "understanding" || !Subscription || !ValidLevel(Recheck)))
            throw new InvalidOperationException("請重新選擇此模型的思考程度。");
    }

    internal JsonObject Profile()
    {
        Validate();
        var s = Services[Key];
        var p = new JsonObject
        {
            ["backend"] = s.Backend, ["model"] = Model, ["base_url"] = Endpoint,
            ["local_only"] = LocalOnly, ["reasoning_effort"] = Effort, ["output_mode"] = Output,
            ["profile_role"] = Id, ["protocol"] = s.Protocol,
            ["prompt_template"] = Key == "convert" ? "local_text" : Id == "reference" ? "reference" :
                Id != "translation" ? "review" : Key == "sakura" ? "sakura_v2" : Key == "galtransl" ? "galtransl" : "draft",
            ["output_contract"] = Key == "convert" ? "text" :
                Output == "structured" ? "schema" : Output == "legacy" ? "json" : "lines"
        };
        if (Dedicated) p["service_kind"] = Key == "basalt" ? "basalt" : "llama_cpp";
        if (Key is "sakura" or "galtransl")
        {
            p["context_window_tokens"] = Key == "sakura" ? 4096 : 8192;
            p["output_reserve_tokens"] = Key == "sakura" ? 2048 : 4096;
        }
        if (Id == "translation")
        {
            p["conversion_policy"] = Conversion;
            p["draft_policy"] = "reuse";
            p["task"] = "translate";
        }
        if (Id is "understanding" or "audit")
        {
            p["max_source_chars"] = 80000;
            p["input_presentation"] = "markdown";
            p["instruction_role"] = "system";
            p["term_analysis"] = true;
            if (Recheck.Length > 0) p["recheck_effort"] = Recheck;
        }
        return p;
    }

    internal void Restore(JsonElement saved)
    {
        string Read(string key) => saved.GetProperty(key).GetString() ?? throw new JsonException();
        Use(Read("protocol") switch
        {
            "llama_completion" => Read("output_mode"), "basalt_chat" => "basalt", _ => Read("backend")
        });
        if (Api)
        {
            ConnectTo(Read("base_url"), saved.GetProperty("local_only").GetBoolean());
            Output = Read("output_mode");
        }
        SelectModel(Read("model"));
        Effort = Read("reasoning_effort");
        if (saved.TryGetProperty("recheck_effort", out _)) Recheck = Read("recheck_effort");
        if (Id == "translation") Conversion = Read("conversion_policy");
        // Never trust protocol overrides, extra fields or credentials from disk.
        if (!JsonElement.DeepEquals(saved, JsonSerializer.SerializeToElement(Profile()))) throw new JsonException();
    }
}
