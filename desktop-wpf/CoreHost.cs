#nullable enable

using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;

namespace Workshop.Desktop;

internal sealed class CoreHostException(string code) : Exception(code switch
{
    "library_busy" => "書庫使用中。請先關閉使用同一書庫的程式，再重新開啟。",
    "library_unavailable" => "無法開啟書庫。請確認書庫位置與存取權限。",
    "incompatible_api" => "桌面、核心或書庫版本不相容。請核對版本。",
    "handshake_failed" => "無法確認核心身分。請重新啟動譯本工房。",
    "timeout" => "啟動核心逾時。請重新啟動譯本工房。",
    "core_exited" => "核心已停止。請重新啟動譯本工房。",
    "read_failed" => "無法讀取書庫。請關閉視窗後重新開啟。",
    _ => "核心無法啟動。請確認程式檔案與執行環境完整。"
})
{
    internal string Code { get; } = code;
}

internal sealed partial class CoreHost(string python, string coreRoot, string libraryRoot, string desktopVersion)
    : IAsyncDisposable
{
    internal const int ApiVersion = 1;
    internal const int LibraryVersion = 9;
    internal string CoreRoot => coreRoot;
    private static readonly JsonSerializerOptions Json = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        PropertyNameCaseInsensitive = true
    };

    private readonly object gate = new();
    private readonly CancellationTokenSource lifetime = new();
    private Task? startup, shutdown;
    private OwnedJob? job;
    private Process? child;
    private HttpClient? client;
    private bool connected;

    internal int ProcessId { get; private set; }
    internal string CoreVersion { get; private set; } = "";
    internal string CoreBuildId { get; private set; } = "";
    internal bool GracefulShutdown { get; private set; }
    internal event Action? Disconnected;

    private ProcessStartInfo Launch()
    {
        var start = new ProcessStartInfo(python)
        {
            WorkingDirectory = coreRoot,
            ArgumentList = { "-B", "core/server.py" },
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8
        };
        var env = start.Environment;
        env.Remove("EPUB_ADMIN_TOKEN");
        env.Remove("PYTHONHOME");
        env.Remove("PYTHONPATH");
        env["PYTHONUTF8"] = "1";
        env["PYTHONIOENCODING"] = "utf-8";
        env["EPUB_DATA_DIR"] = libraryRoot;
        env["EPUB_DESKTOP_HOST"] = "native";
        env["EPUB_DESKTOP_VERSION"] = desktopVersion;
        env["EPUB_DESKTOP_API"] = ApiVersion.ToString(CultureInfo.InvariantCulture);
        env["EPUB_DESKTOP_LIBRARY"] = LibraryVersion.ToString(CultureInfo.InvariantCulture);
        env["EPUB_DESKTOP_WATCH"] = "stdin";
        return start;
    }

    internal Task StartAsync(CancellationToken token)
    {
        lock (gate)
        {
            if (startup != null || shutdown != null)
                throw new CoreHostException("startup_failed");
            return startup = Task.Run(() => StartCoreAsync(token));
        }
    }

    private async Task StartCoreAsync(CancellationToken token)
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token, lifetime.Token);
        deadline.CancelAfter(TimeSpan.FromSeconds(30));
        bool started = false;
        try
        {
            deadline.Token.ThrowIfCancellationRequested();
            job = new OwnedJob();
            child = Process.Start(Launch()) ?? throw new CoreHostException("startup_failed");
            job.Attach(child);
            ProcessId = child.Id;
            child.Exited += OnExit;
            child.EnableRaisingEvents = true;
            var hello = await FirstLineAsync(child, deadline.Token);
            if (hello.Status == "error")
                throw new CoreHostException(hello.ErrorCode switch
                {
                    "library_busy" or "library_unavailable" or "incompatible_api" => hello.ErrorCode,
                    _ => "startup_failed"
                });

            await ConnectAsync(hello, deadline.Token);
            lock (gate)
            {
                deadline.Token.ThrowIfCancellationRequested();
                if (child.HasExited) throw new CoreHostException("core_exited");
                connected = started = true;
            }
        }
        catch (CoreHostException) { throw; }
        catch (OperationCanceledException)
        {
            if (token.IsCancellationRequested || lifetime.IsCancellationRequested) throw;
            throw new CoreHostException("timeout");
        }
        catch (Exception)
        {
            // Neither raw exceptions nor the child's stdout/stderr are UI diagnostics.
            throw new CoreHostException(client == null ? "startup_failed" : "handshake_failed");
        }
        finally
        {
            if (!started) await ReleaseAsync(false);
        }
    }

    private void OnExit(object? sender, EventArgs args)
    {
        lock (gate)
        {
            if (!connected || shutdown != null) return;
            connected = false;
        }
        // A virtual environment's python.exe may itself be a launcher.
        // Signal EOF immediately to any interpreter left behind.
        CloseWatchPipe(child!);
        job?.Dispose();
        Disconnected?.Invoke();
    }

    private static void CloseWatchPipe(Process process)
    {
        try { process.StandardInput.Close(); }
        catch (IOException) { }
        catch (InvalidOperationException) { }
    }

    private sealed class Hello
    {
        public string? Status { get; init; }
        public string? ErrorCode { get; init; }
        public string? Token { get; init; }
        public int Port { get; init; }
        public int ApiVersion { get; init; }
        public int LibraryVersion { get; init; }
        public string? DesktopHost { get; init; }
        public string? DesktopVersion { get; init; }
        public string? CoreVersion { get; init; }
        public string? CoreBuildId { get; init; }
        public string? BuildId { get; init; }
        public string? StreamId { get; init; }
        public string? SelectionUnit { get; init; }
    }

    private static async Task<Hello> FirstLineAsync(Process process, CancellationToken token)
    {
        // Drain both pipes until exit, retaining only the first private protocol line.
        var first = new TaskCompletionSource<string?>(TaskCreationOptions.RunContinuationsAsynchronously);
        void Receive(object sender, DataReceivedEventArgs args) => first.TrySetResult(args.Data);
        process.OutputDataReceived += Receive;
        process.BeginErrorReadLine();
        process.BeginOutputReadLine();
        var line = await first.Task.WaitAsync(token);
        process.OutputDataReceived -= Receive;
        if (line is not { Length: > 0 and <= 8192 }) throw new CoreHostException("startup_failed");
        return JsonSerializer.Deserialize<Hello>(line, Json) ?? throw new CoreHostException("handshake_failed");
    }

    private async Task ConnectAsync(Hello h, CancellationToken token)
    {
        if (h.Status != "ready" || h.Port is < 1 or > 65535 || h.Token == null ||
            !Regex.IsMatch(h.Token, @"\A[A-Za-z0-9_-]{43}\z"))
            throw new CoreHostException("handshake_failed");
        if (h.ApiVersion != ApiVersion || h.LibraryVersion != LibraryVersion ||
            h.DesktopHost != "native" || h.DesktopVersion != desktopVersion || h.SelectionUnit != "utf16" ||
            h.CoreVersion == null || !Regex.IsMatch(h.CoreVersion, @"\A[0-9]+\.[0-9]+\.[0-9]+(?:[-+][a-zA-Z0-9.-]+)?\z") ||
            h.CoreBuildId == null || !Regex.IsMatch(h.CoreBuildId, @"\A[a-f0-9]{64}\z") ||
            !Regex.IsMatch(h.BuildId ?? "", @"\A[a-f0-9]{64}\z") ||
            !Regex.IsMatch(h.StreamId ?? "", @"\A[a-f0-9]{32}\z"))
            throw new CoreHostException("incompatible_api");

        client = new HttpClient(new HttpClientHandler
        {
            UseProxy = false, AllowAutoRedirect = false, UseCookies = false
        })
        {
            BaseAddress = new Uri($"http://127.0.0.1:{h.Port}/"),
            Timeout = TimeSpan.FromSeconds(120)
        };
        client.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", h.Token);
        var info = await ReadAsync<Hello>(client, "/desktop/v1", token);
        if (info.ApiVersion != h.ApiVersion || info.LibraryVersion != h.LibraryVersion ||
            info.DesktopHost != h.DesktopHost || info.DesktopVersion != h.DesktopVersion ||
            info.CoreVersion != h.CoreVersion || info.CoreBuildId != h.CoreBuildId ||
            info.BuildId != h.BuildId || info.StreamId != h.StreamId || info.SelectionUnit != h.SelectionUnit)
            throw new CoreHostException("incompatible_api");
        CoreVersion = h.CoreVersion;
        CoreBuildId = h.CoreBuildId;
    }

    private static async Task<T> ReadAsync<T>(HttpClient http, string path, CancellationToken token) where T : class
    {
        using var response = await http.GetAsync(path, token).ConfigureAwait(false);
        if (response.StatusCode != HttpStatusCode.OK) throw new InvalidDataException();
        using var data = await response.Content.ReadAsStreamAsync(token).ConfigureAwait(false);
        return await JsonSerializer.DeserializeAsync<T>(data, Json, token).ConfigureAwait(false)
            ?? throw new InvalidDataException();
    }

    internal async Task<T> GetAsync<T>(string path, CancellationToken token) where T : class
    {
        if (!path.StartsWith("/library?", StringComparison.Ordinal) && path != "/library/series" &&
            !Regex.IsMatch(path, @"\A/library/series/[a-f0-9]{32}\z"))
            throw new CoreHostException("read_failed");
        HttpClient http;
        lock (gate)
        {
            if (!connected || shutdown != null || child!.HasExited) throw new CoreHostException("core_exited");
            http = client!;
        }
        try { return await ReadAsync<T>(http, path, token).ConfigureAwait(false); }
        catch (OperationCanceledException) when (token.IsCancellationRequested) { throw; }
        catch (Exception) { throw new CoreHostException("read_failed"); }
    }

    public ValueTask DisposeAsync()
    {
        lock (gate) return new ValueTask(shutdown ??= Task.Run(StopAsync));
    }

    private async Task StopAsync()
    {
        using (lifetime)
        {
            lifetime.Cancel();
            if (startup == null) return;
            try { await startup; }
            catch (Exception) { return; } // Failed startup already reclaimed its child.
            await ReleaseAsync(true);
        }
    }

    private async Task ReleaseAsync(bool verified)
    {
        try
        {
            if (child == null || child.HasExited) return;
            bool acknowledged = false;
            if (verified)
            {
                using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(3));
                try
                {
                    using var reply = await client!.PostAsync("/shutdown", null, deadline.Token);
                    using var data = await reply.Content.ReadAsStreamAsync(deadline.Token);
                    using var body = await JsonDocument.ParseAsync(data, cancellationToken: deadline.Token);
                    acknowledged = reply.StatusCode == HttpStatusCode.OK &&
                        body.RootElement.TryGetProperty("ok", out var ok) && ok.ValueKind == JsonValueKind.True;
                }
                catch (Exception) { } // EOF on stdin is the independent fallback.
            }
            CloseWatchPipe(child);
            using var wait = new CancellationTokenSource(TimeSpan.FromSeconds(verified ? 15 : 5));
            await child.WaitForExitAsync(wait.Token);
            GracefulShutdown = acknowledged && child.ExitCode == 0;
        }
        catch (Exception) { } // Timeout or early process loss. Only close our own job.
        finally
        {
            client?.Dispose();
            job?.Dispose();
            if (child != null)
            {
                try
                {
                    if (!child.HasExited) child.Kill(); // Covers an unsuccessful job assignment.
                    child.WaitForExit(3000);
                }
                catch (Exception) { }
                child.Dispose();
            }
        }
    }
}
