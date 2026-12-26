using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Threading;

namespace Workshop.Desktop;

internal sealed partial class ReaderWindow : Window
{
    private readonly CoreHost host;
    private readonly ModelSettings profiles;
    private readonly string id, statePath;
    private readonly bool edition;
    private readonly ReadingTarget? initial;
    private readonly CancellationTokenSource session = new();
    private readonly ReadingData data;
    private readonly Dictionary<int, (TreeViewItem Parent, Button Row)> chapterButtons = new();
    private readonly DispatcherTimer idle = new() { Interval = TimeSpan.FromMilliseconds(950) };
    private ReadingState state = new();
    private ReaderToc? toc;
    private ChapterLabels labels = ChapterLabels.Empty;
    private ReaderPage? page;
    private ReaderParagraph[] paragraphs = [];
    private Dictionary<string,byte[]> pictures = new();
    private bool initialized, loading, writing, stateBlocked, shut, immersive, redrawing;
    private int chapterIndex;
    private ReaderChapter Chapter => toc!.Chapters[chapterIndex];
    private ReaderAnchor? Here => Surface.SelectionVisible ? Surface.SelectionStart : Surface.Position;
    private ReaderLine? LineAt(ReaderAnchor? anchor) => page?.Items.FirstOrDefault(i => i.Id == anchor?.Id);
    internal ReaderChapter? StartChapter { get; init; }
    internal ReadingTarget? Destination { get; private set; }
    internal bool Changed { get; private set; }
    internal bool SentSuggestion { get; private set; }

    internal ReaderWindow(CoreHost host, BookRow row, ModelSettings settings, ReadingTarget? from, bool studio)
    {
        this.host = host;
        profiles = settings;
        id = row.Book.Id;
        edition = row.Edition;
        initial = from;
        data = new ReadingData(host, id, edition, session.Token);
        if (id.Length != 32 || !id.All(Uri.IsHexDigit)) throw new InvalidDataException();
        statePath = Path.Combine(host.LibraryRoot, "desktop-reading", (edition ? "edition-" : "work-") + id + ".json");
        InitializeComponent();
        Width = Math.Min(Width, SystemParameters.WorkArea.Width - 12);
        Height = Math.Min(Height, SystemParameters.WorkArea.Height - 12);
        Title = row.Title + (edition ? "　·　唯讀成品" : "　·　試讀工作稿");
        Return.ToolTip = studio ? "回工作區（Esc）" : "回書庫（Esc）";
        ModeGroup.Visibility = ReaderMissing.Visibility = Visible(!edition);
        ReaderStudio.Content = edition ? "核對工作稿" : "到工作區這一段";
        idle.Tick += (_, _) => { idle.Stop(); SavePosition(); };
        suggestions.Tick += CheckSuggestion;
        Surface.SelectionChanged += (_, _) => { UpdateSelection(); ScheduleSave(); };
        Surface.PositionChanged += (_, _) => ScheduleSave();
        Surface.PreviewMouseDown += (_, _) => OptionsCard.Visibility = Visibility.Collapsed;
        Surface.PreviewMouseWheel += Wheel;
        WatchInput();
        WireMenu();
        Closed += (_, _) => { shut = true; idle.Stop(); suggestions.Stop(); session.Cancel(); };
    }

    private static Visibility Visible(bool yes) => yes ? Visibility.Visible : Visibility.Collapsed;
    private Brush ColorOf(string key) => (Brush)FindResource(key);
    private void Notice(string message)
    {
        ReaderNotice.Text = message;
        Message.Visibility = Visible(message.Length != 0);
    }
    private void ClearMessage(object sender, RoutedEventArgs e) => Notice("");
    private void Exit(object sender, RoutedEventArgs e) => Close();
    private async void Start(object sender, RoutedEventArgs e)
    {
        Loaded -= Start;
        try { state = ReadingState.Read(statePath); }
        catch (Exception ex) when (ex is IOException or InvalidDataException or UnauthorizedAccessException or JsonException)
        {
            stateBlocked = true;
            Notice("先前的閱讀紀錄無法開啟。這次不覆寫原檔。");
        }
        if (edition) state.View = ReaderView.Translation;
        if (initial is { Length: > 0 } && state.View == ReaderView.Source) state.View = ReaderView.Parallel;
        MarkPeople.IsChecked = state.People;
        MarkTerms.IsChecked = state.Terms;
        try
        {
            await ReloadToc();
            if (shut) return;
            if (StartChapter is { } selected && (initial != null || string.IsNullOrWhiteSpace(selected.ChapterId) ||
                !toc!.Chapters.Any(c => c.Id == selected.Id && c.ChapterId == selected.ChapterId)))
            {
                Contents.Visibility = Visibility.Visible;
                SwitchList(ChapterTab, e);
                throw new InvalidDataException("指定的章節已變更，請從目錄重新選擇。");
            }
            var resume = initial == null && StartChapter == null ? state.Position : null;
            var chapter = StartChapter?.Id ?? initial?.Chapter ?? resume?.Chapter ?? toc!.Chapters[0].Id;
            var start = initial == null ? resume?.Anchor :
                new ReaderAnchor(initial.Id, false, initial.Start ?? 0, initial.Length);
            if (resume != null && !toc!.Chapters.Any(c => c.Id == chapter && c.ChapterId == resume.ChapterId))
            {
                Notice("原章已變更，請重新選擇閱讀位置。");
                chapter = toc!.Chapters[0].Id;
                start = null;
            }
            bool loaded = await LoadPage(chapter, 0, start, resume);
            if (!loaded && start != null && !shut)
            {
                if (await LoadPage(toc!.Chapters.FirstOrDefault(c => c.Id == chapter)?.Id ?? toc!.Chapters[0].Id))
                    Notice("找不到舊位置，已回到章首。");
            }
            if (!edition && !shut) await ReadSuggestion();
        }
        catch (Exception ex) { Failure(ex); }
    }

    private async Task ReloadToc()
    {
        var result = await data.Get<ReaderToc>(new { action = "toc" });
        if (result.Chapters is not { Length: > 0 } || result.Terms == null ||
            result.Chapters.Select(c => c.Id).Distinct().Count() != result.Chapters.Length)
            throw new InvalidDataException("目錄中沒有可開啟的章節。");
        toc = result;
        labels = ChapterLabels.From(toc.Chapters.Select(c => (c.Id, c.Title)));
        ReaderTitle.Text = (edition ? (toc.Draft ? "唯讀試閱稿" : "唯讀成品") +
            (toc.Bilingual ? " · 雙語" : "") : "工作稿") + "　／　" + toc.Title;
        MarkInfo.Text = (edition ? "匯出時的詞條" : "本書詞條") + "　·　" +
            $"人名 {Words("人物").Length} 種表記，術語 {Words("術語").Length} 種表記";
        BuildTree();
    }

    private string[] Words(string kind) => toc!.Terms.Where(t => t.Kind == kind)
        .SelectMany(t => new[] { t.Source, t.Target }).Where(t => !string.IsNullOrWhiteSpace(t))
        .Distinct(StringComparer.Ordinal).OrderByDescending(t => t.Length).ToArray();

    private void Failure(Exception ex)
    {
        if (shut) return;
        Loading.Visibility = Visibility.Collapsed;
        Notice(ex is InvalidOperationException or InvalidDataException ? ex.Message :
            "無法顯示這份內容，請重新選章或返回書庫核對。");
    }

    private async Task<bool> LoadPage(int chapter, int offset = 0, ReaderAnchor? anchor = null,
        ReadingMark? mark = null, bool end = false)
    {
        if (loading || shut || toc == null) return false;
        loading = true;
        idle.Stop();
        Loading.Visibility = Visibility.Visible;
        ViewArea.IsEnabled = false;
        try
        {
            int index = Array.FindIndex(toc.Chapters,c => c.Id == chapter);
            if (index < 0 || mark != null && toc.Chapters[index].ChapterId != mark.ChapterId)
                throw new InvalidOperationException("原來的章節已變更。請從目錄重新選擇。");
            if (anchor?.Id == "image-only" && toc.Chapters[index].Total == 0) anchor = null;
            var packet = await data.Page(chapter, offset, anchor?.Id);
            var images = await data.Pictures(packet);
            if (shut) return false;
            var at = packet.Items.FirstOrDefault(i => i.Id == anchor?.Id);
            if (at != null && (mark != null && !mark.Matches(at) ||
                !initialized && initial?.Version != null && (initial.Version != at.Version || initial.Selected != at.Selected)))
            {
                anchor = new ReaderAnchor(at.Id, at.Target == null, 0);
                Notice("這段的稿件已變更，已回原段。請重新核對選文。");
            }
            chapterIndex = index;
            page = packet;
            pictures = images;
            paragraphs = Prepare(packet);
            ChapterName.ToolTip = ChapterName.Text = labels.Get(Chapter.Id);
            foreach (var pair in chapterButtons)
                pair.Value.Row.Foreground = ColorOf(pair.Key == chapter ? "Mint" : "Muted");
            var item = chapterButtons[chapter];
            item.Parent.IsExpanded = true;
            item.Row.BringIntoView();
            bool prev = packet.Offset > 0, next = packet.Offset + packet.Items.Length < packet.Total;
            ReaderPrevious.Content = prev ? "上一頁" : "上一章";
            ReaderNext.Content = next ? "下一頁" : "下一章";
            ReaderPrevious.IsEnabled = prev || index > 0;
            ReaderNext.IsEnabled = next || index + 1 < toc.Chapters.Length;
            ReaderStudio.IsEnabled = packet.Items.Length != 0;
            initialized = true;
            Draw(anchor);
            if (end) _ = Dispatcher.InvokeAsync(() => { if (page == packet) Surface.ScrollToEdge(true); }, DispatcherPriority.Loaded);
            return true;
        }
        catch (Exception ex) { Failure(ex); return false; }
        finally
        {
            loading = false;
            Loading.Visibility = Visibility.Collapsed;
            ViewArea.IsEnabled = true;
            if (!shut && page != null) { Surface.Focus(); ScheduleSave(); }
        }
    }

    private static ReaderParagraph[] Prepare(ReaderPage page)
    {
        ReaderPicture[] Art(string? id, string where) => page.Illustrations
            .Where(i => (i.Anchor == id || i.Anchor == null && page.Items.FirstOrDefault()?.Id == id) && i.Placement == where)
            .Select(i => new ReaderPicture(i.Resource, i.Alt)).ToArray();
        if (page.Items.Length == 0)
            return [new ReaderParagraph("image-only", "", "", default, default,
                Status: page.Illustrations.Length == 0 ? "本章沒有可顯示的文字或插圖" : "",
                Before: Art(null, "before"), After: Art(null, "after"))];
        return page.Items.Select(r => new ReaderParagraph(r.Id,r.Source,r.Target,r.SourceNodes,r.TargetNodes,
            r.Label,r.BlankLinesBefore,r.Tag,Art(r.Id,"before"),Art(r.Id,"after"),r.JoinPrevious)).ToArray();
    }

    private void Draw(ReaderAnchor? anchor)
    {
        if (page == null || toc == null) return;
        var row = LineAt(anchor);
        if (anchor != null && row != null)
        {
            bool source = state.View == ReaderView.Source || row.Target == null ||
                state.View == ReaderView.Parallel && anchor.IsSource;
            if (source != anchor.IsSource || !Valid(row.Text(source),anchor))
                anchor = new ReaderAnchor(row.Id, source, 0);
        }
        ReadTranslation.Tag = state.View == ReaderView.Translation;
        ReadSource.Tag = state.View == ReaderView.Source;
        ReadParallel.Tag = state.View == ReaderView.Parallel;
        Vertical.Tag = state.Vertical;
        Horizontal.Tag = !state.Vertical;
        SizeLabel.Text = $"{state.Size:N0} px";
        Smaller.IsEnabled = state.Size > 16;
        Bigger.IsEnabled = state.Size < 36;
        redrawing = true;
        try
        {
            Surface.SetPage(paragraphs, pictures, state.View, state.Vertical, state.Size,
                state.People ? Words("人物") : [], state.Terms ? Words("術語") : [], anchor);
        }
        finally { redrawing = false; }
        UpdateSelection();
        ScheduleSave();
    }

    private static bool Valid(string text, ReaderAnchor a)
    {
        if (a.Start < 0 || a.Length < 0 || a.Start > text.Length - a.Length) return false;
        var points = StringInfo.ParseCombiningCharacters(text);
        bool At(int p) => p == text.Length || Array.BinarySearch(points, p) >= 0;
        return At(a.Start) && At(a.Start + a.Length);
    }

    private async void Turn(object sender, RoutedEventArgs e) => await Step(sender == ReaderNext);
    private async Task Step(bool forward)
    {
        if (page == null || toc == null || loading || writing ||
            !(forward ? ReaderNext : ReaderPrevious).IsEnabled) return;
        Notice("");
        int next = page.Offset + page.Items.Length;
        if (forward && next < page.Total || !forward && page.Offset != 0)
            await LoadPage(page.Chapter, forward ? next : page.PreviousOffset ?? Math.Max(0,page.Offset - 40), end: !forward);
        else
        {
            var chapter = toc.Chapters[chapterIndex + (forward ? 1 : -1)];
            int last = Math.Max(0,chapter.Total-1);
            await LoadPage(chapter.Id, forward ? 0 : edition ? last / 40 * 40 : last, end: !forward);
        }
    }

    private DateTime lastWheel;
    private async void Wheel(object sender, MouseWheelEventArgs e)
    {
        bool forward = e.Delta < 0;
        if (loading || !(forward ? Surface.AtEnd : Surface.AtStart)) return;
        e.Handled = true;
        if ((DateTime.UtcNow - lastWheel).TotalMilliseconds < 500) return;
        lastWheel = DateTime.UtcNow;
        await Step(forward);
    }

    private void Options(object sender, RoutedEventArgs e)
    {
        OptionsCard.Visibility = Visible(!OptionsCard.IsVisible);
        if (!OptionsCard.IsVisible) Surface.Focus();
    }
    // At the very top keep the title, ruby and any leading plate in view.
    private ReaderAnchor? ReflowPosition => Surface.AtStart && (Surface.SelectionStart == null ||
        Here is { Start:0, Length:0 } first && first.Id == page?.Items.FirstOrDefault()?.Id) ? null : Here;
    private void Direction(object sender, RoutedEventArgs e) { state.Vertical = sender == Vertical; Draw(ReflowPosition); }
    private void FontChange(object sender, RoutedEventArgs e)
    {
        state.Size = Math.Clamp(state.Size + (sender == Bigger ? 2 : -2),16,36);
        Draw(ReflowPosition);
    }
    private void Highlight(object sender, RoutedEventArgs e)
    {
        if (!initialized) return;
        state.People = MarkPeople.IsChecked == true;
        state.Terms = MarkTerms.IsChecked == true;
        Draw(ReflowPosition);
    }
    private void ChangeMode(object sender, RoutedEventArgs e)
    {
        if (edition) return;
        state.View = sender == ReadSource ? ReaderView.Source :
            sender == ReadParallel ? ReaderView.Parallel : ReaderView.Translation;
        Draw(ReflowPosition);
        Surface.Focus();
    }

    private void ToggleImmersion(object sender, RoutedEventArgs e)
    {
        immersive = !immersive;
        OptionsCard.Visibility = Contents.Visibility = Visibility.Collapsed;
        Message.Visibility = Visible(!immersive && ReaderNotice.Text.Length != 0);
        Header.Visibility = Footer.Visibility = Visible(!immersive);
        RestoreChrome.Visibility = Visible(immersive);
        Surface.Focus();
    }

    private void Leave(object? sender, CancelEventArgs e)
    {
        if (writing || composing) { e.Cancel = true; return; }
        if (Dirty)
        {
            e.Cancel = true;
            AskDiscard(true);
            return;
        }
        SavePosition();
    }
}
