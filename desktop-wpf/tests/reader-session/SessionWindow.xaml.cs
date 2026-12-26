using System;
using System.ComponentModel;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Threading;
using Microsoft.Win32;

namespace Workshop.Desktop;

public partial class SessionApp : Application
{
    private async void Start(object sender, StartupEventArgs e)
    {
        if (e.Args is ["--check-chapters", var chapterFolder])
        {
            Shutdown(await SessionWindow.CheckChapterNames(Path.GetFullPath(chapterFolder)));
            return;
        }
        if (e.Args is ["--check", var folder])
        {
            Shutdown(await SessionWindow.Check(Path.GetFullPath(folder)));
            return;
        }
        if (e.Args is ["--check-review", var reviewFolder])
        {
            Shutdown(await SessionWindow.CheckReview(Path.GetFullPath(reviewFolder)));
            return;
        }
        if (e.Args is [var check, var location] &&
            check is "--check-terms" or "--check-suggestions" or "--check-publication" or "--check-withdrawal")
        {
            string path = Path.GetFullPath(location);
            Shutdown(await (check switch
            {
                "--check-terms" => SessionWindow.CheckTerms(path),
                "--check-withdrawal" => SessionWindow.CheckWithdrawal(path),
                "--check-suggestions" => SessionWindow.CheckSuggestions(path),
                _ => SessionWindow.CheckPublication(path)
            }));
            return;
        }
        if (e.Args is ["--check-book" or "--check-observation", var trial])
        {
            Shutdown(await SessionWindow.CheckWholeBook(Path.GetFullPath(trial), forms: e.Args[0] == "--check-observation"));
            return;
        }
        if (e.Args is ["--check-release" or "--check-blocked", var evidence, var upgraded])
        {
            Shutdown(await SessionWindow.CheckWholeBook(Path.GetFullPath(evidence), Path.GetFullPath(upgraded),
                unresolved: e.Args[0] == "--check-blocked"));
            return;
        }
        try
        {
            bool firstRead = e.Args is ["--first-read", _];
            string root = e.Args switch
            {
                [] => Path.Combine(AppContext.BaseDirectory, "workspace-r06"),
                ["--project" or "--first-read", var prepared] when
                    File.Exists(Path.Combine(prepared, "book.json")) &&
                    File.Exists(Path.Combine(prepared, "reader.sqlite"))
                    => Path.TrimEndingDirectorySeparator(Path.GetFullPath(prepared)),
                _ => throw new ArgumentException("請指定已建立的閱讀器試讀副本。")
            };
            var window = new SessionWindow(root);
            MainWindow = window;
            window.Closed += (_, _) => Shutdown();
            if (firstRead) window.InviteFirstRead();
            window.Show();
            if (!firstRead) await window.OpenBook();
        }
        catch (Exception ex)
        {
            MessageBox.Show(ex.Message, "無法開啟試讀本", MessageBoxButton.OK, MessageBoxImage.Error);
            Shutdown(1);
        }
    }
}

internal partial class SessionWindow : Window
{
    private readonly SessionHost host;
    private readonly EditQueue queue;
    private readonly DispatcherTimer hide = new() { Interval = TimeSpan.FromSeconds(4) };
    private Chapter[] chapters = [];
    private ChapterLabels labels = ChapterLabels.Empty;
    private bool vertical, busy = true, closing, closeRequested, saving;
    private int size;
    private Button? tool;
    private string? exported;
    private int ChapterIndex => queue.Chapter;
    private int Version => queue.Version;

    internal SessionWindow(string path, Func<SessionHost, object, Task<Receipt?>>? transport = null)
    {
        InitializeComponent();
        project = Path.TrimEndingDirectorySeparator(Path.GetFullPath(path));
        host = new(project);
        queue = new EditQueue(transport == null ? host.Call<Receipt?> : msg => transport(host, msg));
        InitLookup();
        Paper.PositionChanged += (_, _) => UpdateSectionEnd();
        Paper.RevisionRequested += BeginRevision;
        queue.Updated += OnSaveState;
        Paper.Edited += edit =>
        {
            if (tool != null) Collapse();
            queue.Edited(edit);
        };
        Paper.HistoryRequested += async undo => await Saved(() => Jump(undo ? "undo" : "redo"));
        Paper.EditRejected += message => Say(message, true);
        Paper.SelectionChanged += (_, _) =>
        {
            Dispatcher.BeginInvoke(DispatcherPriority.Background, () =>
            {
                if (!busy && !Paper.IsComposing && !closing) queue.Moved(Paper.DocumentPosition);
            });
        };
        Closing += OnClosing;
        Closed += (_, _) => { hide.Stop(); StopSuggestions(); host.Dispose(); };
        PreviewKeyDown += Shortcuts;
        Paper.PreviewMouseLeftButtonDown += (_, _) => { if (!Paper.IsComposing) queue.Pause(); };
        hide.Tick += (_, _) =>
        {
            hide.Stop();
            if (queue.Dirty || queue.Error != null) return;
            if (tool == null && observation == null && !Bar.IsMouseOver && !Bar.IsKeyboardFocusWithin) Bar.Opacity = 0;
            Status.Text = "";
            Folder.Visibility = Visibility.Collapsed;
        };
        PreviewMouseMove += (_, ev) =>
        {
            if (ev.GetPosition(Page).Y <= Bar.ActualHeight + 12) ShowTools();
        };
        Bar.GotKeyboardFocus += (_, _) => ShowTools();
        State();
    }

    private void ShowTools()
    {
        Bar.Opacity = 1;
        hide.Stop();
        hide.Start();
    }

    internal async Task OpenBook()
    {
        Book book = await host.Call<Book>(new { op = "start" });
        vertical = book.Vertical;
        size = book.Size;
        chapters = book.Chapters;
        labels = ChapterLabels.From(chapters.Select(c => (c.Index, c.Title)));
        BookTitle.Text = book.Title;
        Title = book.Title + "    ·    譯本工房  /  試讀副本";
        ShowPage(book.Page);
        busy = false;
        State();
        if (!queue.Recovery && !invited)
            Say("直接選字即可修改，會自動存入試讀副本。移到上緣可顯示工具列。");
        if (!invited)
        {
            if (ShowActivated) Paper.FocusEditor();
            ResumeClose();
        }
    }

    private void ShowPage(Snapshot page)
    {
        Collapse();
        Paper.SetEditableDocument(page.Text, vertical, size, page.Protections, page.Position.Position);
        if (!chapters.Any(c => c.Index == page.Chapter)) throw new InvalidDataException("找不到這一章。");
        ChapterTitle.Text = labels.Get(page.Chapter);
        queue.Load(page);
        UpdateSectionEnd();
        UpdateSuggestion();
    }

    private Task<Snapshot> ReadPage(int chapter) => host.Call<Snapshot>(new { op = "page", chapter });

    private void Say(string message, bool warn = false)
    {
        Status.Text = message;
        Status.Foreground = (Brush)FindResource(warn ? "Gold" : "Muted");
        Folder.Visibility = Visibility.Collapsed;
        hide.Stop();
        if (!warn) hide.Start();
    }

    private void OnSaveState()
    {
        State();
        if (queue.Dirty)
        {
            saving = true;
            if (queue.Error == null) Say("正在儲存…");
        }
        else if (saving)
        {
            saving = false;
            Say($"已存入副本　·　第 {Version} 版");
        }
    }

    private static string DraftInfo(Change change)
    {
        if (change.Kind == "undo") return "上次操作為復原。";
        if (change.Kind == "redo") return "上次操作為重做。";
        if (change.Kind == "restore") return $"上次操作為還原第 {change.Target} 版。";
        string text = string.Concat(change.Edits.Select(x => x.Replacement));
        if (text == "\n") return "上次操作為換段。";
        if (text == "\u2028") return "上次操作為段內換行。";
        if (text.Length == 0) return "上次操作為刪除「" + Short(change.Edits[0].Old, 28) + "」。";
        return "暫存文字「" + Short(text, 45) + "」。";
    }

    private void State()
    {
        bool locked = queue.Error != null || queue.NeedPage || unconfirmed != null;
        bool revising = draftEdit != null;
        bool ready = !busy && !locked && !revising;
        Bar.IsEnabled = Paper.IsEnabled = Drawer.IsEnabled = ready;
        Suggestion.IsEnabled = NextSection.IsEnabled = ready;
        UpdateSectionEnd();
        RevisionStrip.Visibility = revising && !locked ? Visibility.Visible : Visibility.Collapsed;
        RevisionStrip.IsEnabled = !busy;
        Warning.IsEnabled = !busy;
        Undo.IsEnabled = queue.CanUndo || queue.Dirty;
        Redo.IsEnabled = queue.CanRedo && !queue.Dirty;
        Notice.Visibility = locked || revising ? Visibility.Collapsed : Visibility.Visible;
        Warning.Visibility = locked ? Visibility.Visible : Visibility.Collapsed;
        if (unconfirmed != null)
        {
            Reason.Text = "尚未確認這次操作的結果，暫停改稿。查詢結果不會再寫入一次。";
            Retry.Content = "查詢儲存結果";
            Retry.IsEnabled = true;
            Backup.Visibility = Discard.Visibility = Visibility.Collapsed;
            return;
        }
        if (locked)
        {
            Reason.Text = queue.Error ?? "修改已存入副本，請重新讀取現稿。";
            if (queue.Recovery) Reason.Text += " " + DraftInfo(queue.First);
            Retry.Content = queue.NeedPage ? "重新讀取" : queue.Unknown ? "查詢儲存結果" :
                queue.Recovery ? "接回暫存" : "重試儲存";
            Retry.IsEnabled = !queue.Recovery || queue.Unknown || queue.First.Expected == Version;
            Discard.Visibility = queue.Unknown || queue.NeedPage ? Visibility.Collapsed : Visibility.Visible;
            Discard.Content = queue.Recovery ? "捨棄暫存" : "放棄未存修改";
            Backup.Visibility = queue.NeedPage ? Visibility.Collapsed : Visibility.Visible;
        }
    }

    // Navigation, derived views and publication must cross the same save barrier.
    private async Task Saved(Func<Task> action)
    {
        if (busy || queue.Error != null || queue.NeedPage || draftEdit != null || unconfirmed != null) return;
        if (Paper.IsComposing) { Say("請先選字或取消組字。", true); return; }
        busy = true;
        State();
        try
        {
            await queue.Flush();
            if (queue.Dirty) return;
            await action();
        }
        catch (Exception e) { Say(e.Message, true); }
        finally
        {
            busy = false;
            if (!closing)
            {
                State();
                if (tool == null && ShowActivated && draftEdit == null && unconfirmed == null) Paper.FocusEditor();
                ResumeClose();
            }
        }
    }

    private void ResumeClose()
    {
        if (!closeRequested) return;
        closeRequested = false;
        if (queue.Error == null && !queue.NeedPage) _ = Dispatcher.BeginInvoke(Close);
    }

    private Task SaveView(ReaderPosition? position = null) => host.Call<object?>(new { op = "position", chapter = ChapterIndex,
        expected = Version, position = SavedPosition.From(position ?? Paper.DocumentPosition), size, vertical });

    // The next entry follows the book order, even for repeated labels and
    // excerpts whose internal indexes are not consecutive or do not start at 0.
    private Chapter? NextEntry()
    {
        int i = Array.FindIndex(chapters, c => c.Index == ChapterIndex);
        return i < 0 || i + 1 >= chapters.Length ? null : chapters[i + 1];
    }

    private void UpdateSectionEnd()
    {
        bool end = chapters.Length > 0 && Paper.AtEnd && Drawer.Visibility != Visibility.Visible;
        var next = end ? NextEntry() : null;
        NextSection.Visibility = next is null ? Visibility.Collapsed : Visibility.Visible;
        SampleEnd.Visibility = end && next is null ? Visibility.Visible : Visibility.Collapsed;
        if (next != null)
        {
            NextLabel.Text = $"下一章　{labels.Get(next.Index)}　→";
            NextSection.ToolTip = labels.Get(next.Index);
            System.Windows.Automation.AutomationProperties.SetName(NextSection, NextLabel.Text);
        }
    }

    private async void GoNextSection(object sender, RoutedEventArgs e)
    {
        if (!NextSection.IsVisible || NextEntry() is not { } next) return;
        int from = ChapterIndex;
        await Saved(async () =>
        {
            if (ChapterIndex != from || queue.Recovery) return;
            await Navigate(next.Index);
            ShowTools();
        });
    }

    private async Task Navigate(int chapter)
    {
        await SaveView();
        ShowPage(await ReadPage(chapter));
        if (!queue.Recovery) await SaveView();
    }

    private async void OnClosing(object? sender, CancelEventArgs args)
    {
        if (closing || invited && !busyOpening) return;
        args.Cancel = true;
        if (busy) { closeRequested = true; return; }
        if (draftEdit != null)
        {
            RevisionHint.Text = "修訂尚未另存。請選擇「另存修訂草稿」或「放棄」後再關閉。";
            return;
        }
        if (unconfirmed != null) return;
        if (observation != null && ShowActivated && queue.Error == null && !queue.NeedPage)
        {
            if (MessageBox.Show(this, "本次讀者紀錄尚未存檔。要放棄紀錄並關閉嗎？已存的譯稿會保留。",
                "讀者紀錄", MessageBoxButton.YesNo, MessageBoxImage.Question, MessageBoxResult.No)
                != MessageBoxResult.Yes) return;
            observation = null;
        }
        if (queue.NeedPage && !queue.Dirty)
        {
            closing = true;
            args.Cancel = false;
            return;
        }
        if (queue.Error != null)
        {
            // A recovered, untouched draft is already durable. A live buffer is
            // different: never close it on a failed save or an unknown receipt.
            if (queue.Recovery && !queue.Unknown)
            {
                closing = true;
                args.Cancel = false;
            }
            return;
        }
        await Saved(async () =>
        {
            try { await SaveView(); }
            catch (Exception) when (ShowActivated)
            {
                if (MessageBox.Show(this, "最後的閱讀位置無法儲存。譯文已存入副本，仍要關閉嗎？",
                    "閱讀位置未儲存", MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No)
                    != MessageBoxResult.Yes) return;
            }
            closing = true;
            _ = Dispatcher.BeginInvoke(Close);
        });
    }

    private void Shortcuts(object sender, KeyEventArgs e)
    {
        if (busy || Paper.IsComposing || e.Key == Key.ImeProcessed) return;
        if (draftEdit != null || unconfirmed != null) return;
        if (e.Key is Key.Left or Key.Right or Key.Up or Key.Down or Key.Home or Key.End)
            queue.Pause();
        if (e.Key == Key.Escape && tool != null) { CloseComparison(); Paper.FocusEditor(); e.Handled = true; }
        if (e.Key == Key.F && Keyboard.Modifiers == ModifierKeys.Control)
        {
            e.Handled = true;
            Tool(Find, e);
        }
        if (e.Key == Key.Tab) ShowTools();
    }

    private void Collapse()
    {
        HideLookup();
        readingReturn = null;
        comparingSuggestion = null;
        UpdateSuggestion();
        tool = null;
        Drawer.Visibility = Visibility.Collapsed;
        UpdateSectionEnd();
        SearchBox.Visibility = Visibility.Collapsed;
        Items.Children.Clear();
    }

    private void HideTool(object sender, RoutedEventArgs e) { CloseComparison(); Paper.FocusEditor(); }

    private async Task Jump(string kind, int? target = null)
    {
        if ((kind == "undo" && !queue.CanUndo) || (kind == "redo" && !queue.CanRedo)) return;
        await queue.Jump(kind, target, Paper.DocumentPosition);
        if (queue.NeedPage) ShowPage(await ReadPage(ChapterIndex));
    }

    private async void History(object sender, RoutedEventArgs e) =>
        await Saved(() => Jump(sender == Undo ? "undo" : "redo"));

    private async void Resolve(object sender, RoutedEventArgs e)
    {
        if (busy || Paper.IsComposing) return;
        if (unconfirmed != null) { await ConfirmWrite(); return; }
        busy = true;
        Warning.IsEnabled = false;
        try
        {
            if (!queue.NeedPage) await queue.Resolve();
            if (queue.NeedPage) ShowPage(await ReadPage(ChapterIndex));
        }
        catch (Exception ex) { Reason.Text = ex.Message; return; }
        finally { busy = false; Warning.IsEnabled = true; }
        State();
        if (ShowActivated) Paper.FocusEditor();
        ResumeClose();
    }

    private async void Keep(object sender, RoutedEventArgs e)
    {
        if (busy || !queue.Dirty) return;
        var dialog = new SaveFileDialog { FileName = "待確認的修改.txt", Filter = "純文字|*.txt", DefaultExt = ".txt" };
        if (dialog.ShowDialog(this) != true) return;
        if (!Path.GetExtension(dialog.FileName).Equals(".txt", StringComparison.OrdinalIgnoreCase))
        {
            Reason.Text = "請使用 .txt 副檔名另存文字。";
            return;
        }
        busy = true;
        Warning.IsEnabled = false;
        try
        {
            string text = Paper.EditorText;
            if (queue.Recovery)
            {
                try
                {
                    text = await host.Call<string>(new { op = "draft", chapter = ChapterIndex,
                        command = queue.First.Command });
                }
                catch (InvalidDataException) when (queue.First.Edits.Length > 0)
                {
                    text = string.Join("\n\n",queue.First.Edits.Select(edit =>
                        $"原選文\n{edit.Old}\n\n替換文字\n{edit.Replacement}"));
                    await File.WriteAllTextAsync(dialog.FileName, text);
                    Reason.Text = "無法還原整章。已另存原選文和替換文字，暫存仍保留。";
                    return;
                }
            }
            await File.WriteAllTextAsync(dialog.FileName, text.Replace('\u2028', '\n'));
            Reason.Text = "已另存文字。存檔狀態仍需確認。";
        }
        catch (Exception ex) { Reason.Text = ex.Message; }
        finally { busy = false; Warning.IsEnabled = true; }
    }

    private async void DiscardPending(object sender, RoutedEventArgs e)
    {
        if (busy || !queue.Dirty || queue.Unknown) return;
        if (MessageBox.Show(this, "確定放棄未存的輸入，回到已儲存的現稿？", "捨棄修改",
            MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) != MessageBoxResult.Yes) return;
        busy = true;
        Warning.IsEnabled = false;
        try
        {
            var current = await ReadPage(ChapterIndex);
            if (current.Pending.Any(p => p.Command == queue.First.Command))
                current = await host.Call<Snapshot>(new { op = "discard", chapter = ChapterIndex,
                    command = queue.First.Command, change = queue.LastStaged ?? queue.First });
            saving = false;
            queue.Discarded();
            ShowPage(current);
            Say("已回到儲存過的現稿。");
        }
        catch (Exception ex) { Reason.Text = ex.Message; return; }
        finally { busy = false; Warning.IsEnabled = true; }
        State();
    }
}
