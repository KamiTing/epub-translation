# 原生安裝與回退演練

所有演練都在一次性的本機目錄執行。使用 Windows x64、PowerShell 7、.NET 10 SDK 和 Desktop Runtime，以及已裝好核心相依套件的 Python 3.11。從原始碼根目錄執行下列命令。公開版的核心在根目錄，本機研究副本的核心在 demo 下。

## 建置及辨識

把 `$python`、`$dotnet`、`$work` 指向本機的直譯器、SDK 執行檔和獨立工作目錄。工作目錄和備份的父目錄要已存在，套件目錄必須是新位置。若專案已指定整合版號，可省略建置命令中的 -Version。

```powershell
$homeFolder = if (Test-Path -LiteralPath .\core\server.py) { (Resolve-Path .).Path } else { (Resolve-Path .\demo).Path }
$env:DOTNET_CLI_HOME = $work
$env:TEMP = $work
$env:TMP = $work
$package = Join-Path $work 'candidate'
.\desktop-wpf\build.ps1 -Python $python -DotNet $dotnet -Core $homeFolder -Output $package -Version 0.46.0-rc.7
Get-Content -Raw -LiteralPath (Join-Path $package 'native.json') | ConvertFrom-Json |
    Select-Object desktop_version,desktop_sha256,core_version,core_build_id,api_version,library_version
```

本機已有模型和 Antigravity CLI 時，可為建置命令加上 -RuntimeFrom 指向現有部署目錄。建置只引用其上層的本機推論目錄，並在找到對應檔案時複製本機 agy.exe。請保留該推論目錄。執行日誌及模型的工作目錄和核心程式分開存放。不要把本機組裝的發行包提交到儲存庫。

組件版號來自編譯後的 DLL。native.json 記下桌面與核心識別、API 1、書庫 9 以及程式檔的 SHA-256。檔名以安裝位置為準，建置目錄的譯本工房.exe 裝入後改名 Workshop.exe。清單用於核對可信的本機建置，不能代替發行者簽章。請勿執行來路不明的套件或 python.path 指定的程式。

## 安裝、修復與程式回退

下列例子僅適用於指定的隔離副本。`$target` 是包含同版 core 與「啟動譯本工房.cmd」的目錄。`$previous` 是 G0 原生 0.45.1 的獨立副本，含 installed.version、Workshop.exe、原生組件、python.path 與 engine。兩個版本都使用同一部電腦上已驗的 Python。切換前先停妥工作並關閉視窗。

```powershell
# 僅全新安裝且沒有任何 data 目錄時使用
.\desktop-wpf\install.ps1 -Package $package -Core $target -Backup (Join-Path $work 'first') -NewLibrary

# 已有書庫的安裝、更新或修復。每次都換新備份位置
.\desktop-wpf\install.ps1 -Package $package -Core $target -Backup (Join-Path $work 'before-update')
& (Join-Path $target '啟動譯本工房.cmd')

# 關閉後退回原生 0.45.1，確認最新稿件，再關閉後切回新版
.\desktop-wpf\install.ps1 -Package $previous -Core $target -Backup (Join-Path $work 'before-rollback') -Rollback
& (Join-Path $target '啟動譯本工房.cmd')
.\desktop-wpf\install.ps1 -Package $package -Core $target -Backup (Join-Path $work 'before-return')
& (Join-Path $target '啟動譯本工房.cmd')
```

- **既有資料**保留在同層 data。安裝期間書庫持續上鎖，接手核心只開啟備份副本，檢查工作設定、待接續範圍、回執、定案、素材、外鍵與資料一致性。第 8 版在備份內另存完整的 backups/pre-stage-v8。原書庫到第一次正常啟動才升版。安裝不複製預覽書庫或範例。
- **回退**限用封存的 0.45.1 和 0.42.8 核心。核對其既有組件與核心識別後，在安裝副本補入驗證工具和清單。兩次切換只替換程式，絕不能用歷史資料庫覆蓋新稿。書庫版本不相容、工作未停、派送結果未明或檢查不符時停止，不重送請求。
- **故障修復**先核對 data\library.sqlite、Python 與 .NET 環境。缺少標記、程式檔、清單或核心不符時，原啟動檔會指向 install.ps1。重跑既有書庫的安裝命令。正式程式位於 .runtime\wpf，每次換版保留舊程式於 .runtime\wpf-saved-*。重新命名失敗會嘗試復位。若整個安裝程序被終止，保留 wpf-saved-*、wpf-staging-* 和已完成備份，以新備份位置重跑修復。勿手動把暫存目錄設為正式程式，也勿使用 -NewLibrary 修復。

## 可重現驗收

`$cases` 指向 G0 合成案例目錄，含 empty、paused-8、paused-9、unknown、future 與 conflict。驗收程式將案例與前版複製到全新目錄，不在原案例或封存上執行。私有 Windows 桌面不會切換到前景。環境若禁止建立桌面或建立合成硬連結，須回到允許這兩項操作的 Windows 環境複驗。

```powershell
$pwsh = (Get-Command pwsh).Source
$run = Join-Path $work 'installation-check'
& $python -I -B -X utf8 .\desktop-wpf\tests\test_library_handoff.py -v
& $python -I -B -X utf8 .\desktop-wpf\tests\private_desktop.py -- $python -I -B -X utf8 .\desktop-wpf\tests\installation.py --pwsh $pwsh --candidate $package --cases $cases --previous $previous --output $run
Get-Content -Raw -LiteralPath (Join-Path $run 'results.json')
```

| 案例 | 必須看到的結果 |
|---|---|
| 全新、既有、修復 | 新建空庫須明確指定。空庫顯示首次匯入。已有程式另存，修復後重開原書庫。 |
| 缺標記、缺程式、版號、核心、清單、資料庫 | 原入口失敗並明示修復，沒有開啟其他版本或建立替代書庫。 |
| 占用、未確認派送、第 10 版、前版不符 | 阻止切換，當前程式與書庫檔案完全相同，未重送。 |
| 模擬改名失敗與安裝程序突然終止 | 前者自動復位。後者保留原程式與書庫，重新安裝後重開仍有暫存和副本各一。 |
| 第 8 版待升級 | 原檔留到正常啟動才升為第 9 版。用完整第 8 版備份在另一新目錄還原升版，與重開結果一致。 |
| 第 9 版暫停中 | 新版在《白塔的回信》存一筆人工稿並加「一座白塔」書籤。0.45.1 和新版都能重開並跳回該選文。新版《月光信差》續跑預覽顯示已存 3／4、待補 1、既有派送 1，從第一章初譯接續。取消預覽，實際模型派送為零。 |

核對 results.json 裡的 status、passed 與 operations。後者保留各次安裝、回退、實際視窗版本和續跑預覽。若失敗，active 和 error 記下首個中止位置。只補驗中斷與回退時，在命令最後加 `--sections interrupted rollback`，另用新目錄。這種報告只標為 `selected-passed`，須與同一建置其餘已通過的案例合併核對。不要將完整驗收資料、絕對路徑或安裝副本放入公開發行包。
