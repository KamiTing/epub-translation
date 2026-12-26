# 原生驗收 B 與移除後的核心檢查

只驗啟動保護、設定往返、版本來源與相關回歸。測試資料均由程式合成，模型使用固定回覆。未使用個人書庫、登入資訊、模型服務或舊桌面程式。七組舊設定的初譯都是 Qwen4，依原生版的角色限制，七組均應明示拒絕。另有七組獨立的相容 Chat 正例，兩者分開記錄。

## 重現方式

在同一份來源的根目錄使用 Windows、.NET 10 SDK、已裝妥核心相依的 Python。先啟用驗收環境，或直接設定兩個執行檔的絕對路徑。`$Previous` 指可信任的前版合成測試來源目錄，內含 `core`、`tests` 與 `requirements.lock.txt`。升版測試只複製前版核心、鎖檔及四個合成案例輔助檔 `test_book_pipeline.py`、`test_model_roles.py`、`test_core.py`、`understanding_fixture.py`。`$Out` 必須是新的驗收目錄。需要 Windows 允許建立私人桌面與硬連結，任一受阻即失敗。

```powershell
# 先把 $Lab 設為既有驗收目錄，$Previous 指向含 tests 的受信任前版來源
$Python = (Get-Command python.exe -CommandType Application).Source
$Dotnet = (Get-Command dotnet.exe -CommandType Application).Source
$Out = Join-Path $Lab ([guid]::NewGuid().ToString('N'))
$Tests = if (Test-Path -LiteralPath '.\core\server.py') { '.\tests' } else { '.\demo\tests' }
$Check = Join-Path $Tests 'run_native_checks.py'
& $Python -B -X utf8 $Check --dotnet $Dotnet --previous $Previous --work $Out
if ($LASTEXITCODE -ne 0) { throw "驗收失敗，請查閱 $Out" }
Get-Content -LiteralPath (Join-Path $Out 'report.json') -Encoding utf8
```

G1 從合併版來源執行同一支命令，改用新的輸出目錄，追加 `--integrated --assembly <發行目錄>\譯本工房.dll`。會核對旁邊 `engine` 的純核心識別，載入實際發行組件，再要求 `test_desktop_drafts` 通過。缺少該測試、檔案或識別不符即停止。單獨驗 B 時從副本建置 `0.0.0-native-check`。A 的畫面、C 的安裝以及 G1 的四條任務另驗。

執行器只複製核心、測試所需 Python 與合成樣本、原生來源和測試。PATH 只含 Windows、System32 和 SDK，檢查找不到 Node、npm、npx、Electron 與 esbuild。執行前後檢查來源目錄，拒絕 JS、套件清單與執行檔。所有命令、識別與目前步驟在 `report.json`，各檔案的 `.log` 保留原始結果。必須全部結束且 `passed=true`。不得把未執行、錯誤、失敗或略過當作通過。

## D 定向檢查

從不含舊桌面的來源根目錄執行。沿用上方的 `$Python`、`$Lab` 和 `$Previous`，將 `$Tests` 設為這份來源的 `tests` 目錄。用未包含 Node 工具的 PATH 與全新合成書庫，三支工具只用固定回覆。

```powershell
$Out = Join-Path $Lab ([guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $Out -ErrorAction Stop | Out-Null
$OldData = $env:EPUB_DATA_DIR
$OldPath = $env:PATH
Push-Location -LiteralPath $Tests
try {
    $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
    $env:EPUB_DATA_DIR = Join-Path $Out 'test-library'
    & $Python -B -X utf8 -m unittest -v test_build_identity test_core_startup test_profile_roundtrip
    if ($LASTEXITCODE -ne 0) { throw '核心測試失敗' }
    & $Python -B -X utf8 check_acceptance.py
    if ($LASTEXITCODE -ne 0) { throw '交付測試失敗' }
    & $Python -B -X utf8 reuse_acceptance.py
    if ($LASTEXITCODE -ne 0) { throw '沿用測試失敗' }
    & $Python -B -X utf8 reuse_upgrade.py $Previous
    if ($LASTEXITCODE -ne 0) { throw '升版測試失敗' }
} finally {
    Pop-Location
    $env:PATH = $OldPath
    $env:EPUB_DATA_DIR = $OldData
}
```

預期識別 7、啟動 3、設定 5 案均通過，略過 0。預設識別、`--core-only`、`--export-core` 後重讀要完全相同，僅含核心元件。原生宿主另傳自己的版本，不能要求與核心版號一致。缺少草稿模組時預設命令須拒絕輸出。完整執行器還會在獨立副本驗 `server.py` 語法損壞時，核心與三支交付工具都以非零結束。

## 相依性對照與必要斷言

| G0 舊案 | 原生案例 | 預期與重開檢查 |
|---|---|---|
| `test_portable_and_legacy_cannot_take_each_others_library` | `test_core_startup.Startup.test_portable_and_desktop_cannot_take_each_others_library`、`native_profiles.start_hosts` | 獨立核心和原生入口雙向互斥。第二入口收到 `library_busy`，無權限讀取遭拒。父端管線消失後可重開，執行識別更換，僅中段已存、兩個缺段及原回執均保留。另由編譯版 `CoreHost` 啟兩個實例，第一個宿主未執行釋放程序直接退出 75，重開後原回執與局部稿仍在，正常關閉。 |
| `test_refused_boot_does_not_migrate_recover_or_clean_imports` | 同名原生測試 | 舊桌面宿主、API、書庫版或桌面版格式不符時先拒絕。符合版本但書庫占用時回 `library_busy`。不得升庫、暫停進行中工作、備份或清除待匯入檔。合法重開後才由 8 升 9、暫停工作、清理匯入，第二次重開仍只有一份備份。 |
| `test_newer_library_refuses_recovery_and_releases_ownership` | 同名原生測試 | 未支援的新書庫版須回 `incompatible_api`。資料庫 SHA-256、執行中狀態與版號相同，不增備份，可重取鎖。 |
| `test_actual_ui_profiles_through_save_worker_and_receipt` | `native_profiles.py`、`desktop-wpf/tests/native-profiles`、`test_profile_roundtrip` | 編譯版 `ModelSettings.Edit` 開啟真正的設定對話框，按鈕觸發正式儲存。另一程序重開讀取控制項及 `Profiles()`。原始角色、支援選項、完整請求和回執分開核對，詳見下表。 |

舊版桌面與核心同版、介面資源雜湊及瀏覽器 localStorage 讀寫只供封存對照。原生入口驗 API、書庫、核心建置、桌面版本與工作階段，設定儲存在合成書庫的 `wpf-models.json`。G0 原環境 4/4，移除舊前端後 1 通過、2 失敗、1 略過，均不計入 B。D 移出兩支舊版專屬對照入口，保留啟動、歷史設定及編譯版往返測試。

## 七組舊設定及獨立正例

固定資料在 `fixtures/legacy_profiles.json`。由 `test_profile_roundtrip.historical_profiles()` 還原七組原設定。下列連接埠均使用 `http://127.0.0.1:<port>/v1`。長篇理解與審核保留 `custom-long`、11434、相容 Chat、結構化 JSON。參考譯本提取保留 `qwen4-mtp:128k`、11441 及 Basalt 結構化 JSON。

| 序 | 舊初譯來源 | 埠 | 格式 | 轉繁 | WPF 載入舊初譯 | 獨立正例與回執 |
|---|---|---:|---|---|---|---|
| 1 | 無標籤舊設定 | 11441 | legacy | glyphs | 拒絕，保留原檔 | fixture-chat-1，1 筆 |
| 2 | 無標籤舊設定 | 11441 | plain | glyphs | 拒絕，保留原檔 | fixture-chat-2，1 筆 |
| 3 | 無標籤舊設定 | 11441 | structured | glyphs | 拒絕，保留原檔 | fixture-chat-3，1 筆 |
| 4 | Basalt 預設切格式 | 11441 | plain | taiwan_phrases | 拒絕，保留原檔 | fixture-chat-4，1 筆 |
| 5 | Basalt 預設切格式 | 11441 | structured | taiwan_phrases | 拒絕，保留原檔 | fixture-chat-5，1 筆 |
| 6 | Basalt 預設切格式 | 11441 | legacy | taiwan_phrases | 拒絕，保留原檔 | fixture-chat-6，1 筆 |
| 7 | Basalt 自訂端點 | 17401 | plain | taiwan_phrases | 拒絕，保留原檔 | fixture-chat-7，1 筆 |

- 舊初譯均為 `qwen4-mtp:128k`。首次載入即提示「Qwen4 僅供參考譯本提取」，保留原檔並提示重選或還原。直接按儲存、只換成空白 API 設定、重新輸入受限 ID 後切換角色再儲存，均須遭拒。正式預覽顯示未選模型，其他三角色不變。重開後逐案核對檔案、資料庫雜湊與原設定，工作、請求和派送均為零。這是將不相容設定放入隔離測試檔的拒絕案例，未自動搬移瀏覽器資料。
- 另以兩份獨立副本驗使用者明確更正及還原此角色預設。重開後分別讀回 `fixture-chat-1` 與 Sakura，其他三角色不變。
- 正例以空目錄開始，由 WPF 選用合成模型。使用者切換回應格式後，測試輸入仍在記憶體，重開後已清除。正式預覽列出實選模型與目的地。只有第二個 WPF 程序重開讀回的設定能傳給核心。逐案核對 URL、協定、模型、純文字指令、JSON 格式約束、唯一派送、回執與重開所選譯稿。
- 核心相容性另以七組歷史快照驗證 Basalt 路由與固定回覆，核對受管服務僅啟停一次、自訂端點不接管、傳送思考關閉、服務未回報時標為未知。另測原有無標籤快照續跑不改寫、自訂端點失敗不改送。這些歷史測試不能取代 WPF 正例。

## 必要集合與分支結果

完整名稱與命令見 `run_native_checks.py` 的 `BASE`、`MIGRATION` 及 `suite` 呼叫。以下為 B 分支驗收，後續合併版須另留結果。

| 證據 | 範圍及結果 |
|---|---|
| `B01/baseline.log` | 36/36。原 35 案涵蓋識別、原生契約、草稿、沿用完整性、局部稿與快照。新增損壞或缺少必要模組、空白伺服器、設定 JSON 無效時停止識別及匯出。 |
| `B01/migration.log` | 21/21。啟動 3、設定往返 5、持久化 3、角色與路由 3、Windows 互斥 3、實際中止 1、暫停及未知派送 3。 |
| `B01/handoff.log` | 13/13。含硬連結、備份、相容性、書庫占用、未知派送與回執交接。 |
| `B01/check_acceptance.log` | 9 組交付與 2 組路由。需命中指定選稿，末兩步均為驗證。 |
| `B01/reuse_acceptance.log` | 4 組完整檢查及保護稿重複請求均為 0。百段中第 51 段遭退回，重跑只補此段理解、審核與複查，第三次 0 次。 |
| `B01/reuse_upgrade.log` | 前版純核心 `759362754201` 初譯 3 段，首查後暫停。現版 `022b53ba772d` 不重送初譯，只補第 2、3 段首查及三段複查，重開續跑後再執行 0 次，三段選稿不變。 |
| `B01/bad-*.log` | 在獨立副本刻意寫入無效的 `server.py`。核心識別及三支工具均以語法錯誤非零退出。無損副本不含 package.json，三工具均回報正確的核心版號及建置識別。 |
| `B02/profiles.log`、`B02/roles.log` | 首次載入拒絕保護補強後複驗。拒絕 7/7，獨立正例 7/7，明確更正與還原 2/2。重驗編譯版宿主異常退出與 11 項既有角色測試，不重複累計。 |

B01、B02 均用 `0.0.0-native-check`、核心 0.42.8、API 1、書庫 9。兩次桌面識別依序為 `91ed96dc81a6` 與 `f14f10b066bc`，核心識別相同。B02 只改設定載入、選擇及其測試，其他斷言沿用 B01。必要單測合計 70 項，失敗、錯誤、略過均為 0。七組拒絕案例無派送，獨立正例固定回覆 7 次。核心歷史快照及三支離線驗收的模擬請求另計。實際模型呼叫 0 次。
