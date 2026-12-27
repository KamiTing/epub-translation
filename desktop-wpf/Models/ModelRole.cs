using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace Workshop.Desktop;

internal sealed record ModelOption(string Id, string Label)
{
    public override string ToString() => Label;
}

internal sealed class ModelRole
{
    private sealed record Service(string Label, string Backend, string Protocol,
        string Model = "", string Endpoint = "", string Output = "legacy");

    // Basalt is reserved for extraction in WPF.
    private static readonly Dictionary<string, Service> Services = new()
    {
        ["sakura"] = new("Sakura 14B · NVFP4", "chat", "llama_completion",
            "sakura-14b-v2-nvfp4-fp8attn-q8embd.gguf", "http://127.0.0.1:8080/v1", "sakura"),
        ["galtransl"] = new("GalTransl 4B · Q6", "chat", "llama_completion",
            "galtransl", "http://127.0.0.1:18081/v1", "galtransl"),
        ["basalt"] = new("Basalt · Qwen4", "chat", "basalt_chat",
            "qwen4-mtp:128k", "http://127.0.0.1:11441/v1", "structured"),
        ["codex"] = new("Codex · 訂閱", "codex", "codex_mcp"),
        ["antigravity"] = new("Antigravity · ACP 訂閱", "antigravity", "antigravity_acp", "gemini-4-neon"),
        ["gemini"] = new("Google Gemini · API Key", "gemini", "gemini_generate_content",
            Endpoint: "https://generativelanguage.googleapis.com/v1beta"),
        ["anthropic"] = new("Anthropic Claude · API Key", "anthropic", "anthropic_messages",
            Endpoint: "https://api.anthropic.com/v1"),
        ["chat"] = new("OpenAI 相容 Chat · API Key", "chat", "openai_chat", "", "http://127.0.0.1:1234/v1", "structured"),
        ["responses"] = new("OpenAI Responses · API Key", "responses", "openai_responses", "", "http://127.0.0.1:1234/v1", "structured"),
        ["external"] = new("外部 MCP · 手動領取", "external", "external_mcp", "antigravity"),
        ["convert"] = new("僅簡中轉繁", "convert", "local_text")
    };

    internal static ModelRole[] Defaults() =>
    [
        new("translation", "初譯", "Sakura 初譯、OpenCC 轉繁。簡中可在本機直接轉繁。",
            ["sakura", "galtransl", "codex", "antigravity", "gemini", "anthropic", "chat", "responses", "external", "convert"]),
        new("understanding", "長篇理解／複查", "GPT-6.3-Astra Medium。複查共用長篇模型，可另選思考程度。",
            ["codex", "antigravity", "gemini", "anthropic", "chat", "responses", "external"]),
        new("audit", "審核", "Gemini 4 Hydrogen Medium 首查。正式預設仍為 Gemini 4 Neon。",
            ["antigravity", "codex", "gemini", "anthropic", "chat", "responses", "external"]),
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
    internal bool UseWindowsTestKey { get; set; }
    internal bool OfficialOpenAi => OpenAiTestCredential.IsOfficial(Key, Endpoint, LocalOnly);
    internal string[] OpenAiLevels(string model) => OfficialOpenAi ? OpenAiEfforts.Levels(model, Key) : [];
    internal string Effort { get; set; } = "auto";
    internal string Recheck { get; set; } = "";
    internal string Conversion { get; set; } = "taiwan_phrases";
    internal string Output { get; set; } = "";
    internal bool LocalOnly { get; private set; }
    internal bool Subscription => Key is "codex" or "antigravity";
    internal bool Dedicated => Key is "sakura" or "galtransl" or "basalt";
    internal static bool IsNative(string backend) => backend is "gemini" or "anthropic";
    internal bool Native => IsNative(Key);
    internal bool Api => Native || Key is "chat" or "responses";
    internal bool NeedsSelection => Key.Length == 0;
    internal string QwenWarning =>
        $"Qwen4 僅供參考譯本提取。請為「{Title}」重選模型或還原預設。儲存前保留原檔。";
    internal string Label => NeedsSelection ? "待重新選擇" : Services[Key].Label;
    internal string ShortSelection => Api || Subscription ? Model.Length == 0 ? Label + "（未選模型）"
        : Native ? Label + " · " + Model : Model : Label;
    internal string Destination => Key switch
    {
        "" => QwenWarning,
        "convert" => "本機轉繁，無初譯模型。",
        "external" => "外部 MCP 手動領取，最多等候 20 分鐘。",
        "codex" => "使用工房專用的 Codex 環境。首次使用請登入 ChatGPT 訂閱，背景工作與桌面聊天分開保存。",
        "antigravity" => "訂閱服務，登入會開啟系統瀏覽器。",
        _ when Native => "直接連線至 " + Endpoint + "，API 可能按量計費，與訂閱分開。",
        _ => LocalOnly ? "僅本機　" + Endpoint : "允許遠端 HTTPS　" + Endpoint + "，API 可能按量計費。"
    };

    internal ModelRole Copy() => (ModelRole)MemberwiseClone();

    internal static string DestinationLabel(string backend, string endpoint) => backend switch
    {
        "codex" or "antigravity" => Services[backend].Label,
        "external" => "外部 MCP", "convert" => "本機轉繁",
        "gemini" or "anthropic" => Services[backend].Label + "　" + endpoint,
        "chat" or "responses" => endpoint,
        _ => backend
    };

    internal static bool MeteredApi(JsonNode? profile) =>
        profile?["backend"]?.ToString() is "gemini" or "anthropic" or "chat" or "responses" &&
        profile["local_only"]?.GetValue<bool>() != true;

    internal static string EffortSummary(JsonNode? profile, bool includeRecheck = false)
    {
        if (profile == null) return "";
        var effort = profile["reasoning_effort"]?.ToString() ?? "auto";
        var recheck = profile["recheck_effort"]?.ToString() ?? "";
        if (OpenAiTestCredential.IsOfficial(profile["backend"]?.ToString() ?? "",
                profile["base_url"]?.ToString() ?? "", profile["local_only"]?.GetValue<bool>() ?? false))
        {
            static string Label(string value) => value == "auto" ? "自動" : value;
            var summary = " · 思考 " + Label(effort);
            if (includeRecheck) summary += " · 複查 " +
                (recheck.Length == 0 ? $"同長篇理解（{Label(effort)}）" : Label(recheck));
            return summary;
        }
        return (effort is not ("" or "auto") ? $" · {effort}" : "") +
            (includeRecheck && recheck.Length > 0 ? $" · 複查 {recheck}" : "");
    }

    // The core removes task from persisted translation profiles. Every other
    // field, including protocol, output mode and role, is part of the identity.
    // A null destination validates a preview without fetching any credential.
    // Return true only when this dispatch uses the Windows test key.
    internal bool AddCredential(JsonObject? keys, JsonNode? effective)
    {
        var backend = effective?["backend"]?.ToString() ?? "";
        if (!IsNative(backend) && backend is not ("chat" or "responses")) return false;
        var current = Api ? Profile() : null;
        if (Id == "translation" && effective!["task"] == null) current?.Remove("task");
        bool matches = current != null && JsonNode.DeepEquals(current, effective);
        bool official = OpenAiTestCredential.IsOfficial(backend, effective!["base_url"]?.ToString() ?? "",
            effective["local_only"]?.GetValue<bool>() ?? false);
        if (IsNative(backend) || official)
        {
            if (!matches)
                throw new InvalidOperationException($"請先將「{Title}」還原為預覽中的原工作設定，再確認金鑰。");
            if (official && Secret.Length == 0 && !UseWindowsTestKey)
                throw new InvalidOperationException($"請在模型設定的「{Title}」填入 OpenAI API Key，或勾選允許派送使用 Windows 測試金鑰（可能計費），再重新預覽。");
            if (IsNative(backend) && Secret.Length == 0)
                throw new InvalidOperationException($"請在模型設定的「{Title}」填入 {Label}，再重新預覽。");
        }
        if (!matches) return false;
        bool useWindows = official && UseWindowsTestKey && Secret.Length == 0;
        if (keys != null)
        {
            if (useWindows) keys[Id] = OpenAiTestCredential.Read();
            else if (Secret.Length > 0) keys[Id] = Secret;
        }
        return useWindows;
    }

    internal static void VerifySuggestion(JsonNode profile, JsonNode preview)
    {
        if (!JsonNode.DeepEquals(profile["backend"], preview["backend"]) ||
            !JsonNode.DeepEquals(profile["model"], preview["model"]) ||
            !JsonNode.DeepEquals(profile["base_url"], preview["endpoint"]) ||
            !JsonNode.DeepEquals(profile["reasoning_effort"], preview["effort"]))
            throw new InvalidOperationException("預覽的服務與長篇理解設定不符，請重新確認。");
    }

    internal void Use(string key)
    {
        if (!Options.Any(o => o.Id == key)) throw new InvalidOperationException("此角色不支援這項服務。");
        Key = key;
        var service = Services[key];
        Output = service.Output;
        ConnectTo(service.Endpoint, Dedicated || Api && !Native || key == "convert");
        SelectModel(service.Model);
    }

    internal void ConnectTo(string endpoint, bool local)
    {
        if (Native && (local || endpoint != Services[Key].Endpoint))
            throw new InvalidOperationException("原生 API 僅能使用固定的官方 HTTPS 網址。");
        Endpoint = endpoint;
        LocalOnly = local;
        Secret = "";
        UseWindowsTestKey = false;
        ResetEfforts();
        if (Api) SelectModel("");
    }

    internal void UseOpenAiAddress()
    {
        if (Key is not ("chat" or "responses"))
            throw new InvalidOperationException("只有 OpenAI 相容服務能變更網址。");
        ConnectTo(OpenAiTestCredential.BaseUrl, false);
    }

    internal void SelectModel(string id)
    {
        if (!AllowedModel(id)) throw new InvalidOperationException("請確認模型 ID，金鑰只能填在 API Key 欄位。");
        if (id == Model) return;
        Model = id;
        ResetEfforts();
    }

    private void ResetEfforts()
    {
        Effort = "auto";
        Recheck = "";
    }

    internal static bool LooksLikeSecret(string value) =>
        Regex.IsMatch(value, @"(?i)\bsk-|AIza[\w-]+|\bAQ\.[\w.-]+|bearer\s|authorization|(?:api[_ -]?key|token)\s*[:=]");

    internal bool ContainsSecret(string value) => Secret.Length > 0 && value.Contains(Secret, StringComparison.Ordinal);

    internal static bool IsQwen4(string id) =>
        Regex.IsMatch(id, @"qwen[ ._-]*4", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    internal void RejectSavedQwen4()
    {
        // No replacement model, destination or protocol until the user explicitly chooses.
        Key = Model = Endpoint = Output = "";
        LocalOnly = true;
    }

    internal bool AllowedModel(string id)
    {
        if (id.Length > 500 || id.Any(char.IsControl)) return false;
        if (!Api && !Subscription) return id == Services[Key].Model;
        if (id.Length == 0) return true;
        if (ContainsSecret(id) || LooksLikeSecret(id) || IsQwen4(id)) return false;
        if (!Native) return true;
        var bare = Key == "gemini" && id.StartsWith("models/", StringComparison.Ordinal) ? id[7..] : id;
        return !bare.Contains("..", StringComparison.Ordinal) && Regex.IsMatch(bare, @"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\z");
    }

    internal static bool ValidLevel(string level) => Regex.IsMatch(level, @"\A[A-Za-z0-9_-]{1,100}\z");

    internal void Validate()
    {
        if (NeedsSelection) throw new InvalidOperationException(QwenWarning);
        if (Api)
        {
            if (!AllowedModel(Model) || LooksLikeSecret(Endpoint) || ContainsSecret(Endpoint))
                throw new InvalidOperationException("請確認模型 ID 和服務網址，金鑰只能填在 API Key 欄位。");
            if (Native && Secret.Length != 0 && !Regex.IsMatch(Secret, @"\A[A-Za-z0-9_+./=~-]{1,512}\z"))
                throw new InvalidOperationException("API Key 格式不符，請確認沒有多餘空格或換行。");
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
        var levels = OpenAiLevels(Model);
        bool AllowedEffort(string value) => value == "auto" || Subscription && ValidLevel(value) ||
            Key == "basalt" && value is "on" or "off" || levels.Contains(value);
        if (!AllowedEffort(Effort) || Recheck.Length > 0 &&
            (Id != "understanding" || !(Subscription || OfficialOpenAi) || !AllowedEffort(Recheck)))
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
