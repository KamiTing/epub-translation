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
        internal bool Include = true, Read, Trust, Cite;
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
                Read = Flag(area, "read"), Trust = Flag(area, "trusted"), Cite = Flag(area, "cite")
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
        JsonElement preview;
        try { preview = await Call($"{BatchRoute}/entries/{source}/source-preview", new { }); }
        catch (CoreRefusal ex) { Failed(ex.Message); return; }
        if (Id(preview, "asset") != source) throw new JsonException();
        var sections = preview.GetProperty("sections").EnumerateArray().ToArray();
        var areas = preview.GetProperty("areas");
        if (areas.GetArrayLength() == 0) { Failed("找不到可用章節。"); return; }
        var indices = sections.Select((s, i) => (Key: Id(s), i)).ToDictionary(p => p.Key, p => p.i);
        foreach (var area in areas.EnumerateArray())
        {
            string first = Id(area, "first"), last = Id(area, "last");
            var part = sections[indices[first]..(indices[last] + 1)];
            var usable = part.Where(s => !Flag(s, "placeholder") && s.GetProperty("blocks").GetInt32() > 0 &&
                Text(s, "role") is not ("illustration" or "publication" or "contents")).ToArray();
            if (usable.Length == 0) { Failed($"「{Text(part[0], "title")}」範圍沒有可用正文。"); continue; }
            var language = LanguageIndex(area);
            string info = $"{part.Length} 節　{Text(part[0], "title")}" + (first == last ? "" : " ～ " + Text(part[^1], "title"));
            if (Text(entry, "encoding") != "") info += "　" + Text(entry, "encoding");
            if (Flag(entry, "language_conflict")) info += "　語言與書籍標記不符，請試讀確認。";
            if (entry.TryGetProperty("duplicate", out var duplicate) && duplicate.ValueKind == JsonValueKind.Object)
                info += $"　書庫已有相同工作「{Text(duplicate, "title")}」。";
            rows.Add(new()
            {
                Source = source, File = file, Edition = edition, Info = info, Sample = Id(usable[0]),
                Snapshot = Text(preview, "snapshot"), First = first, Last = last, Sections = part.Select(s => Id(s)).ToArray(),
                Number = area.GetProperty("volume").ToString(), Kind = Text(area, "kind"),
                Lang = language, Role = language switch { 1 => 2, 3 => 3, _ => 0 }
            });
        }
    }

    private void RowSelected(object sender, SelectionChangedEventArgs e)
    {
        if (BatchRows.SelectedItem is not Row row) return;
        updating = true;
        FileNameText.Text = row.File;
        FileNameText.ToolTip = row.File;
        BatchInclude.IsEnabled = row.Error == "";
        BatchInclude.IsChecked = row.Include;
        RangeText.Text = row.Error == "" ? row.Info : row.Error;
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
