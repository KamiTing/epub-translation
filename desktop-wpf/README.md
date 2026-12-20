# 譯本工房原生預覽

**0.43.0-preview.2 · WPF-1**　從空白書庫匯入 EPUB 或 TXT，選一段先試譯，再決定要不要繼續。Windows x64 原生介面，使用 WPF 和本機 Python 核心 0.42.1。正式入口仍保留原桌面。預覽書庫獨立保存，沒有自動同步或搬移原書庫。

## 第一次使用

1. 開啟建置目錄的「譯本工房.exe」，按「前往書庫匯入」→「匯入 EPUB 或 TXT」。選擇本機檔案及原文語言。EPUB 預設將連續段落分組，可改為保留原書區塊。TXT 要先核對編碼、試讀段落及系列名稱，確認後作為新系列第一卷匯入。相同 TXT 會指回原稿。
2. 在左側展開章、區塊和段落。中央可選「這一段、此區塊、整章、全書」。右側可收起。窄視窗可在編輯和翻譯面板間切換。切換工作模式後，核對本次範圍仍指向你要處理的段落。
3. **先驗一段簡中。** 用預設 OpenCC，按「只翻譯」→「預覽工作」。確認派送 0 次再開始。三段中的第二段完成時，選取已存 1／1、本章已存 1／3、完整選稿 0／1。用 F8 找下一個缺段，或選同一區塊補齊其餘兩段。
4. **日文初譯預設 Sakura 14B NVFP4。** 先在「模型設定」檢查本機服務。完整流程另選長篇理解／複查與審核。Codex 和 Antigravity 可用既有登入取得模型清單及思考選項。若需重新授權，僅在官方瀏覽器頁面及程式的授權碼欄完成。角色設定按儲存才生效，API 金鑰只留在本次程式記憶體。Qwen4 僅供參考譯本提取設定，不會加入翻譯或審核。
5. **核對後才派送。** 完整流程可選由我確認或交由機器處理。「每一段都確認」停用例行審核與複查。日文若只選一個區塊中的部分段落，兩種模式都只保存局部初稿。完整區塊才能進入後續模型階段。預覽分列新增、沿用、受保護範圍及長篇最低呼叫數。分批、回查與修正可能增加用量。
6. **暫停與接續。** 可主動暫停，或在人工模式指定每章初譯後暫停。等目前請求保存再離開。重開同書後按「依原設定預覽續跑」或「依原設定預覽補譯」，核對剩餘項目。續跑採原設定，僅補未完成內容。派送結果不明時先查回執，程式不會自動重送。
7. **手改已選稿。** 有完整選稿時，按 F2 或點譯文，完成中文選字後按 Ctrl＋S 或 Ctrl＋Enter。儲存會建立人工版並鎖定區塊，定案另計。未儲存就切段或關窗，可繼續編輯、儲存或放棄。Alt＋← 回書目。

這一版能確認工作範圍、存稿及接續。審核對照、知識維護和定案操作排在 WPF-2，原生閱讀和出版排在 WPF-3，多卷管理與正式切換排在 WPF-4。

## 查書與範例

首頁可依系列、卷名及作品名搜尋，分開列出工作稿和成品。Ctrl＋F 聚焦搜尋，Esc 逐層返回。右上角的書庫標籤可查看版本。使用 `--sample` 另開四本合成作品，搜尋「星渡郵便局」可找到兩卷。範例庫也可寫入，請保留原測試條件或另用隔離副本。

## 從原始碼建置

使用 Windows x64、PowerShell 7、[.NET 10 SDK](https://dotnet.microsoft.com/en-us/download/dotnet/10.0) 及裝好核心相依套件的 Python 3.11。執行端需要 .NET 10 Desktop Runtime 和該 Python 環境。採用專案自己的空 NuGet 來源清單。建置不下載套件，不需要 Node、瀏覽器、前端建置工具或舊桌面。從儲存庫根目錄執行，輸出目的地必須尚未存在。

```powershell
.\desktop-wpf\build.ps1 -Python .\.runtime\python\Scripts\python.exe -Output .\desktop-wpf\artifacts\preview
& '.\desktop-wpf\artifacts\preview\譯本工房.exe'
```

可用 `-DotNet` 指向解壓的 SDK 執行檔，用 `-Core` 指向含 `core/build_identity.py` 及 `requirements.lock.txt` 的純核心目錄。發行目錄的 `engine` 包含 Python 核心及依賴清單。建置時若找到既有 Antigravity CLI，會放在本機發行目錄。若核心上層有 `local-inference/models`，則依部署位置寫入 `engine/inference.path`。建置不複製或下載權重。`python.path` 記這部電腦的直譯器位置。搬到其他電腦時需在目標環境重新建置。勿將發行目錄、資料庫或本機路徑上傳。

## 書庫界線

預設使用建置目錄的 `library`，範例另放 `sample`。兩者都會保留寫入，更新時請使用新的發行目錄。驗收人員可用 `--library` 加上另一份已驗隔離副本的絕對路徑。僅接受本機固定磁碟、具有預覽標記和完整資料庫的目錄。程式不沿用環境裡的書庫路徑，拒絕 `data`、其子目錄和轉接點。**請勿在原書庫加上預覽標記。** 標記只用來預防誤開。核心啟動時會做版本檢查、鎖定、快取或中斷復原。

- [桌面宿主](CoreHost.cs) 使用本次啟動的隨機本機連接埠和記憶體憑證，先核對 API 1、書庫 9、元件及工作階段。[工作介面](CoreApi.cs)只開放指定操作。結束時要求停止服務，等待回覆及程序退出。[Job Object](OwnedJob.cs) 管理此次啟動的子程序。
- [書目](LibraryCatalog.cs) 讀取分頁摘要與系列卷次，在本機比對書名、系列、分卷、全半形和空白。獨立作品可按書名搜尋，核心這組端點未提供其內部分卷名稱。只命中一個系列時依書架卷序排列。待驗只篩工作稿，不篩其成品。
- [畫面狀態](LibraryViewModel.cs) 和 [WPF 介面](MainWindow.xaml) 共用結果集合。空清單、列數和待驗標示取自相同結果。視窗保留返回路徑。重開從首頁重新讀書庫，不記前一次的查詢。

## 必要驗收

在全新的驗收目錄測單段存稿、關閉重開、補譯與未存保護。只使用合成 EPUB 及本機 OpenCC。驗收資料留在指定目錄。

```powershell
.\desktop-wpf\tests\preview.ps1 -Exe '.\desktop-wpf\artifacts\preview\譯本工房.exe' -WorkflowRoot .\desktop-wpf\artifacts\check-1
```

以下兩項是 WPF-0 的書目驗收。

```powershell
dotnet run -c Release --project .\desktop-wpf\tests\catalog\CatalogCheck.csproj
.\desktop-wpf\tests\preview.ps1 -Exe '.\desktop-wpf\artifacts\preview\譯本工房.exe'
```

第一項只測跨頁及資料契約。第二項會在 Windows 互動式桌面啟動範例程式，用 UI Automation 操作可見控制項，測試第二入口及重開。舊版與 WPF 交替啟動另用隔離副本驗收。若第二入口顯示占用提示，保留原視窗並關閉該提示。詳見[去識別驗收紀錄](VALIDATION.json)、[施工追蹤](../施工追蹤.md)及[總設計](../docs/plans/README.md)。
