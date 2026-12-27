using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using J = System.Text.Json.JsonElement;

namespace Workshop.Desktop;

internal sealed partial class SeriesEvidenceWindow
{
    private J chapters, document;
    private Choice[] rightChapters = [];
    private Dictionary<string, string> leftBlocks = [], rightBlocks = [];
    private void PairChanged(object sender, SelectionChangedEventArgs e) => PairChangedCore();
    private void PairChangedCore()
    {
        chapters = default;
        rightChapters = [];
        FirstChapter.ItemsSource = SecondChapter.ItemsSource = null;
        LoadPair.IsEnabled = Pairs.SelectedItem != null;
        MatchText.IsEnabled = Pairs.SelectedItem is Choice pair && S(pair.Data, "direction") == "ja-zh";
        ResetGroups();
        PairSummary.Text = Pairs.SelectedItem != null
            ? "選擇已登錄的配對，讀取兩側章節。只有兩側各自授權引用的來源可跨卷取用。"
            : "尚無有效的來源配對。請先在批次整理指定繁中譯本和對應原稿。";
    }
    private async void OpenPair(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        PairChangedCore();
        var pair = Pick(Pairs).Data;
        bool compare = sender == MatchText;
        if (compare) Notice.Text = "正在本機比對兩側已授權的章節，不會呼叫模型。";
        chapters = await Read("/alignment", new { pair = Pin(pair), compare_text = compare });
        // Validate both sides before exposing either selector. Changing the
        // left selection then only changes the suggestions on the right.
        var origin = Field(pair, "origin");
        var target = Field(pair, "target");
        rightChapters = A(chapters, "right").Select(s => ChapterChoice(target, s)).ToArray();
        Fill(FirstChapter, A(chapters, "left").Select(s => ChapterChoice(origin, s)));
        LoadSecond();
        if (compare) Notice.Text = "正文比對已完成，只有確認的段落可用於雙語提取。";
    });
    private void FirstChanged(object sender, SelectionChangedEventArgs e) => LoadSecond();
    private void LoadSecond()
    {
        if (FirstChapter.SelectedItem is not Choice first) return;
        var hints = A(A(chapters, "proposals").FirstOrDefault(c => S(c, "section") == first.Id), "options");
        var saved = A(chapters, "saved").Where(d => S(d, "left") == first.Id).ToArray();
        var options = rightChapters.AsEnumerable();
        if (Yes(chapters, "compared"))
            options = options.OrderBy(s =>
            {
                int rank = Array.FindIndex(hints, h => S(h, "section") == s.Id);
                return rank < 0 ? int.MaxValue : rank;
            });
        Fill(SecondChapter, options.Select(s =>
        {
            var prior = saved.FirstOrDefault(d => S(d, "right") == s.Id);
            string why = S(hints.FirstOrDefault(h => S(h, "section") == s.Id), "reason");
            if (S(prior, "id") != "") why = $"已確認 {N(prior, "confirmed")} 組";
            return why == "" ? s : s with { Caption = $"{s.Caption} · {why}", MainText = $"{s.MainText} · {why}" };
        }), S(saved.FirstOrDefault(), "right"));
        ResetGroups();
        if (Yes(chapters, "compared"))
            PairSummary.Text = hints.Length == 0 ? "正文線索不足，請自行核對右側章節。"
                : $"右側前 {hints.Length} 項有正文線索。不同版本可能改寫或調序，請核對實際段落。";
    }
    private void ChapterChanged(object sender, SelectionChangedEventArgs e) => ResetGroups();
    private void ResetGroups()
    {
        document = default;
        Groups.ItemsSource = null;
        Grouping.IsEnabled = false;
        LoadGroups.IsEnabled = FirstChapter.SelectedItem != null && SecondChapter.SelectedItem != null;
        PairSummary.Text = "請逐組確認。章名相同或順序接近仍可能是不同內容。";
    }
    private async void OpenGroups(object sender, RoutedEventArgs e) => await Run(() => LoadDocument(0));
    private async Task LoadDocument(int index)
    {
        ResetGroups();
        document = await Read("/alignment", new { pair = Pin(Pick(Pairs).Data), left = Pick(FirstChapter).Id, right = Pick(SecondChapter).Id });
        Dictionary<string, string> Blocks(string key) => A(document, key).ToDictionary(b => S(b, "id"), b => $"第 {N(b, "number")} 段\n{S(b, "text")}");
        leftBlocks = Blocks("left");
        rightBlocks = Blocks("right");
        var groups = A(document, "groups");
        int count = groups.Count(g => S(g, "state") == "confirmed" && !Yes(g, "conflict"));
        PairSummary.Text = $"對齊第 {N(document, "revision")} 版　·　已確認 {count} / {groups.Length} 組　·　每次變更會立即儲存，拆併後須重新確認。";
        ExtractPair.IsEnabled = count > 0;
        Grouping.IsEnabled = true;
        Groups.ItemsSource = groups.Select((g, i) => new Choice(i.ToString(),
            $"{i+1}　{(Yes(g, "conflict") ? "重複，須解除" : Status(S(g, "state")))}　{A(g, "left").Length} ↔ {A(g, "right").Length}" +
            (S(g, "reason") == "" ? "" : "\n" + S(g, "reason")), g)).ToArray();
        Groups.SelectedIndex = Math.Min(index, groups.Length - 1);
        if (Groups.SelectedItem != null) Groups.ScrollIntoView(Groups.SelectedItem);
    }
    private void GroupChanged(object sender, SelectionChangedEventArgs e)
    {
        LeftText.Text = RightText.Text = "";
        if (Groups.SelectedItem is not Choice g) return;
        string[] l = Strings(g.Data, "left"), r = Strings(g.Data, "right");
        string Display(string[] ids, Dictionary<string, string> map) =>
            ids.Length == 0 ? "此側缺段" : string.Join("\n\n", ids.Select(id => map.GetValueOrDefault(id)));
        LeftText.Text = Display(l, leftBlocks);
        RightText.Text = Display(r, rightBlocks);
        LeftText.ScrollToHome();
        RightText.ScrollToHome();
        ConfirmPair.IsEnabled = l.Length > 0 && r.Length > 0 && S(g.Data, "state") != "confirmed";
        SplitPair.IsEnabled = l.Length + r.Length > 1;
        MergePair.IsEnabled = Groups.SelectedIndex + 1 < Groups.Items.Count;
    }
    private sealed record Group(string[] Left, string[] Right, string State);
    private async void SetGroup(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        int index = Groups.SelectedIndex;
        var groups = A(document, "groups").Select(g => new Group(Strings(g, "left"), Strings(g, "right"), S(g, "state"))).ToList();
        var group = groups[index];
        string state = (string)((Button)sender).Tag;
        bool revokes = group.State == "confirmed";
        if (state == "merge")
        {
            var next = groups[index+1];
            revokes |= next.State == "confirmed";
            groups[index] = new([..group.Left, ..next.Left], [..group.Right, ..next.Right], "pending");
            groups.RemoveAt(index+1);
        }
        else if (state == "split")
        {
            groups.RemoveAt(index);
            groups.InsertRange(index, group.Left.Select(x => new Group([x], [], "pending"))
                .Concat(group.Right.Select(x => new Group([], [x], "pending"))));
        }
        else groups[index] = group with { State = state };
        string warning = revokes ? "\n解除確認會使依賴這組的舊證據停止供應，重新確認也不會恢復。" : "";
        var first = Pick(FirstChapter);
        var second = Pick(SecondChapter).Id;
        string sides = $"左側　{first}\n右側　{rightChapters.Single(c => c.Id == second)}";
        if (!Confirm("儲存段落配對", $"{sides}\n\n第 {index+1} 組　{((Button)sender).Content}。確定已核對兩側原句？{warning}")) return;
        await Save("align", new { pair = Pin(Pick(Pairs).Data), left = first.Id, right = second,
            revision = N(document, "revision"), snapshot = S(document, "snapshot"), groups });
        ResetGroups();
        await LoadDocument(index);
        Fill(Scopes, AvailableScopesWithLatest());
        Notice.Text = "已儲存這次配對變更。";
    });

    private IEnumerable<Choice> AvailableScopesWithLatest()
    {
        string id = S(document, "id");
        if (A(document, "groups").Any(g => S(g, "state") == "confirmed" && !Yes(g, "conflict")))
            yield return new(id, $"雙語 · {Pick(FirstChapter)} ↔ {Pick(SecondChapter)} · {Pick(Pairs)}",
                System.Text.Json.JsonSerializer.SerializeToElement(new { alignment = Pin(document) }));
        foreach (var scope in Scopes.Items.Cast<Choice>().Where(x => x.Id != id))
            yield return scope;
    }
    private async void ToExtract(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        string id = S(document, "id");
        await Catalog(id);
        if (Pick(Scopes).Id != id) throw new InvalidOperationException("對齊已變更，請重新核對。");
        Pages.SelectedItem = ExtractTab;
        await LoadRowsPage(0);
    });
}
