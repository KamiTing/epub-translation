using System.Collections.Generic;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace Workshop.Desktop;

internal static class OpenAiEfforts
{
    private static readonly Dictionary<string, Dictionary<string, string[]>> Catalog = Load();

    private static Dictionary<string, Dictionary<string, string[]>> Load()
    {
        using var input = typeof(OpenAiEfforts).Assembly.GetManifestResourceStream("Workshop.OpenAiEfforts.json");
        return JsonSerializer.Deserialize<Dictionary<string, Dictionary<string, string[]>>>(input!)!;
    }

    internal static string[] Levels(string model, string backend)
    {
        // Match only an exact documented ID or its dated snapshot, never a related variant.
        string family = Regex.Replace(model, @"-[0-9]{4}-[0-9]{2}-[0-9]{2}\z", "");
        return Catalog.TryGetValue(family, out var endpoints) &&
            endpoints.TryGetValue(backend, out var levels) ? [.. levels] : [];
    }
}
