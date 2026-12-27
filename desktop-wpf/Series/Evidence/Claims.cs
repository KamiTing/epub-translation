using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using J = System.Text.Json.JsonElement;

namespace Workshop.Desktop;

internal sealed partial class SeriesEvidenceWindow
{
    private J inventory, detail;
    private string? runFilter;
    private object? groupFilter;
    private int groupPage;

    private async void ReadClaims(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        if (sender == ClearRun) runFilter = null;
        if (sender != PrevClaims && sender != NextClaims) groupFilter = null;
        await LoadClaims(sender == PrevClaims ? N(inventory, "offset") - 30 : sender == NextClaims ? N(inventory, "offset") + 30 :
                         sender == LeaveGroup ? groupPage : 0);
    });
    private async void SearchKey(object sender, KeyEventArgs e)
    {
        if (e.Key != Key.Enter) return;
        e.Handled = true;
        await Run(() => { groupFilter = null; return LoadClaims(0); });
    }
    private static readonly Choice[] StyleOptions =
    {
        new("dialogue", "對話語氣（引號內）"),
        new("narration", "敘述風格（引號外）"),
        new("general", "一般文體（不限引號內外）")
    };
    private void ShowRelation(J item, bool candidate)
    {
        bool enable = candidate && S(item, "kind") == "relation" && S(detail, "issue") == "";
        RelationScope.Visibility = Show(enable);
        SubjectPerson.ItemsSource = ObjectPerson.ItemsSource = null;
        if (!enable) return;
        string left = S(item, "subject"), right = S(item, "object");
        RelationTitle.Text = $"核對關係　{left} → {S(item, "predicate")} → {right}";
        SubjectName.Text = $"主體　{left}";
        ObjectName.Text = $"對象　{right}";
        IEnumerable<Choice> Choices(string side) => A(Field(detail, "relation_choices"), side)
            .Select(x => new Choice(S(x, "entity"),
                $"{S(x, "label")}　·　{S(x, "edition")} 卷 {N(x, "volume")}　{S(x, "chapter")} 第 {N(x, "number")} 段", x))
            .Prepend(new Choice("", "未連結"));
        Fill(SubjectPerson, Choices("subject"));
        Fill(ObjectPerson, Choices("object"));
    }
    private static string Form(J item, string use = "")
    {
        string kind = S(item, "kind") switch { "name" => "姓名", "address" => "稱呼", "term" => "術語",
            "style" => StyleOptions.FirstOrDefault(x => x.Id == use)?.Caption ?? "文體", "relation" => "關係", _ => "" };
        string format = S(item, "form") switch { "full" => "全名", "short" => "簡稱", "nickname" => "暱稱",
            "honorific" => "敬稱", "title" => "職稱", "self" => "自稱", _ => "" };
        string from = S(item, "original");
        return $"{kind} {format}　{(from == "" ? "" : from + " → ")}{S(item, "surface")}".Trim();
    }
    private async Task LoadClaims(int offset, string? id = null)
    {
        ClearRun.Visibility = Show(runFilter != null);
        LeaveGroup.Visibility = Show(groupFilter != null);
        GroupForms.Visibility = Show(groupFilter == null);
        InspectNames.IsEnabled = false;
        Claims.ItemsSource = null;
        ResetDetail();
        inventory = await Reference("items", new { offset, run = runFilter, state = Pick(StateFilter).Id, query = Query.Text.Trim(),
            fold = groupFilter == null && GroupForms.IsChecked == true, group = groupFilter });
        if (offset > 0 && offset >= N(inventory, "total")) { await LoadClaims(0, id); return; }
        var counts = Field(inventory, "counts");
        string summary = groupFilter != null ? $"同寫法 {N(inventory, "total")} 筆" :
            N(inventory, "matches") > N(inventory, "total") ? $"{N(inventory, "matches")} 筆，收合為 {N(inventory, "total")} 項" : $"查到 {N(inventory, "total")} 項";
        Counts.Text = (runFilter == null ? "" : "限定一批　·　") + summary + $"　｜　全系列待核准 {N(counts, "candidate")}　已核准 {N(counts, "approved")}　已撤回 {N(counts, "withdrawn")}　失效 {N(counts, "inactive")}";
        int eligible = A(inventory, "items").Count(r => Yes(r, "bulk_eligible"));
        InspectNames.IsEnabled = eligible > 0;
        InspectNames.Content = $"集中核對全名（本頁 {eligible}）";
        PrevClaims.IsEnabled = offset > 0;
        NextClaims.IsEnabled = offset + 30 < N(inventory, "total");
        ClaimCount.Text = Position(inventory);
        Fill(Claims, A(inventory, "items").Select(row => new Choice(S(row, "id"),
            $"{Status(S(row, "state"))} · 第 {N(row, "revision")} 版　{S(row, "label")}\n" +
                (S(row, "state") == "inactive" ? S(row, "issue") + " · " + S(row, "id")[..8] : Form(Field(row, "item"), S(row, "style_use"))) +
                (N(row, "entries") > 1 ? $"\n{N(row, "entries")} 筆 · {N(row, "appearances")} 處出現 · {N(row, "repeated")} 筆重複" : ""), row)), id);
        Notice.Text = Claims.Items.Count == 0 ? "此範圍沒有候選。可改查其他狀態或重新提取不同段落。" : "選一項核對出處。已失效項目只能查看歷史引用。";
    }
    private void ClaimChanged(object sender, SelectionChangedEventArgs e) => ResetDetail();
    private void ResetDetail()
    {
        Details.Visibility = Visibility.Collapsed;
        detail = default;
        ClaimTitle.Text = Claims.SelectedItem is Choice c ? c.Caption : "";
        InspectClaim.IsEnabled = Claims.SelectedItem is Choice;
        InspectClaim.Content = Claims.SelectedItem is Choice v && N(v.Data, "entries") > 1 ? "展開每筆證據" :
            Claims.SelectedItem is Choice r && S(r.Data, "state") == "inactive" ? "歷史引用" : "核對出處";
        DetailsScroll.ScrollToHome();
    }
    private async void Inspect(object sender, RoutedEventArgs e) => await Run(LoadDetail);
    private async Task LoadDetail()
    {
        ResetDetail();
        var row = Pick(Claims).Data;
        if (N(row, "entries") > 1)
        {
            groupPage = N(inventory, "offset");
            groupFilter = Pin(row);
            await LoadClaims(0);
            Notice.Text = "這些寫法相同，可能指不同人。請逐筆看出處，再決定是否連結身分。";
            return;
        }
        if (S(row, "state") == "inactive")
        {
            // A receipt identifies the work and the affected paragraph. Do not
            // request excerpts, identities or quotes under an expired grant.
            Proof.Clear();
            Proof.Visibility = Approval.Visibility = Approved.Visibility = Visibility.Collapsed;
            Flags.Text = S(row, "issue");
            await ShowUsage(row);
            History.Visibility = Details.Visibility = Visibility.Visible;
            Notice.Text = "只顯示歷史引用，不能再讀取本項的來源或新增授權。";
            return;
        }
        Proof.Visibility = Visibility.Visible;
        detail = await Reference("detail", Pin(row));
        if (S(Field(detail, "claim"), "id") != S(row, "id") || N(Field(detail, "claim"), "revision") != N(row, "revision"))
            throw new InvalidOperationException("候選版本不符，請重新查詢。");
        var item = Field(detail, "item");
        bool candidate = S(detail, "state") == "candidate", approved = S(detail, "state") == "approved";
        Approval.Visibility = Show(candidate);
        ShowRelation(item, candidate);
        bool classify = candidate && S(item, "kind") == "style" && S(detail, "direction") == "zh-only";
        StyleScope.Visibility = Show(classify);
        StyleUse.ItemsSource = classify ? StyleOptions : null;
        StyleUse.SelectedItem = classify ? StyleOptions.FirstOrDefault(x => x.Id == S(row, "style_use")) : null;
        Approved.Visibility = Show(approved);
        History.Visibility = Show(approved || S(detail, "state") == "withdrawn");
        Flags.Text = string.Join("\n", Strings(detail, "flags").Append(S(detail, "issue")).Append(S(row, "restriction")).Where(t => t != ""));
        var text = new StringBuilder();
        foreach (var (source, title) in SourceChapters(detail))
            text.AppendLine($"{S(source, "edition")} · 卷{N(source, "volume")} · {title}　" +
                $"{(Yes(source, "trusted") ? "已信任" : "未信任")}／{(Yes(source, "cite") ? "可引用" : "不可引用")}／{(Yes(source, "send") ? "可外送" : "僅本機")}");
        foreach (var p in A(detail, "proof"))
            text.AppendLine($"\n{SourceLanguage(S(p, "language"))}　第 {N(p, "number")} 段　{S(p, "text")}\n{S(p, "quote")}");
        if (A(detail, "proof").Length == 0)
            text.AppendLine($"\n未通過定位的引句\n{S(item, "quote")}\n{S(item, "original_quote")}");
        foreach (var (key, label) in new[] { ("speaker","說話者"), ("listener","對象"), ("reading","讀音"),
            ("subject","主體"), ("predicate","關係"), ("object","客體"), ("note","說明") })
            if (S(item, key) != "") text.AppendLine($"{label}　{S(item, key)}");
        if (approved && S(item, "kind") == "relation")
        {
            foreach (var (side, label) in new[] { ("subject", "主體"), ("object", "對象") })
            {
                string key = S(Field(detail, "context"), side + "_entity");
                string selected = S(A(inventory, "identities").FirstOrDefault(i => S(i, "id") == key), "label");
                text.AppendLine($"{label}連結　{(key == "" ? "未連結" : selected == "" ? "依據待核對" : selected)}");
            }
        }
        foreach (var other in A(detail, "comparison"))
        {
            string label = S(A(inventory, "identities").FirstOrDefault(i => S(i, "id") == S(other, "entity")), "label");
            text.AppendLine($"\n需辨別　{Form(Field(other, "item"))} · {label} · {Status(S(other, "state"))}");
            foreach (var p in A(other, "proof")) text.AppendLine($"{S(p, "edition")} 第 {N(p, "number")} 段　{S(p, "quote")}");
        }
        text.AppendLine("\n選取的來源段落");
        foreach (var r in A(detail, "rows"))
            text.AppendLine($"第 {N(r, "number")} 段　" + string.Join("\n", Strings(r, "other").Concat(Strings(r, "target"))) + LocalReadings(r));
        text.AppendLine("\n版本紀錄　" + string.Join(" ← ", A(detail, "history").Select(h => $"{N(h, "revision")} {Status(S(h, "state"))}")));
        Proof.Text = text.ToString();
        Proof.ScrollToHome();

        bool identify = S(item, "kind") is "name" or "address" or "term";
        LinkIdentity.Visibility = Show(identify);
        string kind = S(item, "kind") == "term" ? "term" : "person";
        Fill(Identity, A(inventory, "identities").Where(i => S(i, "kind") == kind)
            .Select(i => new Choice(S(i, "id"), "連結至 " + S(i, "label")))
            .Prepend(new Choice("new", "另建身分，右側填辨識名稱")), S(row, "entity"));
        IdentityName.Text = S(item, "surface");
        Approve.IsEnabled = S(detail, "issue") == "" && A(detail, "meta").All(m => Yes(m, "trusted"));
        if (History.Visibility == Visibility.Visible) await ShowUsage(row);
        if (approved)
        {
            // Mirror reference_delivery._language without widening the core's grants.
            var language = S(detail, "direction") switch
            {
                "ja-zh" => "ja",
                "zh-zh" or "zh-only" when Strings(detail, "languages").FirstOrDefault() == "zh-Hant" => "zh-Hans",
                _ => ""
            };
            var works = A(catalog, "works");
            var targets = works.Where(w => language != "" && (S(w, "language") == language ||
                    A(w, "sections").Any(c => S(c, "language") == language)))
                .Select(w => new Choice(S(w, "book"), WorkName(S(w, "book")) + " · " + SourceLanguage(S(w, "language")), w));
            if (S(detail, "direction") == "zh-only" && language == "zh-Hans" &&
                S(item, "kind") is "name" or "address" or "term")
                targets = targets.Concat(works.Where(w => S(w, "language") == "ja" ||
                    A(w, "sections").Any(c => S(c, "language") == "ja"))
                    .Select(w => new Choice("lookup-" + S(w, "book"), WorkName(S(w, "book")) + " · 日文，僅供人工查閱", w)));
            Fill(Works, targets);
            Fill(Bindings, A(row, "bindings").Select(b => new Choice(S(b, "id"),
                $"{WorkName(S(b, "book"))} · {S(b, "description")} · {(Yes(b, "lookup_only") ? "人工查閱" :
                    N(b, "include_example") == 1 || Yes(b, "include_example") ? "含引句" : "僅對應")}" +
                    (N(b, "include_analysis") == 1 || Yes(b, "include_analysis") ? " · 長篇核對譯名" : ""), b)));
            Unbind.IsEnabled = Bindings.SelectedItem != null;
            Grant.Visibility = Show(Yes(row, "citable") && Works.Items.Count != 0);
            Examples.IsChecked = false;
            VerifyNames.IsChecked = false;
            ResetRange();
            if (language == "") Flags.Text += "\n這是單語索引，還沒有可用的繁中對應。";
            else if (Works.Items.Count == 0) Flags.Text += $"\n請先在本系列加入{SourceLanguage(language)}工作稿。";
            else if (S(detail, "direction") == "zh-only") Flags.Text += "\n日文工作只開放本機查閱。請在「卷內搜尋與引用」另行指定原詞。";
        }
        Details.Visibility = Visibility.Visible;
        Notice.Text = classify ? "對照中文引句選擇適用範圍。拿不準時可直接留待確認。" :
            approved ? "可撤回單一範圍或整項核准。往下捲動可新增範圍。" :
            candidate ? "核准前請核對雙側引句、說話者及同名情況。核准後另行指定適用範圍。" : "僅供查閱歷史。";
    }

    private void IdentityChanged(object sender, SelectionChangedEventArgs e) =>
        IdentityName.IsEnabled = Identity.SelectedItem is Choice { Id: "new" };
    private async Task ShowUsage(J row)
    {
        var data = await Reference("usage", Pin(row));
        string Entry(J entry)
        {
            string chapter = Field(entry, "chapter").ValueKind == System.Text.Json.JsonValueKind.Number
                ? $" · {chapterLabels.Work(S(entry, "book"), N(entry, "chapter"))}" : "";
            var positions = A(entry, "paragraphs");
            if (positions.Length > 0) chapter += $" 第 {string.Join("、",positions.Select(p => p.GetInt32()))} 段";
            string stage = S(entry, "stage") switch { "translate" => "初譯", "understand" or "understanding" => "長篇理解", "audit" => "審核", var s => s };
            return $"{S(entry, "title")}{chapter} · {stage} · {S(entry, "status")} · {N(entry, "count")} 次";
        }
        Usage.Text = $"共 {N(data, "total")} 次　{S(data, "note")}\n" + string.Join("\n", A(data, "items").Select(Entry));
        Usage.ScrollToHome();
    }
    private async Task ReloadClaim(string message)
    {
        var id = Pick(Claims).Id;
        groupFilter = null;
        ResetDetail();
        Query.Clear();
        StateFilter.SelectedIndex = 0;
        await LoadClaims(0, id);
        if (Claims.SelectedItem is Choice current && current.Id == id) await LoadDetail();
        Notice.Text = message;
    }
    private async void Decide(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        var row = Pick(Claims).Data;
        string decision = (string)((Button)sender).Tag;
        bool identify = decision == "approve" && LinkIdentity.Visibility == Visibility.Visible;
        string? entity = identify ? Pick(Identity).Id : null;
        string? label = entity == "new" ? IdentityName.Text.Trim() : null;
        if (label == "") throw new InvalidOperationException("請填寫新身分的辨識名稱。");
        string identity = !identify ? "" : entity == "new" ? $"另建身分「{label}」" : Pick(Identity).Caption;
        Choice? style = null;
        Dictionary<string, object>? links = null;
        if (decision == "approve" && RelationScope.Visibility == Visibility.Visible)
        {
            var subject = Pick(SubjectPerson);
            var target = Pick(ObjectPerson);
            if (subject.Id != "" && subject.Id == target.Id)
                throw new InvalidOperationException("關係兩端不能連到同一人。請核對稱呼或保留未連結。");
            links = new();
            if (subject.Id != "") links["subject"] = Pin(subject.Data);
            if (target.Id != "") links["object"] = Pin(target.Data);
            identity = $"{RelationTitle.Text}\n主體　{subject.Caption}\n對象　{target.Caption}";
        }
        if (decision == "approve" && StyleScope.Visibility == Visibility.Visible)
        {
            style = StyleUse.SelectedItem as Choice ?? throw new InvalidOperationException("請先選擇這筆文體適用於對話、敘述或一般用字。");
            identity = style.Caption;
        }
        string action = decision switch
        {
            "approve" => $"已核對出處、歧義與適用對象，確定核准？\n{identity}\n{Flags.Text}\n核准不會自動開放跨卷引用。",
            "reject" => "確定駁回此候選？",
            _ => $"確定撤回整項核准及 {A(row, "bindings").Length} 筆有效範圍？不會修改人工定案與舊成品。"
        };
        if (!Confirm("核對系列證據", ClaimTitle.Text + "\n" + action)) return;
        if (links != null)
            await Save("decide", new { claim = Pin(row), decision, relation_links = links, confirmed = true });
        else if (style != null)
            await Save("decide", new { claim = Pin(row), decision, context = new { style_use = style.Id }, confirmed = true });
        else
            await Save("decide", new { claim = Pin(row), decision, entity, label, confirmed = decision == "approve" });
        await ReloadClaim(decision switch
        {
            "approve" => "已核准。往下捲動可設定跨卷引用的起訖位置。",
            "reject" => "已駁回這筆候選。", _ => "已撤回核准，停止後續引用。"
        });
    });
}
