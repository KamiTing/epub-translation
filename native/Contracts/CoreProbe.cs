// PRE-04 console acceptance client. Only run against a marked test copy.
using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Net;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;
using Desktop.V1;

static class CoreProbe
{
    const string Version = "0.42.0";
    const string Query = "{\"chapter\":0}";
    const string Book = "example";

    [DataContract] sealed class Handshake {
        [DataMember] public string status { get; set; }
        [DataMember] public string error_code { get; set; }
        [DataMember] public string token { get; set; }
        [DataMember] public int port { get; set; }
        [DataMember] public int api_version { get; set; }
        [DataMember] public int library_version { get; set; }
        [DataMember] public string stream_id { get; set; }
        [DataMember] public string core_version { get; set; }
        [DataMember] public string core_build_id { get; set; }
        [DataMember] public string build_id { get; set; }
        [DataMember] public string desktop_host { get; set; }
        [DataMember] public string desktop_version { get; set; }
    }
    [DataContract] sealed class Shutdown {
        [DataMember] public bool ok { get; set; }
    }

    static bool IsTestCopy(string root, string path) {
        var library = new DirectoryInfo(path);
        var checkout = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, @"..\..\.."));
        var excluded = new[] { Path.Combine(root, "data"), Path.Combine(checkout, "data"),
                               Path.Combine(checkout, "demo", "data") };
        for (var parent = library; parent != null; parent = parent.Parent) {
            if (excluded.Contains(parent.FullName.TrimEnd('\\'), StringComparer.OrdinalIgnoreCase) ||
                (parent.Attributes & FileAttributes.ReparsePoint) != 0) return false;
        }
        var marker = new FileInfo(Path.Combine(path, ".pre04-test"));
        return marker.Exists && marker.Length == 0 && !library.EnumerateFileSystemInfos().Any(
            entry => (entry.Attributes & FileAttributes.ReparsePoint) != 0);
    }

    static ProcessStartInfo Launch(string python, string root, string library) {
        var start = new ProcessStartInfo(python, @"-B core\server.py") {
            WorkingDirectory=root, CreateNoWindow=true, UseShellExecute=false,
            RedirectStandardInput=true, RedirectStandardOutput=true, RedirectStandardError=true,
            StandardOutputEncoding=Encoding.UTF8, StandardErrorEncoding=Encoding.UTF8
        };
        var env = start.EnvironmentVariables;
        env.Remove("EPUB_ADMIN_TOKEN");
        env["EPUB_DATA_DIR"] = library;
        env["EPUB_DESKTOP_HOST"] = "native";
        env["EPUB_DESKTOP_API"] = "1";
        env["EPUB_DESKTOP_VERSION"] = Version;
        env["EPUB_DESKTOP_LIBRARY"] = "9";
        env["EPUB_DESKTOP_WATCH"] = "stdin";
        env["PYTHONUTF8"] = "1";
        return start;
    }

    static T Read<T>(Stream stream) {
        return (T)new DataContractJsonSerializer(typeof(T)).ReadObject(stream);
    }

    static Handshake FirstLine(Process core) {
        // Drain both pipes for the full lifetime. Never echo child output.
        var line = new TaskCompletionSource<string>();
        core.OutputDataReceived += (sender, e) => line.TrySetResult(e.Data);
        core.BeginErrorReadLine();
        core.BeginOutputReadLine();
        if (!line.Task.Wait(30000) || String.IsNullOrEmpty(line.Task.Result))
            throw new InvalidDataException();
        using (var data = new MemoryStream(Encoding.UTF8.GetBytes(line.Task.Result)))
            return Read<Handshake>(data);
    }

    static T Request<T>(Handshake h, string path, string body = null) {
        var request = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + h.port + path);
        request.Proxy = null;
        request.AllowAutoRedirect = false;
        request.Timeout = request.ReadWriteTimeout = 10000;
        request.Headers[HttpRequestHeader.Authorization] = "Bearer " + h.token;
        if (body != null) {
            byte[] bytes = Encoding.UTF8.GetBytes(body);
            request.Method = "POST";
            request.ContentType = "application/json";
            request.ContentLength = bytes.Length;
            using (var stream = request.GetRequestStream())
                stream.Write(bytes, 0, bytes.Length);
        }
        using (var response = (HttpWebResponse)request.GetResponse()) {
            if (response.StatusCode != HttpStatusCode.OK) throw new InvalidDataException();
            using (var stream = response.GetResponseStream()) return Read<T>(stream);
        }
    }

    static Reader Connect(Handshake h) {
        if (h.status != "ready" || h.port < 1 || h.port > 65535 || String.IsNullOrWhiteSpace(h.token) ||
            h.api_version != 1 || h.library_version != 9 || h.desktop_host != "native" ||
            h.desktop_version != Version || String.IsNullOrWhiteSpace(h.core_version) ||
            String.IsNullOrWhiteSpace(h.core_build_id) || String.IsNullOrWhiteSpace(h.build_id) ||
            String.IsNullOrWhiteSpace(h.stream_id)) throw new InvalidDataException();
        var host = Request<Description>(h, "/desktop/v1");
        if (host.api_version != h.api_version || host.library_version != h.library_version ||
            host.stream_id != h.stream_id || host.core_version != h.core_version ||
            host.core_build_id != h.core_build_id || host.build_id != h.build_id ||
            host.desktop_host != h.desktop_host || host.desktop_version != h.desktop_version)
            throw new InvalidDataException();
        var reader = new Reader();
        reader.Connect(host);
        // Match desktop_contract.digest([bid, query]) for this fixed chapter.
        using (var sha = SHA256.Create()) {
            var scope = sha.ComputeHash(Encoding.UTF8.GetBytes("[\"" + Book + "\"," + Query + "]"));
            reader.Bind(Book, BitConverter.ToString(scope).Replace("-", "").ToLowerInvariant(), null);
        }
        return reader;
    }

    static void Snapshot(Reader reader, Handshake h) {
        long generation = reader.Generation;
        var reply = Request<Reply>(h, "/desktop/v1/books/" + Book + "/snapshot",
                                   "{\"api_version\":1,\"query\":" + Query + "}");
        if (reply.operation != "snapshot" || reader.Receive(generation, reply) != Result.Applied ||
            reader.Page.chapter != 0) throw new InvalidDataException();
        var page = reader.Page;
        bool middle = page.paragraphs.Length > 1 && page.paragraphs[1].saved;
        Console.WriteLine("SNAPSHOT saved={0}/{1} selected={2} missing={3} middle={4}",
                          page.counts.saved_paragraphs, page.counts.paragraphs,
                          page.counts.selected_units, page.missing.Length, middle ? "true" : "false");
    }

    static int Error(string code) {
        Console.WriteLine("ERROR " + code);
        return 1;
    }

    static int Main(string[] args) {
        string failure = "invalid_arguments";
        try {
            if (args.Length != 3 || !Path.IsPathRooted(args[0]) || !File.Exists(args[0]))
                return Error(failure);
            string root = Path.GetFullPath(args[1]), library = Path.GetFullPath(args[2]);
            if (!File.Exists(Path.Combine(root, "core", "server.py"))) return Error(failure);
            failure = "test_library_required";
            if (!IsTestCopy(root, library)) return Error(failure);
            failure = "startup_failed";
            using (var core = Process.Start(Launch(Path.GetFullPath(args[0]), root, library))) {
                try {
                    var h = FirstLine(core);
                    if (h.status == "error") {
                        switch (h.error_code) {
                            case "library_busy": case "library_unavailable": case "incompatible_api":
                                return Error(h.error_code);
                            default: return Error(failure);
                        }
                    }
                    failure = "handshake_failed";
                    var reader = Connect(h);
                    Console.WriteLine("READY");
                    while (true) {
                        failure = "core_exited";
                        var next = Task.Run(() => Console.ReadLine());
                        while (!next.Wait(250)) if (core.HasExited) return Error(failure);
                        if (next.Result == null || next.Result == "stop") break;
                        if (next.Result != "snapshot") return Error("unknown_command");
                        failure = "snapshot_failed";
                        Snapshot(reader, h);
                    }
                    failure = "shutdown_failed";
                    if (!Request<Shutdown>(h, "/shutdown", "{}").ok ||
                        !core.WaitForExit(15000) || core.ExitCode != 0) return Error(failure);
                    Console.WriteLine("STOPPED");
                    return 0;
                } finally {
                    // Any failed validation also closes the watched stdin pipe.
                    if (!core.HasExited) {
                        try { core.StandardInput.Close(); }
                        catch (IOException) { } // Child already closed the pipe.
                    }
                    if (!core.WaitForExit(5000)) {
                        core.Kill();
                        core.WaitForExit(5000);
                    }
                }
            }
        } catch (Exception) {
            return Error(failure);
        }
    }
}
