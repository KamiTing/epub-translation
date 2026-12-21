using System.Text.Json;

namespace Workshop.Desktop;

internal static partial class Program
{
    private static void Check(bool ok, string message)
    {
        if (!ok) throw new InvalidOperationException(message);
    }

    public static async Task Main()
    {
        var catalog = await LibraryCatalog.LoadAsync(new CoreHost(), CancellationToken.None);
        Check(catalog.Projects.Select(p => p.Id).SequenceEqual(Enumerable.Range(1, 51).Select(CoreHost.Id)),
            "工作稿跨頁遺漏、重複或順序錯誤");
        var last = catalog.Projects[50];
        Check(catalog.Search("Ａｂ　１２", false, false).Single() == last &&
              last.VolumeLabel == "正篇 第 2 卷", "第二頁子卷名或來源卷次未正確索引");
        Check(catalog.Search("", true, false).Single() == last && last.Pending == 3,
            "待驗數應取自工作稿分頁");
        var edition = catalog.Search("星港", true, true).Single();
        Check(edition.IsEdition && edition.Id == CoreHost.Id(52) && edition.ProjectId == last.Id &&
              edition.ProjectTitle == last.Title && edition.Pending == 0 && edition.EditionState == "ready",
            "成品應可透過原書搜尋，保留獨立身分和來源，忽略待驗篩選");

        try
        {
            await LibraryCatalog.LoadAsync(new CoreHost(missingPage: true), CancellationToken.None);
            throw new InvalidOperationException("總數尚有一筆，空白第二頁不可視為成功");
        }
        catch (InvalidDataException) { }
        await CheckModelServices();
        Console.WriteLine("CatalogCheck passed");
    }
}

// Fixed wire data, independent of the catalog DTOs. No process or HTTP client.
internal sealed partial class CoreHost(bool missingPage = false)
{
    private const string Series = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    private static readonly JsonSerializerOptions Json = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower, PropertyNameCaseInsensitive = true
    };
    private readonly HashSet<string> requests = new();
    public static string Id(int n) => n.ToString("x32");

    private static object Page(int offset, int count) => new
    {
        total = 51, offset, limit = 50,
        items = Enumerable.Range(offset + 1, count).Select(n => new
        {
            id = Id(n), title = n == 51 ? "星港" : $"單書 {n}", language = "ja",
            created = 1700000100.5 - n, total = 8, done = 8,
            progress = new { pending = n == 51 ? 3 : 0, missing = 0, complete_chapters = 2, unfinished = n == 51 ? 1 : 0 }
        })
    };

    internal Task<T> GetAsync<T>(string path, CancellationToken token) where T : class
    {
        token.ThrowIfCancellationRequested();
        if (!requests.Add(path)) throw new InvalidOperationException($"重複請求 {path}");
        object response = path switch
        {
            "/library?tab=projects&offset=0&limit=50" => Page(0, 50),
            "/library?tab=projects&offset=50&limit=50" => Page(50, missingPage ? 0 : 1),
            "/library/series" => new[] { new { id = Series, title = "航路", volumes = 1, sources = 1 } },
            "/library/series/" + Series => new
            {
                id = Series, title = "航路", sources = 1,
                books = new[] { new
                {
                    id = Id(51), title = "星港", language = "ja", order = 1, kind = "main",
                    source_volume = 2, source_kind = "main", edition_name = "初版", total = 8, done = 8,
                    volumes = new[] { new { title = "起航", chapters = new[] { 1 } },
                                      new { title = "航線 aB12", chapters = new[] { 2 } } }
                } }
            },
            "/library?tab=editions&offset=0&limit=50" => new
            {
                offset = 0, limit = 50, total = 1,
                items = new[] { new { id = Id(52), title = "夜行", project = Id(51), state = "ready", created = 1700000200.5 } }
            },
            _ => throw new InvalidOperationException($"未預期的請求 {path}")
        };
        return Task.FromResult(JsonSerializer.Deserialize<T>(JsonSerializer.SerializeToUtf8Bytes(response), Json)
            ?? throw new JsonException());
    }
}
