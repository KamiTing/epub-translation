using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace Workshop.Desktop;

internal sealed partial class IssueWindow
{
    // TextBox offsets are UTF-16. The core maps them through the original
    // paragraph projection and rejects split graphemes or protected markup.
    private sealed record Match(int Number, int Start, string Context)
    {
        public override string ToString() => Context;
    }
    private Part? repairPart;

    private void BeginRepair(Part part)
    {
        if (current is not { } d || part.Target == null) return;
        repairPart = part;
        RepairScope.Text = $"{labels.Get(d.Chapter)}　第 {part.Order} 段　第 {d.Version} 版　·　{d.Reason}";
        RepairSource.Text = part.Target;
        RepairQuote.Clear();
        FindMatches();
        Main.IsEnabled = false;
        Repair.Visibility = Visibility.Visible;
        RepairQuote.Focus();
    }

    private void UseRange(object sender, RoutedEventArgs e)
    {
        int start = RepairSource.SelectionStart;
        string text = RepairSource.SelectedText;
        if (string.IsNullOrWhiteSpace(text))
        {
            RepairPosition.Text = "請在現稿框選要修正的一處。";
            PreviewRepair.IsEnabled = false;
            return;
        }
        RepairQuote.Text = text;
        FindMatches(start);
    }

    private void Search(object sender, TextChangedEventArgs e) => FindMatches();

    private void FindMatches(int? selected = null)
    {
        if (repairPart?.Target is not { } target) return;
        string word = RepairQuote.Text;
        var matches = new List<Match>();
        if (!string.IsNullOrWhiteSpace(word))
        {
            for (int i=0; (i=target.IndexOf(word,i,StringComparison.Ordinal)) >= 0; i++)
            {
                int left = Math.Max(0,i-14), end = i + word.Length, right = Math.Min(target.Length,end+14);
                if (char.IsLowSurrogate(target[left]) && left > 0) left--;
                if (right < target.Length && char.IsLowSurrogate(target[right])) right++;
                int number = matches.Count + 1;
                matches.Add(new(number,i,$"第 {number} 處　{target[left..i]}【{word}】{target[end..right]}"));
            }
        }
        RepairMatches.ItemsSource = matches;
        RepairMatches.SelectedItem = selected.HasValue ? matches.FirstOrDefault(m => m.Start == selected)
            : matches.Count == 1 ? matches[0] : null;
        if (RepairMatches.SelectedItem != null) RepairMatches.ScrollIntoView(RepairMatches.SelectedItem);
        DisplayPosition();
    }

    private void ChooseMatch(object sender, SelectionChangedEventArgs e) => DisplayPosition();
    private void DisplayPosition()
    {
        int count = RepairMatches.Items.Count;
        PreviewRepair.IsEnabled = RepairMatches.SelectedItem is Match;
        RepairPosition.Text = RepairMatches.SelectedItem is Match m ? $"只修改第 {m.Number} 處，共 {count} 處" :
            count > 0 ? $"找到 {count} 處，請選擇一處。" :
            RepairQuote.Text.Length > 0 ? "現稿沒有這段文字。" : "請先指定修正位置。";
    }

    private void Preview(object sender, RoutedEventArgs e)
    {
        if (profiles == null || current is not { } d || repairPart is not { } part ||
            RepairMatches.SelectedItem is not Match m || !d.Actions.Contains("repair")) return;
        try
        {
            var selection = new JsonObject
            {
                ["revision"] = d.TreeRevision,
                ["paragraphs"] = new JsonObject { [d.ChapterId] = new JsonArray(part.Id) }
            };
            var spec = new JsonObject
            {
                ["query"] = new JsonObject { ["chapter"] = d.Chapter, ["selection"] = selection },
                ["paragraph_id"] = part.Id, ["before"] = RepairQuote.Text,
                ["range_utf16"] = new JsonArray(m.Start,m.Start+RepairQuote.Text.Length),
                ["selected"] = d.Selected, ["version"] = d.Version, ["draft_version"] = d.DraftVersion,
                ["issue"] = JsonSerializer.SerializeToNode(d.Pin,Json), ["instruction"] = "",
                ["profile"] = profiles.Profiles()["understanding"]!.DeepClone()
            };
            RepairRequested = true;
            var preview = new SuggestionWindow(host,book,profiles,spec,null,labels)
            {
                Owner = this, IssuePosition = $"第 {part.Order} 段　·　{RepairPosition.Text}\n{m.Context}"
            };
            if (preview.ShowDialog() == true)
            {
                Sent = true;
                Close();
            }
        }
        catch (Exception ex) { RepairPosition.Text = profiles.SafeMessage(ex.Message); }
    }
}
