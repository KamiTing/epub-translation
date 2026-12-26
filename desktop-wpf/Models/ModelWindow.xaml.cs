using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;

namespace Workshop.Desktop;

internal partial class ModelWindow : Window
{
    private sealed class ServiceState
    {
        internal CatalogModel[] Catalog = [];
        internal string[] Verified = [];
        internal string Result = "";
        internal string Test = "尚未測試推論。";
    }

    private readonly ModelConnection connection;
    private readonly ModelRole[] roles;
    private readonly ModelRole[] defaults = ModelRole.Defaults();
    private readonly ServiceState[] states;
    private readonly string?[] modelErrors;
    private readonly TextBlock[] summaries;
    private readonly Action save;
    private int index;
    private ModelRole Role => roles[index];
    private ServiceState State => states[index];
    private bool painting = true;
    private CancellationTokenSource? pending;
    private TaskCompletionSource<string>? authorization;

    internal ModelWindow(CoreHost host, ModelRole[] values, string warning, Action commit)
    {
        connection = new(host);
        roles = values;
        save = commit;
        states = roles.Select(_ => new ServiceState()).ToArray();
        modelErrors = roles.Select(r => r.NeedsSelection ? r.QwenWarning : null).ToArray();
        summaries = roles.Select(r => new TextBlock
        {
            Text = TileText(r), ToolTip = r.ShortSelection, FontSize = 13, Margin = new Thickness(0, 5, 0, 0),
            TextTrimming = TextTrimming.CharacterEllipsis
        }).ToArray();
        InitializeComponent();
        Width = Math.Min(Width, SystemParameters.WorkArea.Width);
        Height = Math.Min(Height, SystemParameters.WorkArea.Height);
        Notice.Text = warning;
        for (int n = 0; n < roles.Length; n++)
        {
            var row = new StackPanel();
            row.Children.Add(new TextBlock { Text = roles[n].Title, FontSize = 16, FontWeight = FontWeights.SemiBold });
            row.Children.Add(summaries[n]);
            var item = new ListBoxItem { Content = row };
            AutomationProperties.SetName(item, roles[n].Title);
            Roles.Items.Add(item);
        }
        Conversion.ItemsSource = new ModelOption[]
        {
            new("taiwan_phrases", "OpenCC · 簡中書轉字形與用詞"), new("glyphs", "OpenCC · 只轉字形"),
            new("breeze", "Breeze2 Q4 · 日文專用初譯、簡中書"), new("breeze_mixed", "Breeze2 Q4 · 也整理繁中來源的混合稿")
        };
        Roles.SelectedIndex = Math.Max(0, Array.FindIndex(roles, r => r.NeedsSelection));
        index = Roles.SelectedIndex;
        Render();
        Loaded += (_, _) => ((ListBoxItem)Roles.SelectedItem).Focus();
    }

    private static Visibility Show(bool visible) => visible ? Visibility.Visible : Visibility.Collapsed;

    private void Render()
    {
        painting = true;
        var r = Role;
        RoleTitle.Text = r.Title;
        Candidate.Text = r.Native && r.Id == "understanding"
            ? "複查與框選重譯共用長篇理解的模型、服務及 API Key。" : r.Candidate;
        Services.ItemsSource = r.Options;
        Services.SelectedValue = r.Key;
        Services.IsEnabled = r.Options.Length > 1;
        ApiFields.Visibility = OutputFields.Visibility = Show(r.Api);
        CustomAddress.Visibility = Show(r.Api && !r.Native);
        ManualFields.Visibility = Show(r.Api);
        NativeOutputHint.Visibility = Show(r.Native);
        Endpoint.Text = r.Api && !r.Native ? r.Endpoint : "";
        Local.IsChecked = r.LocalOnly;
        Secret.Password = r.Secret;
        ModelId.Text = r.Api ? r.Model : "";
        var formats = new List<ModelOption> { new("structured", "結構化 JSON"), new("legacy", "一般 JSON") };
        if (r.Id == "translation") formats.Add(new("plain", "純文字逐行驗證"));
        OutputMode.ItemsSource = formats;
        OutputMode.SelectedValue = r.Output;
        ConvertFields.Visibility = Show(r.Id == "translation");
        Conversion.SelectedValue = r.Conversion;
        CheckFields.Visibility = Show(r.Id == "understanding");
        EffortLabel.Text = r.Id == "understanding" ? "長篇理解思考程度" : "思考程度";
        AutomationProperties.SetName(Effort, EffortLabel.Text);
        ModelPicker.Visibility = Show(r.Api || r.Subscription);
        Connect.Visibility = Show(r.Dedicated || r.Api || r.Subscription);
        Connect.Content = r.Dedicated ? "查詢運行狀態" : "取得模型清單";
        Login.Visibility = Show(r.Subscription);
        Login.Content = r.Key == "codex" ? "登入 Codex" : "登入 Antigravity";
        Probe.Visibility = TestResult.Visibility = Show(r.Dedicated);
        Result.Visibility = Connect.Visibility;
        RefreshSelection();
    }

    // The narrow role list should show which model was picked even when
    // the full vendor label would take up the entire line.
    private static string TileText(ModelRole r) => r.Native && r.Model.Length > 0
        ? "API · " + r.Model : r.ShortSelection;

    private void RefreshSelection()
    {
        painting = true;
        var r = Role;
        summaries[index].Text = TileText(r);
        summaries[index].ToolTip = r.ShortSelection;
        Where.Text = r.Destination;
        KeyLabel.Text = r.OfficialOpenAi ? "API Key（手填優先）　留空時，取得模型清單會使用 Windows 認證管理員的測試金鑰。" :
            r.Native ? "API Key（查詢清單與派送時必填，不會存檔）" : "API Key（依服務需求填寫，不會存檔）";
        AllowWindowsKey.Visibility = Show(r.OfficialOpenAi && r.Secret.Length == 0);
        AllowWindowsKey.IsChecked = r.UseWindowsTestKey;
        Selection.Visibility = Show(r.Dedicated || r.Api || r.Subscription);
        Selection.Text = "實際選擇　" + (r.Model == "" ? "未選模型" : r.Model);
        PolicyHint.Text = r.Conversion.StartsWith("breeze", StringComparison.Ordinal)
            ? "Breeze2 會啟用本機模型，可能改變語意，請核對譯名。"
            : "Sakura、GalTransl 初稿只轉字形。";
        var original = defaults[index];
        Details.Text = $"正式預設　{original.Label}　{(original.Model == "" ? "未選模型" : original.Model)}";
        try
        {
            var p = r.Profile();
            Details.Text += $"\n目前協定　{p["protocol"]}　·　模板 {p["prompt_template"]}　·　輸出 {p["output_contract"]}";
        }
        catch (InvalidOperationException ex) { Details.Text += "\n" + ex.Message; }
        Connect.IsEnabled = !r.Native || r.Secret.Length > 0;
        Result.Text = modelErrors[index] ?? (State.Result.Length > 0 ? State.Result : r.Dedicated ? "尚未查詢本機服務。" :
            r.Native && r.Secret.Length == 0 ? "請輸入本角色的 API Key。也可直接填寫模型 ID。" :
            "尚未取得清單。查詢不會送出書稿。");
        TestResult.Text = State.Test;
        var models = State.Catalog.Select(m => m.Option).ToList();
        if (models.Count == 0) models.Add(new("", r.Api ? "可略過清單，直接輸入模型 ID" : "請先取得模型清單"));
        Available.ItemsSource = models;
        Available.SelectedValue = State.Catalog.Length > 0 ? r.Model : "";
        Available.IsEnabled = State.Catalog.Length > 0;
        var current = State.Catalog.FirstOrDefault(m => m.Option.Id == r.Model);
        bool official = r.OfficialOpenAi;
        Thinking.Visibility = Show(official || r.Subscription || r.Id == "reference");
        string[] levels = r.Id == "reference" ? State.Verified : current?.Levels ?? r.OpenAiLevels(r.Model);
        SetLevels(Effort, levels, r.Effort, current?.Default ?? "", false, official);
        SetLevels(Recheck, levels, r.Recheck, current?.Default ?? "", true, official);
        EffortHint.Visibility = Show(official);
        if (official)
        {
            EffortHint.Text = r.Model.Length == 0 ? "請選取或輸入模型 ID，以便依 OpenAI 官方規格顯示可用檔位。"
                : levels.Length == 0 ? "依 OpenAI 官方規格，尚無法確認此模型支援的檔位，僅使用自動。"
                : "依模型 ID 與 OpenAI 官方規格列出可用檔位。自動會省略思考程度，採用模型預設。";
            if (r.Id == "understanding")
                EffortHint.Text += "複查共用長篇理解模型。選「同長篇理解」會跟隨左側設定，選「自動」則採用模型預設。";
        }
        painting = false;
    }

    private static void SetLevels(ComboBox box, string[] levels, string value, string auto, bool recheck, bool official)
    {
        var options = new List<ModelOption>();
        if (recheck) options.Add(new("", "同長篇理解"));
        options.Add(new("auto", levels.Contains(auto) ? $"自動（預設 {auto}）" : "自動"));
        foreach (string level in levels)
        {
            string label = level switch
            {
                "none" => "不啟用", "minimal" => "最低", "low" => "低", "medium" => "中", "high" => "高",
                "xhigh" => "很高", "max" => "最高", "ultra" => "極高", "persistent" => "持續",
                "off" => "關閉", "on" => "開啟", _ => ""
            };
            options.Add(new(level, label == "" ? level : label + " · " + level));
        }
        bool unverified = !options.Any(o => o.Id == value);
        if (unverified) options.Add(new(value, value + "（未確認）"));
        box.ItemsSource = options;
        box.SelectedValue = value;
        box.IsEnabled = levels.Length > 0 || unverified || recheck && (official || value.Length > 0);
    }

    private void SwitchRole(object sender, SelectionChangedEventArgs e)
    {
        if (painting || Roles.SelectedIndex < 0) return;
        index = Roles.SelectedIndex;
        Render();
        Pane.ScrollToTop();
    }

    private void SwitchService(object sender, SelectionChangedEventArgs e)
    {
        if (painting || Services.SelectedValue is not string key) return;
        Role.Use(key);
        if (Role.Model.Length > 0 || key == "convert") ClearModelError();
        states[index] = new();
        Render();
    }

    private void ChangeAddress(object sender, RoutedEventArgs e)
    {
        if (painting || Role.Native) return;
        painting = true;
        var address = Endpoint.Text.Trim();
        bool unsafeAddress = ModelRole.LooksLikeSecret(address) || roles.Any(r => r.ContainsSecret(address));
        if (unsafeAddress) Endpoint.Clear();
        Role.ConnectTo(Endpoint.Text.Trim(), Local.IsChecked == true);
        Secret.Clear();
        ModelId.Clear();
        states[index] = new();
        if (unsafeAddress) State.Result = "請勿把金鑰填入網址。請重新輸入服務網址。";
        RefreshSelection();
    }

    private void UseOpenAiClick(object sender, RoutedEventArgs e)
    {
        Role.UseOpenAiAddress();
        states[index] = new();
        Render();
        Connect.Focus();
    }

    private void ChangeSecret(object sender, RoutedEventArgs e)
    {
        if (painting) return;
        Role.Secret = Secret.Password.Trim();
        Role.UseWindowsTestKey = false;
        states[index] = new();
        RefreshSelection();
    }

    private void ChangeWindowsKey(object sender, RoutedEventArgs e)
    {
        if (painting) return;
        Role.UseWindowsTestKey = Role.OfficialOpenAi && Role.Secret.Length == 0 && AllowWindowsKey.IsChecked == true;
    }

    private void ClearModelError()
    {
        if (Notice.Text == modelErrors[index]) Notice.Text = "";
        modelErrors[index] = null;
    }

    private void EnterModel(object sender, TextChangedEventArgs e)
    {
        if (painting || !Role.Api) return;
        var id = ModelId.Text.Trim();
        if (Role.Key == "gemini" && id.StartsWith("models/", StringComparison.Ordinal)) id = id[7..];
        bool unsafeId = ModelRole.LooksLikeSecret(id) || roles.Any(r => r.ContainsSecret(id));
        if (unsafeId || !Role.AllowedModel(id))
        {
            painting = true;
            // A partially typed ID can still be corrected. Never retain suspected credentials.
            if (unsafeId) ModelId.Clear();
            Role.SelectModel("");
            modelErrors[index] = !unsafeId && ModelRole.IsQwen4(id)
                ? Role.QwenWarning
                : "模型 ID 無效，請重新輸入。金鑰只能填在 API Key 欄位。";
        }
        else
        {
            Role.SelectModel(id);
            if (id.Length > 0) ClearModelError();
            State.Result = id.Length == 0 ? "" : "已填寫模型 ID，派送時由服務確認是否可用。";
        }
        RefreshSelection();
    }

    private async void SwitchModel(object sender, SelectionChangedEventArgs e)
    {
        if (painting || Available.SelectedValue is not string id || Role.Model == id) return;
        Role.SelectModel(id);
        ClearModelError();
        painting = true;
        if (Role.Api) ModelId.Text = id;
        State.Result = "已選取模型，尚未測試推論。";
        RefreshSelection();
        // ACP reports reasoning levels only for the newly selected model.
        if (Role.Key == "antigravity") await RunAsync(false, false);
    }

    private void SwitchEffort(object sender, SelectionChangedEventArgs e)
    {
        if (painting || sender is not ComboBox box || box.SelectedValue is not string level) return;
        if (box == Effort) Role.Effort = level;
        else Role.Recheck = level;
    }

    private void SwitchConversion(object sender, SelectionChangedEventArgs e)
    {
        if (painting || Conversion.SelectedValue is not string policy) return;
        Role.Conversion = policy;
        RefreshSelection();
    }

    private void SwitchOutput(object sender, SelectionChangedEventArgs e)
    {
        if (painting || OutputMode.SelectedValue is not string format) return;
        Role.Output = format;
        RefreshSelection();
    }

    private void RestoreClick(object sender, RoutedEventArgs e)
    {
        roles[index] = defaults[index].Copy();
        ClearModelError();
        states[index] = new();
        Render();
    }

    private async void FetchClick(object sender, RoutedEventArgs e) => await RunAsync(false, false);
    private async void LoginClick(object sender, RoutedEventArgs e) => await RunAsync(true, false);
    private async void TestClick(object sender, RoutedEventArgs e)
    {
        string details = Role.Id == "reference" ? "用固定算式測試兩次，核對 JSON 與思考開關。" : "以固定日文例句測試一次初譯。";
        if (MessageBox.Show(this, details + "\n只使用本機既有權重，會占用記憶體與運算資源。無遠端額度消耗，不讀取書稿。是否繼續？",
                "確認啟動並測試", MessageBoxButton.YesNo, MessageBoxImage.Question, MessageBoxResult.No) == MessageBoxResult.Yes)
            await RunAsync(false, true);
    }

    private async Task RunAsync(bool login, bool test)
    {
        if (pending != null) return;
        using var timeout = new CancellationTokenSource(TimeSpan.FromMinutes(10));
        using var operation = CancellationTokenSource.CreateLinkedTokenSource(timeout.Token);
        pending = operation;
        var token = operation.Token;
        Roles.IsEnabled = ServiceFields.IsEnabled = Options.IsEnabled = Save.IsEnabled = false;
        Stop.Content = login ? "取消登入" : test ? "取消測試" : "取消等待";
        Stop.Visibility = Visibility.Visible;
        Stop.Focus();
        void Report(string text)
        {
            if (test) TestResult.Text = State.Test = text;
            else Result.Text = State.Result = text;
        }
        try
        {
            Role.Validate();
            if (test)
            {
                State.Verified = [];
                Report("等待本機資源…");
                State.Verified = await connection.Test(Role, Report, token);
            }
            else
            {
                State.Catalog = [];
                RefreshSelection();
                if (login)
                {
                    Report("正在開啟官方登入…");
                    if (Role.Key == "codex") await connection.Codex(Report, token);
                    else await connection.Antigravity(RequestCode, token);
                    token.ThrowIfCancellationRequested();
                    CodePanel.Visibility = Visibility.Collapsed;
                }
                Report("正在查詢服務…");
                var reply = await connection.Catalog(Role, token);
                token.ThrowIfCancellationRequested();
                State.Catalog = reply.Models;
                Report(reply.Status);
            }
        }
        catch (Exception) when (token.IsCancellationRequested)
        {
            Report(timeout.IsCancellationRequested ? "等待逾時，請重新操作。" :
                test ? "已停止等待。進行中的本機推論可能稍後才結束。" : "已停止等待。");
        }
        catch (CoreHostException ex)
        {
            Report(ex.Message);
        }
        catch (OpenAiCredentialException ex)
        {
            Report(ex.Message);
        }
        catch (Exception) when (Role.Api)
        {
            Report("無法取得模型清單。請檢查 API Key、服務連線與清單權限，或直接輸入模型 ID。");
        }
        catch (InvalidOperationException ex) when (ex.GetType() == typeof(InvalidOperationException))
        {
            Report(Role.Secret.Length > 0 || login
                ? "無法確認登入或連線。請檢查官方 CLI、帳號及服務設定。"
                : ex.Message);
        }
        catch (Exception)
        {
            Report(test ? "無法完成測試，請確認服務與本機資源。" :
                "無法確認連線，請檢查服務位置、登入狀態或 CLI 是否可用。");
        }
        finally
        {
            pending = null;
            authorization = null;
            Code.Clear();
            Stop.Visibility = CodePanel.Visibility = Visibility.Collapsed;
            Roles.IsEnabled = ServiceFields.IsEnabled = Options.IsEnabled = Save.IsEnabled = true;
            RefreshSelection();
            if (IsVisible) (test ? Probe : login ? Login : Connect).Focus();
        }
    }

    private Task<string> RequestCode()
    {
        authorization = new(TaskCreationOptions.RunContinuationsAsynchronously);
        Result.Text = "請在瀏覽器完成 Antigravity 登入，再貼上授權碼。";
        CodePanel.Visibility = Visibility.Visible;
        Code.Focus();
        return authorization.Task;
    }

    private void CodeKey(object sender, KeyEventArgs e)
    {
        if (e.Key != Key.Enter) return;
        e.Handled = true;
        SubmitCode(sender, e);
    }

    private void SubmitCode(object sender, RoutedEventArgs e)
    {
        var input = Code.Password;
        Code.Clear();
        if (string.IsNullOrWhiteSpace(input) || input.Length > 8192 || input.IndexOfAny(['\r', '\n', '\0']) >= 0)
        {
            Result.Text = "請貼上不超過 8192 字的單行授權碼。";
            Code.Focus();
            return;
        }
        CodePanel.Visibility = Visibility.Collapsed;
        Result.Text = "正在驗證授權碼…";
        authorization?.TrySetResult(input.Trim());
        authorization = null;
    }

    private void StopClick(object sender, RoutedEventArgs e) => pending?.Cancel();

    private void OnClosed(object? sender, EventArgs e)
    {
        pending?.Cancel();
        painting = true;
        Code.Clear();
        Secret.Clear();
    }

    private void SaveClick(object sender, RoutedEventArgs e)
    {
        if (pending != null) return;
        for (int n = 0; n < roles.Length; n++)
        {
            try
            {
                var role = roles[n];
                if (modelErrors[n] is string error)
                {
                    Roles.SelectedIndex = n;
                    Notice.Text = error;
                    if (Role.Api) ModelId.Focus();
                    else Services.Focus();
                    return;
                }
                role.Validate();
                if (role.Native && role.Model.Length == 0)
                    throw new InvalidOperationException("請直接輸入模型 ID 或從服務清單選取。");
                if (roles.Any(r => r.ContainsSecret(role.Model) || r.ContainsSecret(role.Endpoint)))
                    throw new InvalidOperationException("模型 ID 和服務網址不可包含任何角色的金鑰。");
            }
            catch (InvalidOperationException ex)
            {
                Roles.SelectedIndex = n;
                Notice.Text = ex.Message;
                if (Role.Native) (Role.Model.Length == 0 ? (Control)ModelId : Secret).Focus();
                else if (Role.Api) Endpoint.Focus();
                return;
            }
        }
        try { save(); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            Notice.Text = "設定未儲存。請確認預覽書庫可寫入且磁碟空間足夠。";
            return;
        }
        DialogResult = true;
    }
}
