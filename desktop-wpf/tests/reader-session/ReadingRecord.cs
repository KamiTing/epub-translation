using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Media;

namespace Workshop.Desktop;

internal partial class SessionWindow
{
    private readonly string project;
    private string NotesFolder => project + "-reader-notes";
    private string OpenedNote => Path.Combine(NotesFolder, "opened.json");
    private bool invited, busyOpening, returningReader;
    private Observation? observation;
    private sealed record ReadingPoint(int Chapter, int Version, int Offset);
    private ReadingPoint Point() => new(ChapterIndex, Version, Paper.DocumentPosition.ReadingOffset);

    // Timing is opt-in. The clock measures elapsed time only. Navigation,
    // keystrokes and the presence of an edit cannot establish human effort.
    private sealed class Observation(string kind, string title, ReadingPoint from)
    {
        private readonly Stopwatch clock = Stopwatch.StartNew();
        internal string Kind { get; } = kind;
        internal string Title { get; } = title;
        internal ReadingPoint From { get; } = from;
        internal ReadingPoint? To { get; private set; }
        internal DateTimeOffset Started { get; } = DateTimeOffset.Now;
        internal DateTimeOffset? Stopped { get; private set; }
        internal string? Outcome { get; set; }
        internal Dictionary<string, string> Values { get; } = [];
        internal bool Running => clock.IsRunning;
        internal double Elapsed => Math.Round(clock.Elapsed.TotalSeconds, 2);

        internal void Finish(ReadingPoint point)
        {
            if (!Running) return;
            clock.Stop();
            To = point;
            Stopped = DateTimeOffset.Now;
        }
    }

    private string NoteSource => ShowActivated ? "self-report" : "simulation";

    private string WriteNote(string name, object note)
    {
        Directory.CreateDirectory(NotesFolder);
        string target = Path.Combine(NotesFolder, name + ".json");
        string temp = Path.Combine(NotesFolder, Guid.NewGuid().ToString("N") + ".tmp");
        var options = new JsonSerializerOptions(JsonSerializerDefaults.Web) { WriteIndented = true };
        try
        {
            using (var stream = File.Open(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                JsonSerializer.Serialize(stream, note, options);
                stream.Flush(true);
            }
            File.Move(temp, target);
            return target;
        }
        finally { File.Delete(temp); }
    }

    // The invitation is the only visible and accessible content until consent.
    // Postpone even the first call to the Python session until the reader opts in.
    internal void InviteFirstRead()
    {
        invited = true;
        Page.Visibility = Visibility.Collapsed;
        Invitation.Visibility = Visibility.Visible;
        if (File.Exists(OpenedNote) || File.Exists(Path.Combine(project, "last.json")))
        {
            returningReader = true;
            StartReading.Content = "繼續閱讀";
            InvitationNote.Text = "這份副本已有閱讀紀錄。可以續讀，這次不計入自然初讀。";
        }
        else InvitationNote.Text = "紀錄將保存在 " + NotesFolder;
    }

    private void ReadLater(object sender, RoutedEventArgs e) => Close();

    private async void StartFirstRead(object sender, RoutedEventArgs e)
    {
        if (!invited || busyOpening || !StartReading.IsEnabled) return;
        busyOpening = true;
        StartReading.IsEnabled = Later.IsEnabled = false;
        try
        {
            await OpenBook();
            if (!returningReader && (queue.Recovery || Version != 0))
                throw new InvalidDataException("這份副本已有修改或暫存。請另用未讀過的原始試讀副本。");
            if (!returningReader)
                WriteNote("opened", new { schema = "reader-r06-opened", source = NoteSource,
                    opened = DateTimeOffset.Now, point = Point() });
            invited = false;
            Invitation.Visibility = Visibility.Collapsed;
            Page.Visibility = Visibility.Visible;
            if (!returningReader) await BeginObservation("first-read", "自然初讀");
            if (ShowActivated) Paper.FocusEditor();
        }
        catch (Exception ex)
        {
            InvitationNote.Text = ex.Message;
            Later.IsEnabled = true;
        }
        finally
        {
            busyOpening = false;
            ResumeClose();
        }
    }

    private Task BeginObservation(string kind, string title)
    {
        Collapse();
        observation = new(kind, title, Point());
        ShowTools();
        Record.Content = "結束計時";
        Record.Foreground = (Brush)FindResource("Mint");
        Say(title + "　·　已開始計時");
        return Task.CompletedTask;
    }

    private void ReadingRecord()
    {
        if (observation == null)
        {
            Panel("讀者紀錄");
            Label("選擇一項開始計時", "Mint", 17);
            Label("按「結束計時」後再填寫。自願參加，僅保存版次、章節位置、時間和統計，不記錄正文。");
            ActionRow("指定操作　·　合段", () => BeginObservation("join", "指定操作　·　合段"),
                "把相鄰兩句接起來，接著讀下去。");
            ActionRow("指定操作　·　跨段改寫", () => BeginObservation("rewrite", "指定操作　·　跨段改寫"),
                "從第一段中間到第三段中間改寫成兩句，保留選文外的內容。");
            ActionRow("其他指定操作", () => BeginObservation("assigned", "其他指定操作"));
            ActionRow("自願排版", () => BeginObservation("layout", "自願排版"));
            Label("自然初讀從未讀過的獨立副本開始，另行記錄。");
            Label("儲存位置　" + NotesFolder);
            ActionRow("先不計時", BackToPage);
            FocusDrawer();
            return;
        }

        var entry = observation;
        entry.Finish(Point());
        Record.Content = "填寫紀錄";
        Panel("讀後紀錄");
        Say(entry.Title + "　·　計時已停止，紀錄尚未保存。");
        Label(entry.Title + $"　·　經過 {entry.Elapsed:0.##} 秒", "Mint", 16);
        if (entry.Kind == "first-read" && entry.To is { } stop)
        {
            int at = Array.FindIndex(chapters, c => c.Index == stop.Chapter);
            if (at >= 0)
            {
                Label($"計時結束時停在「{labels.Get(stop.Chapter)}」。");
                if (at + 1 < chapters.Length)
                    Label("本次試讀後面還有章節。只讀到這裡可選「部分完成」。", "Gold");
            }
        }
        var outcomes = new WrapPanel { Margin = new Thickness(6, 4, 0, 6) };
        foreach (var (key, title) in new[] { ("finished", "完成"), ("partial", "部分完成"), ("blocked", "受阻"),
            ("unknown", "不確定") })
        {
            var option = new RadioButton { Content = title, Margin = new(0,4,13,4), FontSize = 14,
                Foreground = (Brush)FindResource("Ink"), IsChecked = entry.Outcome == key };
            option.Checked += (_, _) => entry.Outcome = key;
            outcomes.Children.Add(option);
        }
        Items.Children.Add(outcomes);
        Label("計時已停止。只填你知道的數字，留白代表未知。沒有發生請填 0。");
        var inputs = new Dictionary<string, (TextBox Box, string Title, bool Time)>();
        void Number(string key, string title, bool time = false)
        {
            var row = new DockPanel { Margin = new Thickness(6, 3, 6, 3) };
            var value = new TextBox { Text = entry.Values.GetValueOrDefault(key, ""), Width = 85, MaxLength = 12 };
            value.TextChanged += (_, _) => entry.Values[key] = value.Text;
            AutomationProperties.SetName(value, title);
            AutomationProperties.SetAutomationId(value, key);
            DockPanel.SetDock(value, Dock.Right);
            row.Children.Add(value);
            row.Children.Add(new TextBlock { Text = title, Foreground = (Brush)FindResource("Ink"), FontSize = 14,
                VerticalAlignment = VerticalAlignment.Center, TextWrapping = TextWrapping.Wrap, Margin = new(0,0,4,0) });
            Items.Children.Add(row);
            inputs.Add(key, (value, title, time));
        }

        if (entry.Kind == "first-read")
        {
            Label("實讀字數只計繁中正文。相同位置只計一次，略過空白、標點、注音與回退原文。");
            Number("characters", "實讀字數");
            Number("corrections", "必要訂正次數（含暫放）");
            Number("batchLocations", "批次訂正影響處數");
        }
        Label("主動查改從停下到回到原處計算，含查證、編輯、取消與復原。一般閱讀和純等待分開算。");
        Number("activeSeconds", "主動查改秒數", true);
        Number("blockedSeconds", "受阻等待秒數", true);
        Number("interruptions", "強制中斷次數");
        Number("accidentalActions", "誤觸次數");
        Label("操作中的停頓", "Mint");
        Number("findControl", "找按鈕次數");
        Number("changePage", "換頁次數");
        Number("reselect", "重新選取次數");
        Number("relocate", "重找位置次數");
        if (entry.Kind == "first-read")
        {
            Label("閱讀時發現的問題", "Mint");
            Number("severityS", "S　改變情節");
            Number("severityA", "A　妨礙理解");
            Number("severityB", "B　局部細節");
            Number("severityC", "C　個人偏好");
            Number("falseAlarmSeconds", "誤報查證與取消秒數", true);
            Number("preparationSeconds", "讀前準備秒數", true);
            Number("followUpSeconds", "讀後補救秒數", true);
        }
        Label("只保存本次觀察，不自動評分。\n" + NotesFolder);
        var error = Label("", "Gold");
        AutomationProperties.SetLiveSetting(error, AutomationLiveSetting.Assertive);
        ActionRow("保存本機紀錄", () =>
        {
            var counts = new Dictionary<string, decimal?>();
            foreach (var (key, item) in inputs)
            {
                string raw = item.Box.Text.Trim();
                if (raw.Length == 0) { counts.Add(key, null); continue; }
                if (!decimal.TryParse(raw, item.Time ? NumberStyles.AllowDecimalPoint : NumberStyles.None,
                    CultureInfo.InvariantCulture, out decimal amount) || amount < 0)
                {
                    error.Text = "請在「" + item.Title + (item.Time ? "」填入非負秒數。" : "」填入非負整數。");
                    Say(error.Text, true);
                    _ = Dispatcher.BeginInvoke(() => { item.Box.Focus(); item.Box.SelectAll(); item.Box.BringIntoView(); });
                    return Task.CompletedTask;
                }
                counts.Add(key, amount);
            }
            if (entry.Outcome == null && counts.Values.All(x => x == null))
            {
                error.Text = "請至少填寫一項觀察，或選擇放棄這次紀錄。";
                error.BringIntoView();
                return Task.CompletedTask;
            }
            string file = WriteNote(Guid.NewGuid().ToString("N"), new
            {
                schema = "reader-r06-observation-v1", source = NoteSource,
                desktopBuild = typeof(SessionWindow).Module.ModuleVersionId,
                entry.Kind, entry.Outcome, entry.Started, entry.Stopped, entry.From, entry.To,
                elapsedSeconds = entry.Elapsed, counts
            });
            EndRecord();
            Panel("已保存讀者紀錄");
            Label($"本次經過 {entry.Elapsed:0.##} 秒，觀察值已留在本機。", "Mint", 16);
            Label(file);
            ActionRow("繼續閱讀", BackToPage);
            Say("已保存讀者紀錄。");
            FocusDrawer();
            return Task.CompletedTask;
        }, highlighted: true);
        ActionRow("放棄這次紀錄", () =>
        {
            Panel("放棄讀者紀錄");
            Label("這次填寫的數字將會捨棄。已存的譯稿和初讀開啟紀錄會保留。", "Gold");
            ActionRow("繼續填寫", () => { ReadingRecord(); return Task.CompletedTask; });
            ActionRow("確定放棄", () => { EndRecord(); return BackToPage(); });
            FocusDrawer();
            return Task.CompletedTask;
        });
        FocusDrawer();
    }

    private void EndRecord()
    {
        observation = null;
        Record.Content = "讀者紀錄";
        Record.ClearValue(ForegroundProperty);
    }
}
