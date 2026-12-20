#nullable enable
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;

namespace Workshop.Desktop;

internal sealed partial class EditorPanel : UserControl, IDisposable
{
    private readonly CancellationTokenSource lifetime = new();
    private readonly Dictionary<string, TreeViewItem> chapters = new();
    private readonly Dictionary<string, TreeViewItem> leaves = new();
    private CoreHost host = null!;
    private string bookId = "";
    private Catalog catalog = null!;
    private Page page = null!;
    private Paragraph current = null!;
    private Unit unit = null!;
    private Scope scope;
    private int generation;
    private bool rendering, moving, saving, prompting, stale;
    private bool refreshing, refreshRequested;
    private string baseline = "";
    private string? pendingCommand;

    internal event Action<JsonObject, int, string>? SelectionChanged;
    internal event Action? Saved;
    internal bool Dirty => TargetText.Text != baseline || pendingCommand != null;
    internal bool Busy => moving || saving || prompting || composing || page == null;
    internal string UnsavedText => TargetText.Text;

    public EditorPanel()
    {
        InitializeComponent();
        WatchComposition();
        SetButtons();
        SizeChanged += (_, e) =>
        {
            if (e.WidthChanged && e.NewSize.Width > 0 && e.NewSize.Width < 580 &&
                (e.PreviousSize.Width == 0 || e.PreviousSize.Width >= 580))
                SetNavigation(false);
        };
    }

    internal async Task BindAsync(CoreHost host, string bookId)
    {
        if (!await PrepareCloseAsync()) return;
        this.host = host;
        this.bookId = bookId;
        await LoadAsync(null, reset: true);
    }

    internal async Task RefreshAsync()
    {
        if (page == null || Busy || lifetime.IsCancellationRequested) return;
        // A long chapter can take several work updates to read. Allow the current
        // read to finish and coalesce the updates into one fresh snapshot.
        if (refreshing) { refreshRequested = true; return; }
        refreshing = true;
        try
        {
            do
            {
                refreshRequested = false;
                await LoadAsync(null);
            }
            while (refreshRequested && !Busy && !lifetime.IsCancellationRequested);
        }
        finally { refreshing = false; }
    }

    // No asynchronous response gets to select another paragraph after a user action.
    // Refresh in place if possible, especially during composition or while comparing text.
    private async Task LoadAsync(Chapter? next, bool reset = false)
    {
        var ticket = ++generation;
        try
        {
            var data = await host.CallAsync("GET", $"/books/{bookId}/hierarchy", null, lifetime.Token);
            if (ticket != generation) return;
            var tree = Read<Catalog>(data);
            if (tree.Works.Single().Book != bookId) throw new JsonException();
            var list = tree.Volumes.SelectMany(v => v.Chapters).ToArray();
            next ??= reset || page == null ? list.FirstOrDefault(c => c.Paragraphs > 0)
                : list.FirstOrDefault(c => c.Id == page.ChapterId);
            if (next == null || (!reset && page != null && catalog.Works[0].Revision != tree.Works[0].Revision))
                throw new InvalidOperationException("目錄已變更或沒有可譯的段落。請回書庫重新開啟。");
            var value = await FetchPageAsync(next);
            if (ticket != generation) return;
            var changed = reset || page == null || page.ChapterId != value.ChapterId;
            var focus = changed
                ? value.Paragraphs.FirstOrDefault(p => p.PartialText != null) ?? value.Paragraphs.First()
                : value.Paragraphs.Single(p => p.Id == current.Id);
            var languageChanged = !changed && page!.SourceLanguage != value.SourceLanguage;
            var card = value.Units.Single(u => u.Id == focus.Unit);
            var keep = !changed && Dirty;
            if (keep && (unit.Selected != card.Selected || unit.Version != card.Version ||
                         unit.DraftVersion != card.DraftVersion || !card.Actions.Edit.Enabled ||
                         current.Target != focus.Target))
                stale = true;
            rendering = true;
            try
            {
                if (reset || page == null) FillTree(list);
                if (changed && !reset && page != null) Fold(chapters[page.ChapterId]);
                catalog = tree;
                page = value;
                ShowChapter(changed);
                ShowParagraph(focus, changed ? Scope.Paragraph : scope, keep);
            }
            finally { rendering = false; }
            if (changed || languageChanged) NotifySelection();
        }
        catch (Exception ex) when (ticket == generation)
        {
            Report(ex);
            if (reset) throw;
        }
        catch (Exception) when (ticket != generation) { }
    }

    private static TreeViewItem Node(string id, string text, object tag)
    {
        var node = new TreeViewItem { Tag = tag, Header = new TextBlock { TextTrimming = TextTrimming.CharacterEllipsis } };
        AutomationProperties.SetAutomationId(node, id);
        LabelNode(node, text);
        return node;
    }

    private static void LabelNode(TreeViewItem node, string text)
    {
        ((TextBlock)node.Header).Text = text;
        AutomationProperties.SetName(node, text);
    }

    private static void Fold(TreeViewItem node)
    {
        node.IsExpanded = false;
        node.Items.Clear();
        node.Items.Add("載入中…");
    }

    private void FillTree(Chapter[] list)
    {
        chapters.Clear();
        ChapterTree.Items.Clear();
        foreach (var chapter in list)
        {
            var node = Node($"Chapter{chapter.Number + 1}", $"{chapter.Number + 1}　{chapter.Title}", chapter);
            node.ToolTip = $"{chapter.Title}　{chapter.Paragraphs} 段";
            node.IsEnabled = chapter.Paragraphs > 0;
            if (node.IsEnabled)
            {
                Fold(node);
                node.Expanded += (_, e) =>
                {
                    if (!rendering && e.OriginalSource == node && chapter.Id != page.ChapterId) node.IsSelected = true;
                };
            }
            chapters.Add(chapter.Id, node);
            ChapterTree.Items.Add(node);
        }
    }

    private void ShowChapter(bool changed)
    {
        var chapter = chapters[page.ChapterId];
        if (changed)
        {
            leaves.Clear();
            chapter.Items.Clear();
            var index = 0;
            foreach (var group in page.Paragraphs.GroupBy(p => p.Unit))
            {
                var block = Node($"Unit{++index}", $"區塊 {index}　{group.Count()} 段", group.First().Id);
                foreach (var p in group)
                {
                    var leaf = Node($"Paragraph{p.Order}", "", p.Id);
                    // A scope button can change the range without moving the caret in the tree.
                    // Clicking the same highlighted paragraph again must narrow the range too.
                    leaf.PreviewMouseLeftButtonDown += (_, _) =>
                    {
                        if (!moving && leaf.IsSelected) ScopeParagraph.IsChecked = true;
                    };
                    leaves.Add(p.Id, leaf);
                    block.Items.Add(leaf);
                }
                block.IsExpanded = true;
                chapter.Items.Add(block);
            }
            chapter.IsExpanded = true;
        }
        foreach (var p in page.Paragraphs)
        {
            var label = p.Alignment == "candidate" ? "待選" : p.Saved ? "已存" : "待補";
            var node = leaves[p.Id];
            LabelNode(node, $"第 {p.Order} 段　{label}");
            node.ToolTip = p.Source.Length <= 80 ? p.Source : p.Source[..80] + "…";
        }
        var book = catalog.Progress;
        BookProgress.Text = $"全書流程完成 {book.Complete}／{book.Chapters} 章";
        var c = page.Counts;
        ChapterProgress.Text = $"本章已存 {c.SavedParagraphs}／{c.Paragraphs} 段，待補 {c.Paragraphs - c.SavedParagraphs} 段　完整選稿 {c.SelectedUnits}／{c.Units} 區塊";
        NextMissing.IsEnabled = c.SavedParagraphs < c.Paragraphs;
    }

    private void SelectLeaf(bool focus)
    {
        var node = leaves[current.Id];
        chapters[page.ChapterId].IsExpanded = true;
        ((TreeViewItem)node.Parent).IsExpanded = true;
        node.IsSelected = true;
        if (focus) node.Focus();
        node.BringIntoView();
    }

    private void ShowParagraph(Paragraph part, Scope choice, bool keep = false)
    {
        var moved = current == null || part.Id != current.Id;
        current = part;
        unit = page.Units.Single(u => u.Id == part.Unit);
        scope = choice;
        ScopeRow.IsEnabled = true;
        (choice switch
        {
            Scope.Book => ScopeBook, Scope.Chapter => ScopeChapter,
            Scope.Unit => ScopeUnit, _ => ScopeParagraph
        }).IsChecked = true;
        var pos = Array.IndexOf(page.Units, unit) + 1;
        Location.Text = $"章 {page.Chapter + 1} · 區塊 {pos} · 第 {part.Order} 段";
        Location.ToolTip = Location.Text;
        SourceHeading.Text = page.SourceLanguage switch
        {
            "ja" => "原文 · 日文", "zh-Hans" => "原文 · 簡體中文",
            "zh-Hant" => "原文 · 繁體中文", _ => "原文 · 語言待確認"
        };
        if (moved || SourceText.Text != part.Source) SourceText.Text = part.Source;
        if (!keep)
        {
            stale = false;
            baseline = part.Target ?? part.PartialText ?? "";
            if (moved || TargetText.Text != baseline)
            {
                var caret = moved ? 0 : TargetText.SelectionStart;
                var length = moved ? 0 : TargetText.SelectionLength;
                TargetText.IsUndoEnabled = false;
                TargetText.Text = baseline;
                TargetText.IsUndoEnabled = true;
                TargetText.Select(caret, length);
            }
        }
        if (moved) SelectLeaf(false);
        TargetHeading.Text = part.Target != null ? $"譯文 · 選稿第 {unit.Version} 版" +
            (unit.Locked ? " · 已鎖定" : "") : part.PartialText != null ? "譯文 · 已存局部稿" :
            part.Saved ? "譯文 · 候選待選" : "譯文 · 待補";
        Placeholder.Text = part.Saved ? "此區塊有候選，仍需確認選稿。" : "選好範圍後，在翻譯面板預覽並開始翻譯。";
        ShowScope();
        ShowEditState();
    }

    private string CheckLabel()
    {
        if (unit.Checked) return "同版模型檢查通過";
        if (page.SourceLanguage is "zh-Hans" or "zh-Hant") return "本機處理 · 模型未檢查";
        string[] states = [unit.Checks.Audit.State, unit.Checks.Recheck.State];
        if (states.Contains("rejected")) return "模型檢查未通過";
        if (states.Contains("different_target")) return "舊版檢查不適用";
        if (states.Any(s => s is "carried_unverified" or "missing_evidence" or "approved"))
            return "檢查依據待核對";
        return "模型尚未檢查";
    }

    private void ShowScope()
    {
        if (scope == Scope.Book)
        {
            var book = catalog.Progress;
            SelectionProgress.Text = $"本次選取全書　{book.Paragraphs} 段 · {book.Units} 區塊";
            return;
        }
        var chosen = SelectedParts(scope);
        var label = chosen.Any(p => p.Alignment == "candidate") ? "已存，待選" : "已存";
        SelectionProgress.Text = $"本次選取　{label} {chosen.Count(p => p.Saved)}／{chosen.Length} 段 · {chosen.Select(p => p.Unit).Distinct().Count()} 區塊";
    }

    private void NotifySelection() => SelectionChanged?.Invoke(Selection(scope), page.Chapter, page.SourceLanguage ?? "");

    private void ChangeScope(object sender, RoutedEventArgs e)
    {
        if (rendering || page == null) return;
        scope = sender == ScopeBook ? Scope.Book : sender == ScopeChapter ? Scope.Chapter :
            sender == ScopeUnit ? Scope.Unit : Scope.Paragraph;
        ShowScope();
        NotifySelection();
    }

    private async void ChooseNode(object sender, RoutedPropertyChangedEventArgs<object> e)
    {
        if (rendering || moving || page == null || e.NewValue is not TreeViewItem node) return;
        // WPF selects the parent automatically when folding the current branch.
        // Folding a branch is never permission to translate more text.
        if (!node.IsExpanded && node.HasItems && e.OldValue is TreeViewItem previous &&
            (previous.Parent == node || (previous.Parent as TreeViewItem)?.Parent == node)) return;
        if (node.Tag is Chapter chapter)
        {
            if (chapter.Id == page.ChapterId)
            {
                ScopeChapter.IsChecked = true;
                return;
            }
            await MoveAsync(chapter, null, Scope.Paragraph);
        }
        else if (node.Tag is string id)
            await MoveAsync(null, page.Paragraphs.Single(p => p.Id == id), node.HasItems ? Scope.Unit : Scope.Paragraph);
    }

    private async Task MoveAsync(Chapter? chapter, Paragraph? part, Scope choice)
    {
        if (moving || saving || prompting) return;
        var treeFocus = ChapterTree.IsKeyboardFocusWithin;
        moving = true;
        ++generation;
        bool restore = false;
        try
        {
            if (part?.Id != current.Id && !await PrepareCloseAsync())
            {
                restore = true;
                return;
            }
            if (chapter != null)
            {
                ChapterTree.IsEnabled = ScopeRow.IsEnabled = false;
                TargetText.IsReadOnly = true;
                Notice.Text = "正在讀取下一章…";
                await LoadAsync(chapter);
                restore = page.ChapterId != chapter.Id;
                return;
            }
            rendering = true;
            ShowParagraph(page.Paragraphs.Single(p => p.Id == part!.Id), choice, Dirty);
            NotifySelection();
        }
        finally
        {
            rendering = true;
            if (!lifetime.IsCancellationRequested)
            {
                if (chapter != null && chapter.Id != page.ChapterId) chapters[chapter.Id].IsExpanded = false;
                ScopeRow.IsEnabled = true;
                SetButtons();
                if (restore || scope == Scope.Paragraph)
                    SelectLeaf(ChapterTree.IsKeyboardFocusWithin || (treeFocus && !restore && Keyboard.FocusedElement == null));
            }
            rendering = moving = false;
        }
    }

    private async void JumpToMissing(object sender, RoutedEventArgs e)
    {
        if (page == null || !NextMissing.IsEnabled) return;
        var missing = page.Paragraphs.Where(p => !p.Saved);
        await MoveAsync(null, missing.FirstOrDefault(p => p.Order > current.Order) ?? missing.First(), Scope.Paragraph);
    }

    private void ToggleNavigation(object sender, RoutedEventArgs e) =>
        SetNavigation(NavigationPane.Visibility != Visibility.Visible);

    private void SetNavigation(bool show)
    {
        NavigationPane.Visibility = show ? Visibility.Visible : Visibility.Collapsed;
        ToggleTree.Content = show ? "收合目錄" : "展開目錄";
    }

    private async void RefreshClicked(object sender, RoutedEventArgs e) => await RefreshAsync();

    public void Dispose()
    {
        if (lifetime.IsCancellationRequested) return;
        SelectionChanged = null;
        Saved = null;
        ++generation;
        lifetime.Cancel();
        lifetime.Dispose();
    }
}
