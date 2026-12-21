using System.Linq;
using System.Text.Json.Nodes;

namespace Workshop.Desktop;

// A resumed chapter advertises the first remaining stage. Machine repairs
// can revisit both the long-context model and the configured auditor.
internal readonly record struct PlannedRoles(bool Translation, bool Understanding, bool Audit)
{
    internal bool Any => Translation || Understanding || Audit;

    internal static PlannedRoles From(JsonNode? preview, JsonNode? policy)
    {
        bool translation = false, understanding = false, audit = false;
        bool checks = policy?["audit"]?.GetValue<bool>() == true;
        bool recheck = policy?["recheck"]?.GetValue<bool>() == true;
        bool machine = policy?["review_mode"]?.ToString() == "machine" && (checks || recheck);
        if (preview?["execution_plan"] is not JsonArray plans) return default;
        foreach (var plan in plans.OfType<JsonObject>())
        {
            var chapter = plan["chapter"]!.ToString();
            if (preview["chapter_languages"]?[chapter]?.ToString() is "zh-Hans" or "zh-Hant") continue;
            translation |= plan["drafts"]?["translate"] is JsonArray { Count: > 0 };
            var stage = plan["next_stage"]?.ToString();
            if (stage == "translate" && plan["long_calls"]?.GetValue<int>() > 0)
                stage = "understand";
            if (stage is not ("understand" or "audit" or "recheck" or "resolve")) continue;
            understanding |= stage is "understand" or "recheck" or "resolve" || recheck || machine;
            audit |= checks && (stage is "understand" or "audit" or "resolve" || machine);
        }
        return new(translation, understanding, audit);
    }
}
