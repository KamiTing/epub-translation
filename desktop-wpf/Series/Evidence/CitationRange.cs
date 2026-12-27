using System;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using J = System.Text.Json.JsonElement;

namespace Workshop.Desktop;

internal sealed partial class SeriesEvidenceWindow
{
    private sealed record Boundary(string Book, string Version, string Section, string Block, string Label, int Offset)
    {
        public object Point => new { book = Book, version = Version, section = Section, block = Block, offset = Offset };
    }
    private Boundary? start, end;
    private bool HumanLookup => Works.SelectedItem is Choice w && w.Id.StartsWith("lookup-", StringComparison.Ordinal);
    private J pointPage;
    private void BindingChanged(object sender, SelectionChangedEventArgs e) => Unbind.IsEnabled = Bindings.SelectedItem != null;
    private void WorkChanged(object sender, SelectionChangedEventArgs e)
    {
        Examples.IsChecked = false;
        Examples.IsEnabled = !HumanLookup;
        VerifyNames.IsChecked = false;
        VerifyNames.Visibility = Show(!HumanLookup && S(detail, "direction") is ("ja-zh" or "zh-zh") &&
            S(Field(detail, "item"), "kind") is ("name" or "address" or "term"));
        ResetRange();
        var work = (Works.SelectedItem as Choice)?.Data ?? default;
        Fill(Sections, A(work, "sections").Select(s => ChapterChoice(work, s,
            $"{S(s, "volume_title")} · ", $" · {SourceLanguage(S(s, "language"))}")));
    }
    private void ResetRange()
    {
        start = end = null;
        ResetPoints();
        ShowRange();
    }
    private void SectionChanged(object sender, SelectionChangedEventArgs e) => ResetPoints();
    private void ResetPoints()
    {
        pointPage = default;
        Points.ItemsSource = null;
        Excerpt.Text = "";
        SetStart.IsEnabled = SetEnd.IsEnabled = ThroughEnd.IsEnabled = NextPoints.IsEnabled = PrevPoints.IsEnabled = false;
    }
    private async void ReadPoints(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        var w = Pick(Works).Data;
        int offset = sender == PrevPoints ? N(pointPage, "offset") - 40 : sender == NextPoints ? N(pointPage, "offset") + 40 : 0;
        ResetPoints();
        pointPage = await Read("/paragraphs", new { book = S(w, "book"), version = S(w, "version"), section = Pick(Sections).Id, offset });
        Fill(Points, A(pointPage, "items").Where(p => N(p, "length") > 0)
            .Select(p => new Choice(S(p, "id"), $"第 {N(p, "number")} 段　{S(p, "excerpt")}", p)));
        NextPoints.IsEnabled = offset + 40 < N(pointPage, "total");
        PrevPoints.IsEnabled = offset > 0;
        Notice.Text = "目標段落 " + Position(pointPage) + "。選擇段落後設為起點或終點。";
    });
    private void PointChanged(object sender, SelectionChangedEventArgs e)
    {
        SetStart.IsEnabled = SetEnd.IsEnabled = ThroughEnd.IsEnabled = Points.SelectedItem != null;
        Excerpt.Text = Points.SelectedItem is Choice p ? p.Caption : "";
    }
    private void PickPoint(object sender, RoutedEventArgs e)
    {
        if (sender == ClearEnd) end = null;
        else if (Works.SelectedItem is Choice work && Sections.SelectedItem is Choice section && Points.SelectedItem is Choice point)
        {
            var suffix = sender == ThroughEnd ? "末（含這段）" : sender == SetEnd ? "前（不含）" : "起";
            var boundary = new Boundary(S(work.Data, "book"), S(work.Data, "version"), section.Id, point.Id,
                $"{section.Caption} 第 {N(point.Data, "number")} 段{suffix}", sender == ThroughEnd ? N(point.Data, "length") : 0);
            if (sender == SetStart) start = boundary;
            else end = boundary;
        }
        ShowRange();
    }
    private void ShowRange()
    {
        var item = Field(detail, "item");
        bool restricted = S(item, "speaker") != "" || S(item, "listener") != "";
        bool quoteRequired = S(item, "kind") is "style" or "relation";
        RangeLabel.Text = $"從　{start?.Label ?? "請選起點"}\n至　{end?.Label ?? (restricted ? "限定說話者或對象，必須選終點" : "工作末尾")}" +
            (quoteRequired ? "\n文體與關係只能作為引句，須明確勾選。" : "");
        ClearEnd.IsEnabled = end != null;
        Bind.IsEnabled = start != null && (!restricted || end != null);
    }

    // A claim can have several disjoint ranges. Do not create a second grant
    // over the same boundaries by accident, even after reopening the window.
    private async Task CheckGrant(J row, Boundary from, Boundary? until)
    {
        var live = await Read("", null);
        var claimedRules = A(row, "bindings").Where(b => Yes(b, "lookup_only") == HumanLookup).Select(b => S(b, "rule")).ToHashSet();
        static bool Same(J point, Boundary? boundary) => boundary == null
            ? point.ValueKind == System.Text.Json.JsonValueKind.Null
            : S(point, "book") == boundary.Book && S(point, "version") == boundary.Version &&
                S(point, "section") == boundary.Section && S(point, "block") == boundary.Block && N(point, "offset") == boundary.Offset;
        if (A(live, "rules").Any(rule => claimedRules.Contains(S(rule, "id")) && Yes(rule, "valid") &&
                Same(Field(rule, "target"), from) && Same(Field(rule, "until"), until)))
            throw new InvalidOperationException("這個範圍已經核准。若要更改引用方式，請先撤回原範圍。");
    }
    private async void AddBinding(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        if (start == null) return;
        var row = Pick(Claims).Data;
        bool include = Examples.IsChecked == true;
        bool verify = VerifyNames.Visibility == Visibility.Visible && VerifyNames.IsChecked == true && !HumanLookup;
        if (!include && S(Field(detail, "item"), "kind") is "style" or "relation")
            throw new InvalidOperationException("文體與關係須勾選允許引用引句。");
        await CheckGrant(row, start, end);
        string quote = include ? "含核准引句" : "只引用精簡對應";
        if (verify) quote += "，長篇理解也會核對此譯名";
        string permission = Yes(row, "remote_allowed") ? "可依工作設定交給遠端模型。" : "僅限本機。";
        if (HumanLookup)
        {
            quote = "只顯示中文詞條與出處，不附引句";
            permission = "不自動配對。另行指定後只供該段本機初譯使用。";
        }
        if (!Confirm("核准引用範圍", $"{ClaimTitle.Text}\n{Pick(Works)}\n{RangeLabel.Text}\n{quote}，{permission}\n確定已排除例外、核對說話者與劇情揭露位置？")) return;
        await Save("bind", new { claim = Pin(row), target = start.Point, until = end?.Point, mode = end == null ? "mapping" : "window",
            confirmed = true, include_example = include, include_analysis = verify, lookup_only = HumanLookup });
        await ReloadClaim("已儲存適用範圍。請在目標工作預覽引用，核對實際適用與例外。");
    });
    private async void RemoveBinding(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        var binding = Pick(Bindings);
        if (!Confirm("撤回引用範圍", $"{ClaimTitle.Text}\n{binding}\n確定停止這個範圍的後續引用？保留其他範圍、舊稿與成品。")) return;
        await Save("unbind", Pin(binding.Data));
        await ReloadClaim("已撤回選取的引用範圍。");
    });
}
