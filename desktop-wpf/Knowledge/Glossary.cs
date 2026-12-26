using System;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;

namespace Workshop.Desktop;

internal sealed partial class KnowledgeWindow
{
    private sealed record Form(string Kind, string Source, string Target);
    private sealed record Term(string Id, int Version, string Kind, string Source,
        string Target, string[] Aliases, string Note, Form[] NameForms)
    {
        public string Label => $"{Kind}　{Source} → {Target}";
        public bool Contains(string query) => string.Join("\n", Label, string.Join("\n", Aliases), Note,
            string.Join("\n", NameForms.Select(f => $"{f.Source} {f.Target}"))).Contains(query, StringComparison.OrdinalIgnoreCase);
    }

    private sealed record Example(int Chapter, string Paragraph, string Unit, string Source, string Target)
    {
        public string ChapterLabel { get; set; } = "";
        public string Label => $"{ChapterLabel}　{Source}\n{(Target.Length > 0 ? Target : "尚無完整選稿")}";
    }

    private Term[]? terms;
    private Term? editing;

    private async Task LoadTerms(string? focus = null)
    {
        terms = await Call<Term[]>(new { action = "terms" });
        if (focus != null) TermQuery.Text = "";
        FilterTerms(focus);
        Notice.Text = "";
    }

    private void SearchTerms(object sender, TextChangedEventArgs e)
    {
        if (terms != null) FilterTerms(null);
    }

    private void FilterTerms(string? focus)
    {
        var rows = terms!.Where(t => t.Contains(TermQuery.Text.Trim())).ToArray();
        TermCount.Text = $"搜尋表記、譯名或別名　{rows.Length} 筆";
        Terms.ItemsSource = rows;
        Terms.SelectedItem = rows.FirstOrDefault(t => t.Id == focus) ?? rows.FirstOrDefault();
        if (Terms.SelectedItem == null) ShowTerm(null);
        else Terms.ScrollIntoView(Terms.SelectedItem);
    }

    private void SelectTerm(object sender, SelectionChangedEventArgs e) => ShowTerm(Terms.SelectedItem as Term);

    private void ShowTerm(Term? term)
    {
        editing = term;
        TermVersion.Text = term != null ? $"第 {term.Version} 版" : "新增詞條";
        Person.IsChecked = term == null || term.Kind == "人物";
        TermKind.IsChecked = term?.Kind == "術語";
        MemoryKind.IsChecked = term?.Kind == "記憶";
        SourceTerm.Text = term?.Source ?? "";
        TargetTerm.Text = term?.Target ?? selected;
        Aliases.Text = string.Join(Environment.NewLine, term?.Aliases ?? []);
        Note.Text = term?.Note ?? "";
        Forms.Text = string.Join("\n", (term?.NameForms ?? []).Select(f => $"{f.Kind}　{f.Source} → {f.Target}"));
        LookUp.IsEnabled = term != null;
        ExampleList.ItemsSource = null;
        ExampleList.Visibility = Visibility.Collapsed;
    }

    private void NewTerm(object sender, RoutedEventArgs e)
    {
        Terms.SelectedItem = null;
        ShowTerm(null);
        SourceTerm.Focus();
    }

    private async void SaveTerm(object sender, RoutedEventArgs e)
    {
        var term = new
        {
            id = editing?.Id, version = editing?.Version ?? 0,
            kind = Person.IsChecked == true ? "人物" : TermKind.IsChecked == true ? "術語" : "記憶",
            source = SourceTerm.Text.Trim(), target = TargetTerm.Text.Trim(),
            aliases = Aliases.Text.Split(['\r','\n'], StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries),
            note = Note.Text
        };
        await Run("正在儲存詞條…", async () =>
        {
            var saved = await Write<JsonElement>(new { action = "save", term });
            Changed = true;
            await LoadTerms(saved.GetProperty("id").GetString());
            Notice.Text = "已儲存本書詞條。既有正文改動 0 處。";
        }, true);
    }

    private void UseTerm(object sender, RoutedEventArgs e)
    {
        if (selected.Length == 0)
        {
            Old.Text = editing?.Target ?? TargetTerm.Text;
            Replacement.Text = TargetTerm.Text == Old.Text ? "" : TargetTerm.Text;
        }
        else
        {
            Old.Text = selected;
            Replacement.Text = TargetTerm.Text;
        }
        Here.IsChecked = true;
        Pages.SelectedItem = Rename;
        Replacement.Focus();
    }

    private async void Examples(object sender, RoutedEventArgs e)
    {
        if (editing == null) return;
        await Run("正在查找已存表記與別名…", async () =>
        {
            var examples = await Call<Example[]>(new { action = "examples", editing.Id });
            foreach (var example in examples) example.ChapterLabel = labels.Get(example.Chapter);
            ExampleList.ItemsSource = examples;
            ExampleList.Visibility = examples.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
            ExampleList.SelectedItem = examples.FirstOrDefault();
            ExampleList.BringIntoView();
            Notice.Text = examples.Length > 0 ? "本書原文例句依出現順序列出，最多顯示 12 段。請核對同名情形。" : "本書原文查無已存表記或別名。";
        });
    }

    private void VisitExample(object sender, RoutedEventArgs e)
    {
        if (ExampleList.SelectedItem is not Example example) return;
        Destination = (example.Chapter, example.Paragraph, example.Unit);
        Close();
    }

    private sealed record Entry(string? Surface, string? Original, string? Quote, string? OriginalQuote,
        string? Speaker, string? Listener, string? Note, string? Kind, string? Form, string? Subject,
        string? Predicate, string? Object, string? Reading);
    private sealed record Claim(string Id, int Revision, string State, string Issue, Entry Item,
        [property: System.Text.Json.Serialization.JsonPropertyName("label")] string? Identity)
    {
        public string Caption => (State switch
        {
            "candidate" => "待核准", "approved" => "已核准", "rejected" => "已駁回",
            "withdrawn" => "已撤回", _ => "來源失效"
        }) + (Item.Kind == "relation" ? $"　{Item.Subject} → {Item.Object} · {Item.Predicate}" :
            $"　{Item.Surface}  {Item.Original}");
        public object Pin => new { Id, Revision };
    }
    private sealed record Inventory(string Title, int Total, Claim[] Items);
    private sealed record Witness(string Language, int Number, string Quote, JsonElement Volume, JsonElement Edition);
    private sealed record Detail(Witness[] Proof, string[] Flags, string Issue, bool Paired);
    private int offset;
    private string query = "";

    private async Task LoadClaims(int position, string? focus = null)
    {
        var inventory = await Call<Inventory>(new { action = "series", query = SeriesQuery.Text, offset = position });
        offset = position;
        query = SeriesQuery.Text;
        SeriesTitle.Text = $"{inventory.Title}　共 {inventory.Total} 筆 · 第 {offset / 30 + 1} 頁";
        Previous.IsEnabled = offset > 0;
        Next.IsEnabled = offset + inventory.Items.Length < inventory.Total;
        Claims.ItemsSource = inventory.Items;
        Claims.SelectedItem = inventory.Items.FirstOrDefault(i => i.Id == focus) ?? inventory.Items.FirstOrDefault();
        Notice.Text = "";
        await LoadEvidence();
    }

    private async void FindClaims(object sender, RoutedEventArgs e)
    {
        int position = query != SeriesQuery.Text ? 0 : sender == Next ? offset + 30 : sender == Previous ? offset - 30 : 0;
        await Run("正在搜尋系列知識…", () => LoadClaims(position));
    }

    private void QueryKeys(object sender, KeyEventArgs e)
    {
        if (e.Key == Key.Enter) { e.Handled = true; FindClaims(sender, e); }
    }

    private async void SelectClaim(object sender, SelectionChangedEventArgs e)
    {
        if (!busy) await Run("正在核對證據…", LoadEvidence);
    }

    private async Task LoadEvidence()
    {
        SaveClaimButton.IsEnabled = false;
        ClaimFields.Visibility = Visibility.Collapsed;
        Proof.Text = "";
        Notice.Text = "";
        if (Claims.SelectedItem is not Claim claim) { Proof.Text = "查無系列紀錄。"; return; }
        if (claim.State == "inactive") { Proof.Text = claim.Issue; return; }
        var detail = await Call<Detail>(new { action = "evidence", claim = claim.Pin });
        var item = claim.Item;
        var kind = item.Kind switch { "name" => "人名", "address" => "稱呼", "term" => "術語",
            "relation" => "人物關係", "style" => "語氣", _ => "系列紀錄" };
        var heading = $"{kind}　·　第 {claim.Revision} 版" +
            (string.IsNullOrWhiteSpace(claim.Identity) ? "" : $"　身分 {claim.Identity}") +
            (string.IsNullOrWhiteSpace(item.Reading) ? "" : $"　讀音 {item.Reading}");
        Proof.Text = string.Join("\n", detail.Proof.Select(Citation).Prepend(heading)
            .Concat(detail.Flags).Append(detail.Issue).Where(s => !string.IsNullOrWhiteSpace(s)));
        EvidenceScroll.ScrollToTop();
        Relation.Visibility = item.Kind == "relation" ? Visibility.Visible : Visibility.Collapsed;
        bool name = item.Kind is "name" or "address";
        Talk.Visibility = name || item.Kind == "style" || !string.IsNullOrEmpty(item.Speaker)
            || !string.IsNullOrEmpty(item.Listener) ? Visibility.Visible : Visibility.Collapsed;
        AddressForm.Visibility = name ? Visibility.Visible : Visibility.Collapsed;
        AddressForm.SelectedValue = item.Form;
        Paired.Visibility = detail.Paired ? Visibility.Visible : Visibility.Collapsed;
        Speaker.Text = item.Speaker ?? "";
        Listener.Text = item.Listener ?? "";
        SubjectName.Text = item.Subject ?? "";
        ObjectName.Text = item.Object ?? "";
        Predicate.Text = item.Predicate ?? "";
        Surface.Text = item.Surface ?? "";
        Original.Text = item.Original ?? "";
        Quote.Text = item.Quote ?? "";
        OriginalQuote.Text = item.OriginalQuote ?? "";
        ClaimNote.Text = item.Note ?? "";
        bool editable = claim.State == "candidate";
        foreach (var field in new[] { Surface, Quote, Original, OriginalQuote, ClaimNote, Speaker, Listener,
                                     SubjectName, ObjectName, Predicate }) field.IsReadOnly = !editable;
        AddressForm.IsEnabled = editable;
        ClaimFields.Visibility = Visibility.Visible;
        SaveClaimButton.IsEnabled = editable;
        static string Citation(Witness w)
        {
            var language = w.Language switch { "ja" => "日文", "zh-Hant" => "繁中", "zh-Hans" => "簡中", _ => w.Language };
            var edition = w.Edition.ToString();
            var label = edition.Length == 0 || edition == w.Language ? "" : $" · {edition}";
            var volume = w.Volume.ToString();
            if (int.TryParse(volume, out int number)) volume = $"第 {number} 卷";
            return $"{language}{label}　{volume} 第 {w.Number} 段　{w.Quote}";
        }
    }

    private async void SaveClaim(object sender, RoutedEventArgs e)
    {
        if (Claims.SelectedItem is not Claim claim || claim.State != "candidate") return;
        var edits = new { surface = Surface.Text, original = Original.Text, quote = Quote.Text,
            originalQuote = OriginalQuote.Text, note = ClaimNote.Text, speaker = Speaker.Text, listener = Listener.Text,
            form = AddressForm.SelectedValue as string ?? claim.Item.Form, subject = SubjectName.Text,
            predicate = Predicate.Text, @object = ObjectName.Text };
        await Run("正在核對引句…", async () =>
        {
            await Write<JsonElement>(new { action = "edit_claim", claim = claim.Pin, edits });
            Changed = true;
            SeriesQuery.Text = "";
            await LoadClaims(0, claim.Id);
            Notice.Text = "已儲存系列候選。仍待核准，沒有變更引用權限。";
        }, true);
    }
}
