// The live check uses the same catalog call as the desktop. No options for
// receiving a secret, overriding the host, or making a generation request.
using System.Diagnostics;
using System.Text;
using Workshop.Desktop;

internal static class Program
{
    private static int Offline()
    {
        const string url = "https://api.openai.com/v1";
        if (!OpenAiTestCredential.IsOfficial("chat",url,false) ||
            !OpenAiTestCredential.IsOfficial("responses",url,false) ||
            OpenAiTestCredential.IsOfficial("responses",url,true) ||
            OpenAiTestCredential.IsOfficial("gemini",url,false) ||
            OpenAiTestCredential.IsOfficial("anthropic",url,false)) return 1;
        foreach (var other in new[] { "http://127.0.0.1:1234/v1", "https://api.openai.com.example.invalid/v1",
                                      "https://api.openai.com@invalid.example/v1", url+"/", url+"?test=1", url+"#test" })
            if (OpenAiTestCredential.IsOfficial("chat",other,false)) return 1;
        foreach (var bad in new[] { "", "example", "Bearer sk-test", "sk-", "sk-test\r\nheader", "sk-a\0b" })
        {
            try { OpenAiTestCredential.Validate(bad); return 1; }
            catch (OpenAiCredentialException) { }
        }
        if (OpenAiTestCredential.Validate("sk-test\0") != "sk-test") return 1;
        var role = ModelRole.Defaults()[0];
        role.Use("responses");
        role.UseOpenAiAddress();
        if (!role.OfficialOpenAi || role.UseWindowsTestKey || role.Secret != "") return 1;
        Console.WriteLine("Offline policy OK. No Windows credential lookup or remote request.");
        return 0;
    }

    private static string Installed()
    {
        // Only the installed WPF engine next to this checkout. Neither the
        // current working directory nor CLI arguments can select the backend.
        for (var path = new DirectoryInfo(AppContext.BaseDirectory); path != null; path = path.Parent)
        {
            if (!File.Exists(Path.Combine(path.FullName,"desktop-wpf","Workshop.csproj"))) continue;
            foreach (var root in new[] {path.FullName,Path.Combine(path.FullName,"demo")})
            {
                var folder = Path.Combine(root,".runtime","wpf");
                if (File.Exists(Path.Combine(folder,"Workshop.exe")) &&
                    File.Exists(Path.Combine(folder,"engine","core","server.py"))) return folder;
            }
            break;
        }
        throw new FileNotFoundException();
    }

    private static async Task<int> CheckAsync()
    {
        var folder = Installed();
        var python = File.ReadAllText(Path.Combine(folder,"python.path")).Trim();
        var version = File.ReadAllText(Path.Combine(folder,"installed.version")).Trim();
        if (!Path.IsPathFullyQualified(python) || !File.Exists(python)) throw new FileNotFoundException();
        var role = ModelRole.Defaults()[0];
        role.Use("responses");
        role.UseOpenAiAddress();
        if (!role.OfficialOpenAi || role.Secret != "" || role.UseWindowsTestKey) return 1;
        var temp = Directory.CreateTempSubdirectory("Workshop-OpenAiCheck-");
        try
        {
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(50));
            await using var host = new CoreHost(python,Path.Combine(folder,"engine"),temp.FullName,version);
            await host.StartAsync(timeout.Token);
            var clock = Stopwatch.StartNew();
            var catalog = await new ModelConnection(host).Catalog(role,timeout.Token);
            if (role.Secret != "" || role.UseWindowsTestKey || catalog.Models.Length == 0) return 1;
            Console.WriteLine($"GET /v1/models OK. Selectable: {catalog.Models.Length}. Catalog: {clock.ElapsedMilliseconds} ms. Generation requests: 0.");
            return 0;
        }
        finally
        {
            temp.Refresh();
            if (temp.Exists && temp.Parent?.FullName == Path.TrimEndingDirectorySeparator(Path.GetFullPath(Path.GetTempPath()))
                && temp.Name.StartsWith("Workshop-OpenAiCheck-",StringComparison.Ordinal)
                && !temp.Attributes.HasFlag(FileAttributes.ReparsePoint))
                temp.Delete(recursive:true);
        }
    }

    private static async Task<int> Main(string[] args)
    {
        Console.OutputEncoding = Encoding.UTF8;
        try
        {
            if (args is ["--offline"]) return Offline();
            if (args is ["--check"]) return await CheckAsync();
            Console.Error.WriteLine("Specify --offline or --check. No action taken.");
            return 2;
        }
        catch (OpenAiCredentialException ex) { Console.Error.WriteLine(ex.Message); }
        catch (CoreHostException ex) { Console.Error.WriteLine("Isolated core unavailable: " + ex.Code); }
        catch (FileNotFoundException) { Console.Error.WriteLine("Installed WPF engine or Python not found."); }
        catch (OperationCanceledException) { Console.Error.WriteLine("Connection timed out."); }
        catch (Exception ex)
        {
            // Do not print service bodies, model ids, credentials, or a stack trace.
            string? code = new[] { "400","401","403","404","429","500","502","503" }
                .FirstOrDefault(c => ex.Message.Contains("HTTP "+c, StringComparison.Ordinal));
            Console.Error.WriteLine(code == null ? "Catalog test failed: "+ex.GetType().Name : "Catalog HTTP "+code);
        }
        return 1;
    }
}
