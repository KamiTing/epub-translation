using System;
using System.IO;
using System.Windows;
using System.Windows.Input;
using System.Windows.Threading;

namespace Workshop.Desktop;

public partial class TrialApp : Application
{
    private async void Start(object sender, StartupEventArgs e)
    {
        var window = new TrialWindow();
        if (e.Args.Length == 0)
        {
            window.Show();
            return;
        }
        // The test run only ever sees the built-in story, and has no contact
        // with the system keyboard, clipboard or any other window.
        if (e.Args is not ["--check" or "--check-input", var path] || Directory.Exists(path) || File.Exists(path))
        {
            Shutdown(2);
            return;
        }
        int result = 0;
        try
        {
            Directory.CreateDirectory(path);
            window.ShowActivated = window.ShowInTaskbar = false;
            window.WindowStartupLocation = WindowStartupLocation.Manual;
            window.Left = window.Top = -20000;
            window.Opacity = 0;
            window.Show();
            await Dispatcher.Yield(DispatcherPriority.ApplicationIdle);
            if (e.Args[0] == "--check-input") await window.CheckInput(path);
            else await window.Check(path);
        }
        catch (Exception ex)
        {
            result = 1;
            if (Directory.Exists(path)) File.WriteAllText(Path.Combine(path, "failure.txt"), ex.ToString());
        }
        Shutdown(result);
    }
}

internal partial class TrialWindow : Window
{
    private const string Story = """
        渡船離岸後，港口只剩下風聲。
        「今晚還會有船來嗎？」澪問。
        老人舉起提燈。
        霧的另一頭，也亮起了一盞燈。
        「妳看，」他說，「妳哥哥回來了。」
        澪踮起腳尖，朝著霧裡揮了揮手。
        船比她記得的小了許多。靠岸時，船頭蹭了兩下木樁，鈴鐺清脆地響了一聲。船上只有一件摺得整整齊齊的舊雨衣。
        「那是他的嗎？」
        老人沒回答。他把燈交給澪，俯身從雨衣底下抽出一封信。
        信紙乾燥，帶著一股曬過太陽的氣味。澪認得那一手歪歪斜斜的字，尤其是自己名字裡那個總會多出一點的雨字頭。
        她翻到背面。那裡畫著一條彎彎的航線，從霧港一直延伸到紙邊，還有一行小字。
        「把燈掛在船頭，我帶妳去看海的另一面。」
        澪回過頭，老人已經解開了纜繩。
        """;

    private bool vertical;
    private int size = 23;

    internal TrialWindow()
    {
        InitializeComponent();
        Loaded += (_, _) =>
        {
            Paper.Edited += _ => UpdateControls();
            Paper.SetEditableText(Story, vertical, size);
            // Start with reading navigation. A click or a selection enables typing.
            Paper.ClearSelection();
            UpdateControls();
            if (ShowActivated) Paper.Focus();
        };
    }

    private void UpdateControls()
    {
        Horizontal.Tag = vertical ? null : "active";
        Vertical.Tag = vertical ? "active" : null;
        Points.Text = size.ToString();
        Larger.IsEnabled = size < 37;
        Smaller.IsEnabled = size > 15;
        Undo.IsEnabled = Paper.CanUndoEdit;
        Redo.IsEnabled = Paper.CanRedoEdit;
    }

    private void History(object sender, RoutedEventArgs e)
    {
        Paper.EditKey(sender == Undo ? Key.Z : Key.Y, ModifierKeys.Control);
        if (ShowActivated && !Paper.IsKeyboardFocusWithin) Paper.Focus();
    }

    private void ResizeText(object sender, RoutedEventArgs e)
    {
        size = Math.Clamp(size + (sender == Smaller ? -2 : 2), 15, 37);
        Reflow();
    }

    private void ChangeDirection(object sender, RoutedEventArgs e)
    {
        vertical = sender == Vertical;
        Reflow();
    }

    private void Reflow()
    {
        Paper.ReflowEditor(vertical, size);
        UpdateControls();
        if (ShowActivated && !Paper.IsKeyboardFocusWithin) Paper.Focus();
    }
}
