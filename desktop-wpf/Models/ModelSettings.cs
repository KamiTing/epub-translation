using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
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
        var rejected = new HashSet<string>();
        try
        {
            using var document = JsonDocument.Parse(File.ReadAllBytes(file));
            foreach (var role in roles)
                if (role.Id != "reference" && document.RootElement.TryGetProperty(role.Id, out var saved) &&
                    saved.ValueKind == JsonValueKind.Object && saved.TryGetProperty("model", out var id) &&
                    id.ValueKind == JsonValueKind.String && ModelRole.IsQwen4(id.GetString()!))
                    rejected.Add(role.Id);
            foreach (var role in roles)
                if (!rejected.Contains(role.Id)) role.Restore(document.RootElement.GetProperty(role.Id));
        }
        catch (Exception e) when (e is JsonException or IOException or UnauthorizedAccessException
            or InvalidOperationException or KeyNotFoundException or ArgumentException)
        {
            roles = ModelRole.Defaults();
            warning = "無法讀取上次設定，暫用正式預設。儲存後才會取代原檔。";
        }
        foreach (var role in roles)
            if (rejected.Contains(role.Id)) role.RejectSavedQwen4();
        if (rejected.Count != 0) warning = roles.First(r => r.NeedsSelection).QwenWarning;
    }

    // Keep the role present but empty. The core rejects this for new work instead
    // of substituting a default or reusing the understanding role for audit.
    internal JsonObject Profiles() => Export(roles, preview: true);

    // Previews pass null. Return only a source label for roles that would
    // actually dispatch with the Windows test credential.
    internal string? AddCredential(JsonObject? keys, string role, JsonNode? effective)
    {
        var selected = roles.Single(r => r.Id == role);
        return selected.AddCredential(keys, effective) ? selected.Title : null;
    }

    internal string SafeMessage(string message) =>
        roles.Any(r => r.ContainsSecret(message)) || ModelRole.LooksLikeSecret(message)
            ? "無法完成操作，請檢查模型設定與連線。" : message;

    internal string Summary => warning.Length > 0 ? warning :
        string.Join("　·　", roles.Select(r => $"{r.Title} {r.ShortSelection}" +
            (r.OfficialOpenAi ? ModelRole.EffortSummary(r.Profile(), r.Id == "understanding") : "")));

    internal bool Edit(Window owner)
    {
        var draft = roles.Select(r => r.Copy()).ToArray();
        var dialog = new ModelWindow(host, draft, warning, () => Save(draft)) { Owner = owner };
        if (dialog.ShowDialog() != true) return false;
        roles = draft;
        warning = "";
        return true;
    }

    private static JsonObject Export(ModelRole[] values, bool preview = false)
    {
        var profiles = new JsonObject();
        foreach (var role in values)
            profiles[role.Id] = preview && role.NeedsSelection ? new JsonObject() : role.Profile();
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
