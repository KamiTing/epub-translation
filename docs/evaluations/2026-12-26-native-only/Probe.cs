using System.Diagnostics;
using Workshop.Desktop;

// Standalone console probe, compiled only inside verify.py's disposable project.
var root = args[0];
string python = File.ReadAllText(Path.Combine(root, "python.path")).Trim();
string version = FileVersionInfo.GetVersionInfo(Path.Combine(root, "譯本工房.dll")).ProductVersion!;
CoreHost NewHost() => new(python, Path.Combine(root, "engine"), Path.Combine(root, "sample"), version);
using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(60));
var ct = timeout.Token;
var host = NewHost();
await using (host)
{
    await host.StartAsync(ct);
    if (host.CoreBuildId != args[1]) throw new InvalidDataException("Core mismatch");
    await using var other = NewHost();
    try
    {
        await other.StartAsync(ct);
        throw new InvalidDataException("Concurrent library access");
    }
    catch (CoreHostException ex) when (ex.Code == "library_busy") { }

    var shelf = await LibraryCatalog.LoadAsync(host, ct);
    if (shelf.Projects.Count != 4 || shelf.Editions.Count != 1) throw new InvalidDataException("Shelf mismatch");
    var book = shelf.Projects.Single(p => p.Title == "月光信差").Id;
    var reply = await host.CallAsync("POST", $"/desktop/v1/books/{book}/snapshot",
        new { api_version = 1, query = new { chapter = 0, include_text = true } }, ct);
    var first = reply.GetProperty("data").GetProperty("snapshot").GetProperty("units")[0];
    var actions = first.GetProperty("actions");
    foreach (var name in new[] { "edit", "confirm" })
    {
        var action = actions.GetProperty(name);
        bool blocked = args[2] == "draft";
        if (action.GetProperty("enabled").GetBoolean() == blocked ||
            (blocked && action.GetProperty("reason").GetString() != "working_copy"))
            throw new InvalidDataException($"Unexpected {name} state for {args[2]}");
    }
    Console.WriteLine($"WPF host sources {version} / core {host.CoreVersion}, 4 projects + 1 edition, lock OK. {args[2]}: {actions}");
}
if (!host.GracefulShutdown) throw new InvalidDataException("Shutdown incomplete");
