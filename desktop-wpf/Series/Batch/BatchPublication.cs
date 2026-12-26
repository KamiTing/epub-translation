using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;

namespace Workshop.Desktop;

internal sealed partial class SeriesBatchWindow
{
    private readonly List<string> receipts = [];
    private string pending = "";
    private IEnumerable<Row> Included => rows.Where(r => r.Include);

    private static string Grants(Row row) => string.Join("、", new[]
    {
        row.Read ? "本機讀取" : "", row.Trust ? "信任來源" : "", row.Cite ? "允許引用" : "",
        row.Send ? "允許外送" : ""
    }.Where(s => s != "").DefaultIfEmpty("未授權"));

    private static bool Mismatch(Row row) => row.Partner is Row other &&
        (other.Volume != row.Volume || other.Kind != row.Kind);

    private static string PairSide(Row row) =>
        $"{(row.Area == "" ? "本批" : $"已有 · 修訂 {row.Revision}")}　{row.Display}\n{row.Info}\n{Grants(row)}" +
        (row.Send ? "" : "　·　禁止外送");

    private static string Validate(Row row)
    {
        if (row.Role == 0) return "請指定用途。";
        if (row.Edition.Length == 0) return "請輸入版本名稱。";
        if (row.Volume is < 1 or > 10000) return "請輸入 1 至 10000 的卷次。";
        if (row.Lang == 0) return "請核對來源語言。";
        if (row.Role == 2 && row.Lang != 1) return "日文原稿需選日文。";
        if (row.Role == 3 && row.Lang == 1) return "正確譯本需選繁體或簡體中文。";
        if (row.Partner is Row other && (!row.CanPair || !other.Include || !other.CanPair || row.Chinese == other.Chinese))
            return "配對來源已變更，請重新選取。";
        return "";
    }

    private void Preview(object sender, RoutedEventArgs e)
    {
        if (busy || page != Page.Arrange) return;
        var items = Included.ToList();
        if (items.Count == 0) { Status("請至少納入一個範圍，或重新選檔。", true); return; }
        var result = new StringBuilder();
        result.AppendLine((target == "new" ? "新建系列　" : "加入系列　") + title);
        result.AppendLine($"略過 {rows.Count - items.Count} 個範圍。按下保存後逐項寫入，已完成的項目會保留。");
        result.AppendLine("工作稿按卷次上架，位置已占用時由核心另排空位。配對僅指定範圍，後續仍需核對段落。");
        var works = new HashSet<(string, int)>();
        foreach (var row in items)
        {
            string error = Validate(row);
            if (error == "" && row.Role == 1 && !works.Add((row.Kind, row.Volume)))
                error = "本批有重複的工作卷次，請調整卷別或編號。";
            if (error != "")
            {
                BatchRows.SelectedItem = row;
                BatchRows.ScrollIntoView(row);
                Status($"{row.File}　{error}", true);
                return;
            }
            result.AppendLine().AppendLine($"{row.File}　／　{row.Edition}").AppendLine(row.Summary).AppendLine(row.Info);
            result.AppendLine(row.Cleanup.Summary);
            if (row.Reference) result.AppendLine("本卷權限　" + Grants(row));
            if (row.Partner is Row other)
            {
                result.AppendLine("配對　" + (Mismatch(row) ? PairSide(other) : other.Display));
                if (Mismatch(row)) result.AppendLine("注意　兩側卷次或卷別不同。保存前須逐組確認。");
                if (!row.Read || !other.Read) result.AppendLine("注意　尚缺本機讀取授權，目前無法逐段對齊。");
                else if (!row.Trust || !row.Cite || !other.Trust || !other.Cite)
                    result.AppendLine("注意　授權不足以供跨卷引用。");
            }
        }
        Totals.Text = $"{items.DistinctBy(r => r.Source).Count()} 份來源　·　{works.Count} 份新工作稿　·　{items.Count(r => r.Partner != null)} 組配對";
        BatchEffects.Text = result.ToString();
        BatchEffects.ScrollToHome();
        page = Page.Preview;
        Controls();
        int mismatches = items.Count(Mismatch);
        if (mismatches > 0)
            Status($"有 {mismatches} 組配對的卷次或卷別不同。請返回調整，或在保存前逐組確認。", true);
        else Status("確認卷次、用途和權限後再保存。全程只處理本機副本，不會啟動翻譯或外送。");
    }

    private static object Area(Row row) => new
    {
        role = Roles[row.Role], language = Languages[row.Lang], volume = row.Volume, kind = row.Kind,
        first = row.First, last = row.Last, read = row.Read, trusted = row.Trust, cite = row.Cite, send = false
    };

    private static object Range(Row r) => new
    {
        source = r.Source, revision = r.Revision, area = r.Area, first = r.First, last = r.Last
    };

    private async Task<JsonElement> Write(string operation, string label, object data)
    {
        Status(label + "…");
        pending = label;
        // A missing response may hide a successful commit. Never submit again
        // with a new key, or cancel a batch while that operation may be running.
        uncertain = true;
        JsonElement ack;
        try { ack = await Call(Catalog, new { action = operation, request_key = Guid.NewGuid().ToString("N"), data }); }
        catch (CoreRefusal) { uncertain = false; throw; }
        string series = Id(ack, "series");
        if (target != "new" && series != target) throw new JsonException();
        PublishedSeriesId = target = series;
        Changed = true;
        return ack;
    }

    private void Received()
    {
        receipts.Add("已完成　" + pending);
        uncertain = false;
        pending = "";
    }

    private async Task Register(IGrouping<string, Row> file)
    {
        var first = file.First();
        // One add per staged asset, including all included section ranges.
        var chapters = file.SelectMany(r => r.Sections.Select(s => (Section: s, Language: Languages[r.Lang])))
            .ToDictionary(p => p.Section, p => new { language = p.Language });
        var result = await Write("add", $"登錄來源　{first.File}（{file.Count()} 個範圍）", new
        {
            batch, entry = first.Source, snapshot = first.Snapshot, title, edition = first.Edition,
            settings = new
            {
                chapters, clean_extras = first.Cleanup.Extras, clean_spacing = first.Cleanup.Spacing,
                keep_groups = first.Cleanup.Kept
            },
            areas = file.Select(Area).ToArray()
        });
        if (Id(result, "source") != first.Source || result.GetProperty("revision").GetInt32() != 1) throw new JsonException();
        Received();
    }

    private async Task LoadPins()
    {
        pending = "核對來源版本";
        var catalog = await Call(Catalog);
        if (Id(catalog, "series") != target) throw new JsonException();
        var sources = catalog.GetProperty("sources").EnumerateArray().ToDictionary(s => Id(s, "source"));
        foreach (var row in Included)
        {
            var source = sources[row.Source];
            if (source.GetProperty("revision").GetInt32() != 1 || !Flag(source, "enabled"))
                throw new InvalidOperationException("來源版本已變更，請回到系列核對。");
            var area = source.GetProperty("areas").EnumerateArray().Single(a =>
                Id(a, "first") == row.First && Id(a, "last") == row.Last && Text(a, "role") == Roles[row.Role] &&
                Text(a, "language") == Languages[row.Lang] && a.GetProperty("volume").GetInt32() == row.Volume &&
                Text(a, "kind") == row.Kind);
            row.Area = Id(area);
            row.Revision = 1;
        }
        pending = "";
    }

    private async void Save(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        if (page != Page.Preview || Changed || uncertain) return;
        // Ask about every mismatch before the first add or publication. A
        // declined pair must leave this entire batch in its preview state.
        foreach (var row in Included.Where(Mismatch))
        {
            if (Confirm($"兩側卷次或卷別不同，確定仍要配對？\n\n{PairSide(row)}\n\n↔　{PairSide(row.Partner!)}\n\n" +
                "只登錄上列配對範圍。段落須另行核對，不會擴大權限或自動提取。選「否」暫不保存整批。")) continue;
            Status("已取消保存，整批尚未寫入。可返回調整配對。", true);
            return;
        }
        committing = true;
        var files = Included.GroupBy(r => r.Source).ToList();
        foreach (var file in files) await Register(file);
        await LoadPins();
        foreach (var row in Included.Where(r => r.Role == 1))
        {
            var result = await Write("publish", $"建立工作稿　{row.VolumeText} · {row.File}",
                new { source = row.Source, revision = row.Revision, area = row.Area });
            Id(result, "book");
            Received();
        }
        foreach (var row in Included.Where(r => r.Partner != null))
        {
            Row other = row.Partner!;
            var result = await Write("pair", $"指定配對　{row.Display} ↔ {other.Display}" + (Mismatch(row) ? "（已確認卷次或卷別不同）" : ""),
                new { origin = Range(row.Chinese ? other : row), target = Range(row.Chinese ? row : other) });
            Id(result);
            Received();
        }
        page = Page.Done;
        BatchEffects.Text = string.Join(Environment.NewLine, receipts);
        BatchEffects.ScrollToHome();
        Status("保存完成。回系列工房核對配對段落，或開啟新工作稿。");
        await ClearSkipped(files.Count);
    });

    private async Task ClearSkipped(int saved)
    {
        if (rows.DistinctBy(r => r.Source).Count() <= saved) return;
        string outcome = BatchStatus.Text;
        try { await Discard(); Status(outcome); }
        catch (Exception ex) { Status(outcome + " 部分略過的暫存尚未確認清除。" + Reason(ex), true); }
    }

    private void ReportFailure(Exception error)
    {
        if (!Changed && !uncertain)
        {
            Status(Reason(error) + " 請返回調整後重新預覽。", true);
            return;
        }
        page = Page.Done;
        Totals.Text = "保存中斷　·　已確認 " + receipts.Count + " 項";
        var outcome = uncertain ? "結果待查　" : "未完成　";
        BatchEffects.Text = string.Join(Environment.NewLine, receipts.Append(outcome + pending)) +
            "\n\n原預覽（下列為計畫，請以上方紀錄為準）\n" + BatchEffects.Text;
        BatchEffects.ScrollToHome();
        Status(Reason(error) + " 已完成項目會保留。請先回系列核對，只補未完成的項目。", true);
    }
}
