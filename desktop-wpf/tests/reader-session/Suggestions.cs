using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Media;

namespace Workshop.Desktop;

internal partial class SessionWindow
{
    private sealed record SuggestionRange(int Start, int End, string Old, string Source,
        string Context, string Service, bool Available, string Reason);
    private sealed record SuggestionNotice(string Id, string State);
    // A notice is only a shortcut. The journal owns the request and the reply.
    private readonly Dictionary<int, SuggestionNotice> suggestions = [];
    private readonly CancellationTokenSource stopReplies = new();
    private ReaderPosition? readingReturn;
    private string? comparingSuggestion;
    private Action? requestPreviewedSuggestion;
    private Func<CancellationToken, Task> waitForSample = token => Task.Delay(1800, token);

    private void StopSuggestions()
    {
        stopReplies.Cancel();
        stopReplies.Dispose();
    }

    private async Task PreviewSuggestion()
    {
        if (!HasSelection) return;
        HideLookup();
        long ticket = lookupRequest;
        int chapter = ChapterIndex, start = Paper.EditStart, end = Paper.EditEnd;
        bool Current() => ticket == lookupRequest && HasSelection && chapter == ChapterIndex
            && start == Paper.EditStart && end == Paper.EditEnd;
        try
        {
            if (queue.Dirty) await queue.Flush();
            if (!Current() || queue.Dirty) return;
            int expected = Version;
            var range = await host.Call<SuggestionRange>(new { op = "modelPreview", chapter, expected, start, end });
            if (!Current() || Version != expected || queue.Dirty) return;
            if (range.Start != start || range.End != end || Paper.SelectedText != range.Old)
                throw new InvalidDataException("選文已變更，請重新選取。");

            var panel = new DockPanel();
            var actions = new StackPanel { Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Right };
            DockPanel.SetDock(actions, Dock.Bottom);
            panel.Children.Add(actions);
            actions.Children.Add(LookupButton("取消", "保留目前的選取", HideLookup));
            bool waiting = suggestions.GetValueOrDefault(chapter)?.State == "waiting";
            if (range.Available && !waiting)
            {
                requestPreviewedSuggestion = () =>
                {
                    if (!Current() || Version != expected || queue.Dirty) { HideLookup(); return; }
                    HideLookup();
                    _ = Saved(() => RequestSuggestion(chapter, expected, range));
                };
                actions.Children.Add(LookupButton("取得試讀建議", "讀取固定回覆，不使用模型（Alt＋Enter）",
                    requestPreviewedSuggestion, true));
            }
            var lines = new StackPanel();
            void Line(string value, string color, double font = 14) => lines.Children.Add(new TextBlock {
                Text = value, FontSize = font, LineHeight = font * 1.5, Margin = new(10,3,10,3),
                TextWrapping = TextWrapping.Wrap, Foreground = (Brush)FindResource(color) });
            Line("重譯選文", "Mint", 16);
            Line(range.Service + "。不使用訂閱或 API 額度。", "Muted");
            Line(range.Old, "Ink", 17);
            Line("對應原文", "Muted", 13);
            Line(range.Source, "Ink", 15);
            if (range.Context.Length > 0) Line("參考上下文　" + range.Context, "Muted");
            else Line("不讀取其他段落。採用後才替換選文。", "Muted");
            if (!range.Available) Line(range.Reason, "Gold");
            else if (waiting) Line("本章已有建議正在準備，可在右下角取消。", "Gold");
            panel.Children.Add(new ScrollViewer { Content = lines, Focusable = false, IsTabStop = false,
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto, HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled });
            PlaceLookup(panel, true);
        }
        catch (Exception e) { if (Current()) Say(e.Message, true); }
    }

    private async Task RequestSuggestion(int chapter, int expected, SuggestionRange range)
    {
        if (chapter != ChapterIndex || expected != Version || range.Start != Paper.EditStart ||
            range.End != Paper.EditEnd || range.Old != Paper.SelectedText)
            throw new InvalidDataException("選取位置已改變，未建立建議。");
        var id = Guid.NewGuid().ToString("N");
        string saved = await host.Call<string>(new { op = "modelRequest", chapter, expected,
            start = range.Start, end = range.End, id });
        if (id != saved) throw new InvalidDataException("無法確認這次請求。請查看「修訂與候選」。");
        Say("請繼續閱讀。建議備妥後可在右下角查看。");
        suggestions[chapter] = new(id, "waiting");
        UpdateSuggestion();
        _ = ReceiveSuggestion(chapter, expected, id, stopReplies.Token);
    }

    private async Task ReceiveSuggestion(int chapter, int expected, string id, CancellationToken token)
    {
        // Simulate latency outside the host queue, so reading, typing and saving can proceed.
        bool Current() => !closing && !token.IsCancellationRequested && suggestions.GetValueOrDefault(chapter)?.Id == id;
        try
        {
            await waitForSample(token);
            if (!Current()) return;
            var reply = await host.Call<Offer>(new { op = "modelReply", chapter, expected, id });
            if (!Current()) return;
            if (reply.Id != id || reply.Actor != "model") throw new InvalidDataException();
            if (reply.Status is "dismissed" or "applied") { ClearSuggestion(chapter, id); return; }
            suggestions[chapter] = new(id, reply.Status);
        }
        catch (Exception)
        {
            if (!Current()) return;
            // The request is durable. Do not retry or present an unknown outcome as a fresh result.
            suggestions[chapter] = new(id, "unknown");
        }
        if (chapter == ChapterIndex) UpdateSuggestion();
    }

    private void UpdateSuggestion()
    {
        if (!suggestions.TryGetValue(ChapterIndex, out var note) || comparingSuggestion == note.Id)
        {
            Suggestion.Visibility = Visibility.Collapsed;
            return;
        }
        Suggestion.Content = note.State switch
        {
            "waiting" => "準備建議中　取消",
            "ready" => "比較重譯建議",
            "unknown" => "查看重譯狀態",
            _ => "選文有變動　查看建議"
        };
        Suggestion.ToolTip = "可從「更多 → 修訂與候選」找回本章的建議。";
        Suggestion.Visibility = Visibility.Visible;
    }

    private void ClearSuggestion(int chapter, string id)
    {
        if (suggestions.GetValueOrDefault(chapter)?.Id != id) return;
        suggestions.Remove(chapter);
        if (ChapterIndex == chapter) UpdateSuggestion();
    }

    private async void SuggestionClick(object sender, RoutedEventArgs e)
    {
        if (!suggestions.TryGetValue(ChapterIndex, out var note)) return;
        await Saved(async () =>
        {
            if (note.State == "waiting") await DismissSuggestion(note.Id, close: false);
            else
            {
                var offer = await host.Call<Offer>(new { op = "inspect", chapter = ChapterIndex,
                    expected = Version, id = note.Id });
                tool = More;
                CompareSuggestion(offer);
            }
        });
    }

    private async Task DismissSuggestion(string id, bool close = true)
    {
        await host.Call<object?>(new { op = "dismiss", id, chapter = ChapterIndex, expected = Version });
        ClearSuggestion(ChapterIndex, id);
        if (close) CloseComparison();
        Say("已取消這份建議，現稿未變。");
    }

    private void CloseComparison()
    {
        var position = readingReturn;
        Collapse();
        if (position != null) Paper.RestorePosition(position);
    }

    private void CompareSuggestion(Offer offer)
    {
        Panel("重譯建議");
        Status.Text = "";
        if (offer.Status != "waiting")
        {
            comparingSuggestion = offer.Id;
            UpdateSuggestion();
        }
        Label("本機試讀　·　固定回覆", "Mint");
        if (offer.Targets is not [var target])
            throw new InvalidDataException("無法確認建議的選文。");
        if (offer.Status == "waiting")
        {
            Label(target.Old, "Ink", 16);
            if (suggestions.GetValueOrDefault(ChapterIndex)?.Id == offer.Id &&
                suggestions[ChapterIndex].State == "waiting")
                Label("準備中。可以繼續閱讀，建議抵達後在右下角查看。");
            else
                Option("接回試讀建議", async () =>
                {
                    var reply = await host.Call<Offer>(new { op = "modelReply", chapter = ChapterIndex,
                        expected = Version, id = offer.Id });
                    if (reply.Id != offer.Id || reply.Status == "waiting") throw new InvalidDataException("尚未取得這份建議。");
                    CompareSuggestion(reply);
                }, "取回原請求的固定回覆，不重送。");
            Option("取消這次重譯", () => DismissSuggestion(offer.Id));
        }
        else if (offer.Status is "applied" or "dismissed")
        {
            ClearSuggestion(ChapterIndex, offer.Id);
            Label(offer.Status == "applied" ? "這份建議已採用。" : "這份建議已取消。");
        }
        else
        {
            bool valid = offer.Status == "ready" && offer.Version == Version && offer.Edits.Length == 1;
            if (valid)
            {
                var patch = offer.Edits[0];
                if (patch.Start < 0 || patch.End > Paper.EditorText.Length || patch.Start >= patch.End ||
                    Paper.EditorText[patch.Start..patch.End] != patch.Old || patch.Old != target.Old)
                    throw new InvalidDataException("選文與現稿不符。");
                if (Paper.EditStart != patch.Start || Paper.EditEnd != patch.End)
                {
                    readingReturn = Paper.DocumentPosition;
                    Paper.SelectOffsets(patch.Start, patch.End);
                }
            }
            else
            {
                Label("依據已變更，只供比較。現稿不會被取代。", "Gold", 15);
                foreach (string reason in offer.Blocked) Label(reason, "Muted");
            }
            string replacement = offer.Reply?.SingleOrDefault() ?? throw new InvalidDataException("尚未取得建議。");
            SuggestionDiff(target.Old, replacement, valid);
            if (valid)
            {
                Option("採用這個建議", () => WriteDecision(offer.Id), "只改反白文字，可用 Ctrl＋Z 復原。");
                Option("在原句手改", () => { Collapse(); return Task.CompletedTask; }, "直接輸入，仍保留這份建議。");
            }
            Option("保留現稿，略過建議", () => DismissSuggestion(offer.Id));
        }
        Option("回到閱讀", () => { CloseComparison(); return Task.CompletedTask; });
    }

    // Compare whole graphemes. Retain readable shared text and tint only the changed middle.
    private void SuggestionDiff(string before, string after, bool valid)
    {
        var a = StringInfo.ParseCombiningCharacters(before).Append(before.Length).ToArray();
        var b = StringInfo.ParseCombiningCharacters(after).Append(after.Length).ToArray();
        int prefix = 0, suffix = 0;
        while (prefix + 1 < Math.Min(a.Length, b.Length) &&
            before[a[prefix]..a[prefix+1]] == after[b[prefix]..b[prefix+1]]) prefix++;
        while (prefix + suffix + 1 < Math.Min(a.Length,b.Length) &&
            before[a[^(suffix+2)]..a[^(suffix+1)]] == after[b[^(suffix+2)]..b[^(suffix+1)]]) suffix++;
        void Side(string title, string text, int[] boundaries, string color)
        {
            Label(title);
            var line = Label("", "Ink", 17);
            int start = boundaries[prefix], end = boundaries[^(suffix+1)];
            line.Inlines.Add(new Run(text[..start]));
            line.Inlines.Add(new Run(start == end ? "▏" : text[start..end]) {
                Foreground = (Brush)FindResource(color), FontWeight = FontWeights.SemiBold });
            line.Inlines.Add(new Run(text[end..]));
        }
        Side(valid ? "目前譯文" : "提出時選文", before, a, "Gold");
        Side("建議改為", after, b, "Mint");
    }
}
