using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;

namespace Workshop.Desktop;

internal sealed partial class SeriesBatchWindow
{
    private static readonly string[] Roles = ["", "body", "original", "reference"];
    private static readonly string[] RoleLabels = ["請選擇用途", "翻譯正文 · 建立工作稿", "日文原稿 · 僅供對照", "正確譯本 · 僅供對照"];
    private static readonly string[] Languages = ["und", "ja", "zh-Hans", "zh-Hant"];
    private static readonly string[] LanguageLabels = ["待核對", "日文", "簡體中文", "繁體中文"];
    private List<Row> choices = [];

    private sealed class Row : INotifyPropertyChanged
    {
        public event PropertyChangedEventHandler? PropertyChanged;
        public required string File { get; init; }
        internal required string Source, Edition;
        internal string Snapshot = "", First = "", Last = "", Error = "", Info = "", Sample = "", Area = "";
        internal string Number = "", Kind = "main";
        internal int Role, Lang, Revision;
        internal string[] Sections = [];
        internal bool Include = true, Read, Trust, Cite, Send;
        internal string FileNote = "";
        internal CleanupPlan Cleanup = null!; // Assigned to every usable staged range, shared by file.
        internal Row? Partner;
        internal int Volume => int.TryParse(Number, out int n) ? n : 0;
        internal string VolumeText => (Kind == "main" ? "本篇 " : "短篇 ") + Number;
        internal string Usage => RoleLabels[Role];
        internal string LanguageName => LanguageLabels[Lang];
        internal bool Reference => Role is 2 or 3;
        internal bool Chinese => Role == 3 && Lang == 3;
        internal bool CanPair => (Role, Lang) is (2,1) or (3,2) or (3,3);
        internal string Summary => $"{VolumeText}　{LanguageName}　{Usage}";
        public string Label => Error != "" ? "無法使用 · 已略過" : !Include ? "已略過" : Summary + (Partner == null ? "" : "　已選配對");
        internal string Display => $"{VolumeText} · {LanguageName} · {Edition} · {File}";
        internal void Refresh() => PropertyChanged?.Invoke(this, new(nameof(Label)));
    }

    private static int LanguageIndex(JsonElement area) => Math.Max(0, Array.IndexOf(Languages, Text(area, "language")));

    private void ReadExisting(JsonElement catalog)
    {
        if (Id(catalog, "series") != target) throw new JsonException();
        var labels = SeriesChapters.From(catalog);
        foreach (var source in catalog.GetProperty("sources").EnumerateArray().Where(s => Flag(s, "enabled")))
        foreach (var area in source.GetProperty("areas").EnumerateArray())
        {
            if (Text(area, "role") is not ("reference" or "original")) continue;
            existing.Add(new()
            {
                Source = Id(source, "source"), Revision = source.GetProperty("revision").GetInt32(),
                File = Text(source, "filename"), Edition = Text(source, "edition"),
                First = Id(area, "first"), Last = Id(area, "last"), Area = Id(area),
                Kind = Text(area, "kind"), Number = area.GetProperty("volume").ToString(),
                Role = Array.IndexOf(Roles, Text(area, "role")), Lang = LanguageIndex(area),
                Read = Flag(area, "read"), Trust = Flag(area, "trusted"), Cite = Flag(area, "cite"), Send = Flag(area, "send"),
                Info = labels.SourceRange(Id(source, "source"), Id(area, "first"), Id(area, "last"))
            });
        }
    }

    private async Task AddRanges(JsonElement entry)
    {
        var file = Text(entry, "filename");
        var source = Id(entry);
        var edition = Path.GetFileNameWithoutExtension(file);
        if (edition.Length > 80) edition = edition[..80];
        void Failed(string error) => rows.Add(new() { File = file, Source = source, Edition = edition,
            Include = false, Error = error == "" ? "無法取得章節，請確認檔案與編碼。" : error });
        if (Text(entry, "stage") != "ready") { Failed(Text(entry, "error")); return; }
        JsonElement preview, detail;
        try
        {
            preview = await Call($"{BatchRoute}/entries/{source}/source-preview", new { });
            detail = await Call($"{BatchRoute}/entries/{source}");
        }
        catch (CoreRefusal ex) { Failed(ex.Message); return; }
        if (Id(preview, "asset") != source || Id(detail) != source ||
            Text(detail.GetProperty("scan").GetProperty("manuscript"), "sha256") != Text(preview, "snapshot"))
            throw new JsonException();
        var cleanup = CleanupPlan.Read(detail);
        if (preview.GetProperty("areas").GetArrayLength() == 0) { Failed("找不到可用章節。"); return; }
        string note = Text(entry, "encoding") == "" ? "" : "　" + Text(entry, "encoding");
        if (Flag(entry, "language_conflict")) note += "　語言與書籍標記不符，請試讀確認。";
        if (entry.TryGetProperty("duplicate", out var duplicate) && duplicate.ValueKind == JsonValueKind.Object)
            note += $"　書庫已有相同工作「{Text(duplicate, "title")}」，本批只建立獨立副本。";
        foreach (var range in Ranges(preview))
        {
            if (range.Sample == "") { Failed($"「{range.Info}」範圍沒有可用正文。"); continue; }
            var language = LanguageIndex(range.Area);
            rows.Add(new()
            {
                Source = source, File = file, Edition = edition, FileNote = note, Info = range.Info + note,
                Snapshot = Text(preview, "snapshot"), Sample = range.Sample, First = range.Sections[0],
                Last = range.Sections[^1], Sections = range.Sections, Cleanup = cleanup,
                Number = range.Area.GetProperty("volume").ToString(), Kind = Text(range.Area, "kind"),
                Lang = language, Role = language switch { 1 => 2, 3 => 3, _ => 0 }
            });
        }
    }

    private sealed record SectionRange(JsonElement Area, string[] Sections, string Sample, string Info);

    private static IEnumerable<SectionRange> Ranges(JsonElement preview)
    {
        var sections = preview.GetProperty("sections").EnumerateArray().ToArray();
        var areas = preview.GetProperty("areas");
        var indices = sections.Select((s, i) => (Key: Id(s), i)).ToDictionary(p => p.Key, p => p.i);
        var labels = ChapterLabels.From(sections.Select((s, i) => (i, Text(s, "title"))));
        foreach (var area in areas.EnumerateArray())
        {
            string first = Id(area, "first"), last = Id(area, "last");
            var part = sections[indices[first]..(indices[last] + 1)];
            var usable = part.Where(s => !Flag(s, "placeholder") && s.GetProperty("blocks").GetInt32() > 0 &&
                Text(s, "role") is not ("illustration" or "publication" or "contents")).ToArray();
            string info = $"{part.Length} 節　{labels.Get(indices[first])}" +
                (first == last ? "" : " ～ " + labels.Get(indices[last]));
            info += $"　保留 {part.Sum(s => s.GetProperty("blocks").GetInt32())} 個非空區塊";
            yield return new(area, part.Select(s => Id(s)).ToArray(), usable.Length == 0 ? "" : Id(usable[0]), info);
        }
    }

    private async void ReviewCleanup(object sender, RoutedEventArgs e)
    {
        if (busy || page != Page.Arrange || BatchRows.SelectedItem is not Row { Include: true } row) return;
        var dialog = new CleanupWindow(row.File, row.Cleanup) { Owner = this };
        if (dialog.ShowDialog() != true) return;
        var plan = dialog.Draft;
        if (row.Cleanup.Extras == plan.Extras && row.Cleanup.Spacing == plan.Spacing &&
            row.Cleanup.Kept.Order().SequenceEqual(plan.Kept.Order())) return;
        await Run(async () =>
        {
            Status("重新核對清理後的章節與範圍…");
            var preview = await Call($"{BatchRoute}/entries/{row.Source}/source-preview", new
            {
                settings = new { clean_extras = plan.Extras, clean_spacing = plan.Spacing, keep_groups = plan.Kept }
            });
            if (Id(preview, "asset") != row.Source || Text(preview, "snapshot") != row.Snapshot)
                throw new InvalidOperationException("來源快照已變更，請重新掃描。");
            // Restoring an entire EPUB credit sheet can move either endpoint.
            // Match on surviving sections, never on editable volume numbers or list order.
            var same = rows.Where(r => r.Source == row.Source && r.Error == "").ToArray();
            var ranges = Ranges(preview).Where(r => r.Sample != "").ToArray();
            var lookup = ranges.SelectMany(r => r.Sections.Select(s => (s, r))).ToDictionary(x => x.s, x => x.r);
            var mapped = same.Select(r => r.Sections.Where(lookup.ContainsKey).Select(s => lookup[s]).Distinct().ToArray()).ToArray();
            if (same.Length != ranges.Length || mapped.Any(m => m.Length != 1) ||
                mapped.Select(m => m[0]).Distinct().Count() != same.Length)
                throw new InvalidOperationException("清理後無法逐卷對應原範圍，未套用。請改用單檔系列匯入。");
            foreach (var (item, match) in same.Zip(mapped))
            {
                var range = match[0];
                item.First = range.Sections[0];
                item.Last = range.Sections[^1];
                item.Sections = range.Sections;
                item.Sample = range.Sample;
                item.Info = range.Info + item.FileNote;
                item.Cleanup = plan;
                item.Read = item.Trust = item.Cite = false;
                item.Partner = null;
                item.Refresh();
            }
            foreach (var other in rows.Where(r => r.Partner?.Source == row.Source)) { other.Partner = null; other.Refresh(); }
            ShowRow(row);
            Status(same.Any(r => r.Reference)
                ? "同檔範圍已更新，請重新確認授權與配對。尚未保存。"
                : "清理已套用到同檔各範圍的預覽。尚未保存。");
        });
    }

    private void RowSelected(object sender, SelectionChangedEventArgs e)
    {
        if (BatchRows.SelectedItem is Row row) ShowRow(row);
    }

    private void ShowRow(Row row)
    {
        updating = true;
        FileNameText.Text = row.File;
        FileNameText.ToolTip = row.File;
        BatchInclude.IsEnabled = row.Error == "";
        BatchInclude.IsChecked = row.Include;
        RangeText.Text = row.Error == "" ? row.Info : row.Error;
        BatchCleanupSummary.Text = row.Cleanup?.Summary ?? "";
        BatchCleanup.Visibility = Show(row.Cleanup?.HasChanges == true);
        BatchRole.SelectedIndex = row.Role;
        BatchLanguage.SelectedIndex = row.Lang;
        BatchKind.SelectedIndex = row.Kind == "main" ? 0 : 1;
        BatchVolume.Text = row.Number;
        BatchEdition.Text = row.Edition;
        Excerpt.Text = "";
        RefreshFields(row);
        updating = false;
        Details.ScrollToTop();
    }

    private void RefreshFields(Row row)
    {
        Fields.Visibility = Show(row.Include);
        Permissions.Visibility = Show(row.Reference);
        WorkHint.Visibility = Show(row.Role == 1);
        BatchRead.IsChecked = row.Read;
        BatchTrust.IsChecked = row.Trust;
        BatchCite.IsChecked = row.Cite;
        // For a new pair select the translated side from the Japanese or Simplified
        // Chinese row. A new translation can also be paired to an existing original.
        choices = row.Include && row.CanPair ? rows.Concat(existing)
            .Where(r => r.Include && r.CanPair && r.Chinese != row.Chinese && (!row.Chinese || r.Area != ""))
            .OrderByDescending(r => r.Kind == row.Kind && r.Volume == row.Volume).ToList() : [];
        BatchPair.ItemsSource = choices.Select(r => (r.Area == "" ? "本批 · " : "已有 · ") + r.Display).Prepend("暫不配對").ToArray();
        BatchPair.SelectedIndex = row.Partner == null ? 0 : choices.IndexOf(row.Partner) + 1;
        PairHint.Text = row.Partner != null ? row.Partner.Display : row.Chinese
            ? "同批請從日文原稿或簡中對照本選取此譯本。這裡可選已有來源。"
            : "可選同批或已有的繁中譯本。只標示範圍，段落需另行核對。";
    }

    private void Edited(object sender, RoutedEventArgs e)
    {
        if (updating || BatchRows.SelectedItem is not Row row) return;
        updating = true;
        row.Include = BatchInclude.IsChecked == true;
        row.Role = BatchRole.SelectedIndex;
        if (sender == BatchRole)
        {
            if (row.Role == 2) BatchLanguage.SelectedIndex = 1;
            if (row.Role == 3 && BatchLanguage.SelectedIndex < 2) BatchLanguage.SelectedIndex = 3;
        }
        row.Lang = BatchLanguage.SelectedIndex;
        row.Number = BatchVolume.Text.Trim();
        row.Kind = BatchKind.SelectedIndex == 0 ? "main" : "extra";
        foreach (var same in rows.Where(r => r.Source == row.Source)) same.Edition = BatchEdition.Text.Trim();
        if (sender == BatchPair)
            row.Partner = BatchPair.SelectedIndex > 0 ? choices[BatchPair.SelectedIndex - 1] : null;
        if (sender == BatchRole || sender == BatchLanguage || sender == BatchInclude)
        {
            row.Read = row.Trust = row.Cite = false;
            row.Partner = null;
            foreach (var other in rows.Where(r => r.Partner == row)) { other.Partner = null; other.Refresh(); }
            Status("用途、語言或納入狀態改變後，請重新確認這一列的授權與配對。");
        }
        else
        {
            row.Read = BatchRead.IsChecked == true;
            row.Trust = BatchTrust.IsChecked == true;
            row.Cite = BatchCite.IsChecked == true;
        }
        row.Refresh();
        if (sender == BatchPair)
            PairHint.Text = row.Partner?.Display ?? "尚未指定配對。";
        else if (sender != BatchEdition) RefreshFields(row);
        updating = false;
    }

    private void MoveRow(object sender, RoutedEventArgs e)
    {
        int index = BatchRows.SelectedIndex;
        int next = index + (sender == BatchUp ? -1 : 1);
        if (index < 0 || next < 0 || next >= rows.Count) return;
        rows.Move(index, next);
        BatchRows.SelectedIndex = next;
        BatchRows.ScrollIntoView(rows[next]);
    }

    private void NumberRows(object sender, RoutedEventArgs e)
    {
        if (!Confirm("依目前順序，將各用途、語言與卷別分組，分別從第 1 卷開始重編。略過的列會保留。繼續？")) return;
        foreach (var group in rows.Where(r => r.Include).GroupBy(r => (r.Kind, r.Role, r.Lang)))
        {
            int i = 0;
            foreach (var r in group) { r.Number = (++i).ToString(); r.Refresh(); }
        }
        if (BatchRows.SelectedItem is Row row) BatchVolume.Text = row.Number;
        Status("已重編本批卷號。請確認配對的兩側與現有系列卷次。");
    }

    private async void ReadSample(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        if (BatchRows.SelectedItem is not Row row || !row.Include) return;
        var data = await Call($"{BatchRoute}/entries/{row.Source}/paragraphs?section={row.Sample}");
        Excerpt.Text = string.Join("\n", data.GetProperty("items").EnumerateArray().Select(p => Text(p, "text"))
            .Where(t => !string.IsNullOrWhiteSpace(t)).Take(5));
        if (Excerpt.Text.Length == 0) Excerpt.Text = "本節沒有可試讀的文字。";
        if (Excerpt.Text.Length > 900) Excerpt.Text = Excerpt.Text[..900] + "…";
        await Details.Dispatcher.InvokeAsync(() => Details.ScrollToBottom());
    });
}
