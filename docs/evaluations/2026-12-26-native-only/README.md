# 譯本工房的 JavaScript 退場評估

**建議先讓新版安裝與驗收完全獨立，再撤下 Electron 備援。** 正式版已能從純 C#／WPF 與 Python 原始碼建置。眼前最影響讀者的缺口是舊書稿有暫存時，原生編輯器會要求先處理草稿，卻缺少處理入口。

評估基準為 [GitHub 0a03415](https://github.com/KamiTing/epub-translation/commit/0a034153df7f5428e97387c39aee95191efa77fb) 和本機正式桌面 0.45.1，API 1、書庫 9。原始碼與已安裝的 Python 核心同為 0.42.8，核心識別均為 `759362754201`。本次只做隔離評估，未切換入口、改動正式版或讀取個人書庫。

## 現在哪裡還用到 JavaScript

| 範圍 | 實際情形 | 建議 |
|---|---|---|
| 已安裝的正式版 | [啟動檔](../../../啟動譯本工房.cmd)找到安裝標記後開啟 Workshop.exe。[CoreHost](../../../desktop-wpf/CoreHost.cs) 直接啟動 Python，經本機 API 讀寫書庫。[建置腳本](../../../desktop-wpf/build.ps1)只匯出純核心。 | 保留現有 C#、Python、SQLite。移除 JS 無須改動翻譯流程或書庫格式。 |
| 舊安裝與回退 | 缺安裝標記時會走 Electron。[啟動Demo](https://github.com/KamiTing/epub-translation/blob/b94ee9c1586c97ebfcad5f669c066460efadb6bf/%E5%95%9F%E5%8B%95Demo.cmd) 也直接開舊版。若只有標記而主程式損壞，目前沒有自動復原。 | 新安裝明確檢查原生套件，檔案不全時提供修復說明。舊入口暫時單獨保留，直到有可用的原生回退方案。 |
| 舊桌面 | 本機 7 個 CJS、61 個 JSX、16 個 MJS，合計 84 個來源檔，未計產生的 bundle。主程序、視窗、選檔及登入多已有原生對應。 | 按操作核對仍需保留的功能，避免把整套 React 再移植一次。 |
| 測試與交付 | 本機另有 60 個 CJS、12 個 MJS 測試或輔助檔。[建置識別](../../../core/build_identity.py)遇到 package.json、desktop、ui 任一項就會按完整舊桌面核對，原生宿主另用純核心識別。 | 分離兩種交付清單。舊桌面若只刪一部分，預設識別與部分測試仍會失敗。同步調整驗收腳本、說明、雜湊與套件清單。 |

本機 Electron 目錄 357.1 MiB，node_modules 28.1 MiB，合計約 **385.2 MiB**。這是同時移走兩個目錄能省下的檔案大小，兩者原本就不在純 WPF 發行包內。效益主要是減少維護、相依套件和發行步驟。沒有證據顯示刪除備援會加速翻譯或降低已啟動的 WPF 記憶體用量。

## 暫存草稿會擋住同一區塊的訂正

在自製範例《月光信差》的第一個區塊，模擬兩次編輯使用相同的起始版本。第一次寫成暫存，第二次晚到，核心另存副本。每次透過原生宿主重新開啟書庫並讀取實際章節快照。

| 書庫狀態 | 手改 | 定案 | 資料結果 |
|---|---|---|---|
| 原選稿 | 可用 | 可用 | 有完整選稿 |
| 一份暫存、一份晚到副本 | 停用 | 停用 | 兩項原因均為 `working_copy` |
| 測試程式經 Python 核心採用暫存後重開 | 可用 | 可用 | 過期捨棄被拒絕，修訂數增加一，另一份副本原文保留 |

[快照](../../../core/desktop_snapshot.py)會保護已有暫存的單元。[原生編輯器](../../../desktop-wpf/Editor/EditorSave.cs)會顯示提示，[原生 API](../../../desktop-wpf/CoreApi.cs)未提供與舊版[草稿比較](https://github.com/KamiTing/epub-translation/blob/b94ee9c1586c97ebfcad5f669c066460efadb6bf/ui/DraftRecovery.jsx)相當的讀取及處置操作。第三列用[現有核心](../../../core/drafts.py)驗證可行性，WPF 尚未接上。沒有檢查個人書庫是否存在此情形。

[原有交接範圍](../../plans/README.md)允許略過舊介面暫存與偏好。Electron 的 localStorage 暫存可以維持原狀，但 SQLite 的 `workspace_drafts` 會直接影響目前的編輯權限。只剩 `draft_copies` 時，本例可以手改，仍應提供找回副本的方法。勿將兩者與已保存的局部譯稿 `paragraph_drafts` 一併清除。

## 建議順序與驗收

1. **補原生草稿處理。** 在「請先核對草稿」旁提供「比較草稿」，列出現稿、暫存和副本。允許保留稍後處理、採用為新人工版、只捨棄指定項。由核心核對選稿、草稿與副本版本及保護狀態，重複按下或結果不明時先查回執。驗收包含重開、晚到副本、過期操作、已定案稿不被覆蓋、零模型派送。維持原有編輯保護。
2. **拆開驗收。** 純原生測試涵蓋同書庫兩次啟動、異常退出、舊庫升版、拒絕時不復原、暫停接續及未知派送不重送。用 WPF 實際儲存的角色設定驗到核心請求與回執。Electron 與 Node 的對照測試先單獨保留。另將 check_acceptance.py、reuse_acceptance.py、reuse_upgrade.py 的版本來源從 package.json 改為核心識別。
3. **替換回退方式。** 在隔離安裝驗證無安裝標記、缺執行檔、正常安裝及原生版本間回退。前版須相容目前的核心、工作設定、回執和資料版本。驗證新版寫入後，回退仍可讀回新稿，返回新版能接續。禁止用舊資料庫覆蓋新寫入。不相容時中止並保留現況。
4. **最後移出舊桌面。** 用[四條任務](../../../施工追蹤.md)複查匯入、暫停與續跑、橫直排訂正、跨卷引用及匯出。確認備援無獨有必要操作後，封存可重建版本，再移出舊啟動器、JS 資源、npm 設定與專屬測試，更新交付清單。此評估未執行移除。

## G0 合成書庫

在工作區根目錄，使用已具備核心相依套件的 Python 執行 [g0_cases.py](g0_cases.py)。請指定一個未存在、位於書庫外的目錄。執行只建立十組合成資料與本機核對紀錄，不掃描個人書庫。

~~~powershell
$folder = Join-Path $env:TEMP ("Native-G0-" + [guid]::NewGuid().ToString("N"))
python -I -B -X utf8 docs/evaluations/2026-12-26-native-only/g0_cases.py $folder
~~~

| cases 之下的副本 | 用途與預期 |
|---|---|
| clean、conflict、copy、final | 月光信差首段。依序是可直接編輯、有暫存及副本、只留副本。final 改用雪國的鐘匠的已定案首段。暫存及副本使用相同初始版本先後寫入。 |
| partial | 三個原段只有中段存稿，訂正其他項目時不得消失。此為核心測例，書號為 example。 |
| empty、paused-8、paused-9 | 冷庫檢查、升版及續跑。兩組 paused 都有合成回執。 |
| unknown、future | 派送缺回執及較新書庫。不可當成空庫、覆蓋資料或自動重送。 |

每次取獨立副本操作。checkpoint.json 內含合成選稿、定案、回執、書籤和成品核對資料，只供本機對照。上次使用的隨機識別碼不適用新生成的書庫。另見[本輪施工的正反例](../../plans/2026-12-26-native-only/README.md)。

## 複驗與限制

在本機研究工作區根目錄執行下列命令。使用既有 Python 環境、PowerShell 7 和 .NET 10 SDK。腳本在暫存目錄建立樣本，結束後清除。

```powershell
& .\.runtime\python\Scripts\python.exe -I -B -X utf8 .\docs\evaluations\2026-12-26-native-only\verify.py
```

- [verify.py](verify.py) 在測試 PATH 排除 Node、npm、Electron 和 esbuild，使用 SDK 10.0.405 從沒有舊前端的目錄發行 WPF。發行目錄未見 JS、Node 或 Electron 檔案。[Probe.cs](Probe.cs) 使用同一份 C# 宿主、書目與 API 原始碼，三次都讀到 4 份工作稿和 1 份成品，第二個宿主均被拒絕，第一個正常關閉。
- 核心定向測試 35 項通過。交接 13 項中 12 項通過，沙箱略過硬連結案例，另在沙箱外以合成檔案單獨複驗通過。合計 48 項通過。
- **另做相依性對照**，未列入上述 48 項。執行 [test_core_startup.py](../../../tests/test_core_startup.py) 三案及 [test_profile_roundtrip.py](../../../tests/test_profile_roundtrip.py) 的實際介面設定往返一案。保留舊版資源及 Node 時 4 項通過。移除後 1 項通過、2 項失敗、1 項略過。兩個失敗案例模擬 Electron，缺舊版識別時先收到 `incompatible_api`，未進入預期的 `library_busy` 檢查。略過的案例需要 Node 產生七組舊介面設定。
- 這次未操作正式視窗、執行完整回歸或真實模型推論，亦未驗證正式安裝切換、原生降版或全量功能對等。測試使用既有 .NET、Python 環境，未打包外部模型及登入工具。
