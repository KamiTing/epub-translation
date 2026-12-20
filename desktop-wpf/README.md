# 譯本工房原生預覽

**0.43.0-preview.1 · WPF-0**　Windows x64 的首頁、書庫及書目詳情，用來找出要接手的工作稿及對應成品。0.42.0 仍是正式翻譯入口。本版不匯入、不編輯、不啟動模型，也不開啟正文。

## 試用

開啟建置目錄中的「譯本工房.exe」。右上角應顯示「範例書庫 · 唯讀預覽」。程式隨附四本合成作品，與自己的書庫分開。

1. 在首頁搜尋「星渡郵便局」，按 Enter 或「搜尋」。書庫列出第 1 卷和第 2 卷。也可以直接搜「白塔」或「狐火茶屋」。
2. 勾「只看待人工驗證」。兩卷中只剩《月光信差》。按這一列查看選稿數，再按左上的返回箭頭。回來時搜尋、篩選和鍵盤焦點都在原處。
3. 清除條件，切換「成品」。選《雪國的鐘匠》的閱讀版，從詳情就能查回來源工作稿。成品有獨立身分。選稿數按已選入的**區塊**計算，另列待人工驗證項目。

Ctrl+F 聚焦搜尋。書庫會隨輸入更新。方向鍵上下移動，Enter 開啟。Esc 先返回詳情上一層，再清除條件或回首頁。右上角可查看桌面、核心、API 及書庫版本。

## 從原始碼建置

使用 Windows x64、PowerShell 7、[.NET 10 SDK](https://dotnet.microsoft.com/en-us/download/dotnet/10.0) 及裝好核心相依套件的 Python 3.11。執行端需要 .NET 10 Desktop Runtime 和該 Python 環境。採用專案自己的空 NuGet 來源清單。建置不下載套件，不需要 Node、瀏覽器、前端建置工具或舊桌面。從儲存庫根目錄執行，輸出目的地必須尚未存在。

```powershell
.\desktop-wpf\build.ps1 -Python .\.runtime\python\Scripts\python.exe -Output .\desktop-wpf\artifacts\preview
& '.\desktop-wpf\artifacts\preview\譯本工房.exe'
```

可用 `-DotNet` 指向解壓的 SDK 執行檔，用 `-Core` 指向含 `core/build_identity.py` 及 `requirements.lock.txt` 的純核心目錄。發行目錄的 `engine` 只有 Python 核心及依賴清單，`python.path` 記這部電腦的直譯器位置。搬到其他電腦時需在目標環境重新建置。勿將發行目錄、資料庫或本機路徑上傳。

## 書庫界線

啟動時只開啟旁邊的合成書庫。驗收人員可用 `--library` 加上另一份已驗隔離副本的絕對路徑。僅接受本機固定磁碟、具有預覽標記和完整資料庫的目錄。程式不沿用環境裡的書庫路徑，拒絕 `data`、其子目錄和轉接點。**請勿在原書庫加上預覽標記。** 標記只用來預防誤開。介面唯讀，核心啟動時仍會做版本檢查、鎖定、快取或中斷復原。

- [桌面宿主](CoreHost.cs) 使用本次啟動的隨機本機連接埠和記憶體憑證，先核對 API 1、書庫 9、元件及工作階段。讀取限於書庫及系列，結束時要求停止服務，等待回覆及程序退出。[Job Object](OwnedJob.cs) 管理此次啟動的子程序。
- [書目](LibraryCatalog.cs) 讀取分頁摘要與系列卷次，在本機比對書名、系列、分卷、全半形和空白。獨立作品可按書名搜尋，核心這組端點未提供其內部分卷名稱。只命中一個系列時依書架卷序排列。待驗只篩工作稿，不篩其成品。
- [畫面狀態](LibraryViewModel.cs) 和 [WPF 介面](MainWindow.xaml) 共用結果集合。空清單、列數和待驗標示取自相同結果。視窗保留返回路徑。重開從首頁重新讀書庫，不記前一次的查詢。

## 必要驗收

```powershell
dotnet run -c Release --project .\desktop-wpf\tests\catalog\CatalogCheck.csproj
.\desktop-wpf\tests\preview.ps1 -Exe '.\desktop-wpf\artifacts\preview\譯本工房.exe'
```

第一項只測跨頁及資料契約。第二項會在 Windows 互動式桌面啟動範例程式，用 UI Automation 操作可見控制項，測試第二入口及重開。舊版與 WPF 交替啟動另用隔離副本驗收。若第二入口顯示占用提示，保留原視窗並關閉該提示。詳見[去識別驗收紀錄](VALIDATION.json)、[施工追蹤](../施工追蹤.md)及[總設計](../docs/plans/README.md)。
