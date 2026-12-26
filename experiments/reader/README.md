# 閱讀器 R01～R05 與 R06 單章試閱｜邊讀邊改

**最新進度**　[原生整合候選版 0.46.0-rc.7](https://github.com/KamiTing/epub-translation/tree/564aa67ab934bd78b22cb3b1d8dbaf9d53a710f5/desktop-wpf)可從書庫及工作區直接改稿。[整合驗收](../../docs/evaluations/2026-12-26-native-only/rc7.md) · [獨立試讀器](https://github.com/KamiTing/epub-translation/tree/564aa67ab934bd78b22cb3b1d8dbaf9d53a710f5/experiments/reader)。此處保留先前版本，正式入口未切換。

2026-12-26 · [施工追蹤](../../施工追蹤.md) · [總設計](../../docs/plans/README.md) 第 1.4、2.5、8.5、10.5 節

**R05 已通過隔離驗收，R06 已能匯出單章試閱本、備份及還原。** 原生 WPF 試讀器第一次開啟會替自寫的《霧港來信》建立獨立存檔。正式桌面 0.45.1、核心 0.42.8 及正式書庫維持原狀。試讀器沒有連接翻譯服務。

## R05　從第一章試用選取工具

選好字就能直接打字，停一下才會出現工具。也能按右鍵或 Shift＋F10 叫出工具。查原文用 F8，複製用 Ctrl＋C，Esc 收起卡片。

![選文保留在原處，工具列出現在下一行。](r05-selection.png)

### 重譯時繼續閱讀

1. 框選「老人舉起提燈。」含句號，按「重譯」或 Alt＋R。卡片會列出選文、日文、使用的上下文和服務。只有範例中能同時對上原文與譯文的幾處選文有固定回覆。另一個可試的句子是「風停了。」取消或改選不會建立請求。
2. 按「取得試讀建議」或在卡片開啟時按 Alt＋Enter。可以往下讀、選別句、繼續改稿或從右下角取消。固定回覆延遲抵達，不移動選取、不改稿。關閉重開後可從「⋯ → 修訂與候選」找回。
3. 按右下角的提示比較。舊字用金色，新字用綠色。按「回到閱讀」回到剛才讀的位置，也能採用、略過或在原句手改。若原句或借用的上下文已被改寫，只能比較，不能覆蓋新稿。無關的前文增刪可依原選文重新定位。

![先看重譯的選文、日文與本機固定回覆說明。](r05-scope.png)

![讀者主動選擇比較後才會定位原句。](r05-compare.png)

### 只改這裡，或逐處選擇

選第一句提燈的「老人」，按「稱呼與術語」或 Alt＋T，輸入「老船長」。預設只改這裡。若剛才採用過建議，可先復原再試。

按「查看本章其他位置」後會看到三處「老人」。只有當前位置預先勾選。「老人一看就笑了。」是定案句，不能勾選。勾選「老人沒有回答。」再按「核對勾選的修改」，會列出兩處改動、一處保留。確認才整批寫入。**本章以外、系列規則和後續翻譯都不變。**

![兩處會改，一處因定案保留。](r05-terms.png)

立即按 Ctrl＋Z 可整批復原。例如第 1 版批次改名後又手改了別句，從「⋯ → 修改紀錄 → 查看第 1 版的稱呼修改」核對仍可撤回的地方和保留理由。已改過的稱呼或後來新增的同字都不會被反向取代。

![讀者另外改過其中一處，這次只能撤回剩下的一處。](r05-withdraw.png)

[人物判定](reader_term_identity.py)只讀來源副本的人工逐處紀錄。在同一份核對紀錄能辨認不同人物時會排除同名的另一人。原段、選稿、位置、表記或譯名無法唯一對應時，保留身分未確認。《霧港來信》沒有預填人物，另用自寫的同名案例驗證。

## R06　單章試閱與副本還原

按「⋯ → 匯出本章試閱 EPUB」，核對章名、版次和段數。預設單語，按「改為雙語對照」可預覽兩側段數。按下另存才寫入副本的 editions 目錄，每次都保留舊檔。若還有暫存、現稿已變或原書資源無法核對，先處理原因再預覽。

![範例章把兩句合段，雙語預覽列出 45 段原文和 44 段現稿。](r06-export.png)

- [單章輸出](reader_publication.py)依現稿分段，三段原文對兩段譯文時整組各列一次。[資源及錨點](reader_publication_resources.py)已驗同一張 PNG 在三處出現時的位置和檔案內容，另驗注音、單段註腳與章內連結。跨章、重複錨點、外部網址或不支援的資源會阻擋匯出。只匯入少數章節時不會暗中複製整本原書，缺少必要資源時無法輸出。
- [舊庫與備份](reader_backup.py)僅供已關閉的隔離副本使用。舊工作稿只搬移能精確核對的書籤和續讀位置。備份及還原保留工作紀錄、暫存、原書資源和試閱成品，還原到新目錄，不覆蓋舊稿。
- 目前仍須驗證正式整書出版、舊程式寫入與匯出限制、真人操作和自然初讀。舊程式仍能另行開啟原舊庫，請勿把試讀本當成正式庫的替代品。

### 這批怎麼驗

原生 WPF 驗收在隔離副本操作[重譯](../../desktop-wpf/tests/reader-session/SuggestionCheck.cs)、[稱呼](../../desktop-wpf/tests/reader-session/TermsCheck.cs)、[批次撤回](../../desktop-wpf/tests/reader-session/WithdrawalCheck.cs)和[出版](../../desktop-wpf/tests/reader-session/PublicationCheck.cs)的實際控制項。既有存檔與定案操作也驗過修改後的共用入口。用固定回覆測等待、取消、重開和過期，不推論模型速度、譯文品質或真人操作負擔。

核心驗收涵蓋[候選與範圍](test_reader_tools.py)、[同名與別名](test_reader_term_identity.py)、[指定批次撤回](test_reader_term_undo.py)、[單雙語試閱](test_reader_publication.py)和[副本還原](test_reader_backup.py)。截圖均為合成資料。

## R04　改稿時，哪些判定仍然有效

在「霧裡的燈」這一章就能試用。一般段落仍然可以直接刪除換行、按 Enter 拆段或選字打字，停筆後自動存入副本。

1. 找到「老人一看就笑了。」這句已有人工定案。選取「老人」直接輸入「老船長」，視窗下方會保留輸入的第一個字。可以放棄，或按「另存修訂草稿」。現稿仍然是「老人」。
2. 關閉重開，按右上角「⋯」→「修訂與候選」→「定案修訂」。核對兩個版本的句子和正文反白處，按「採用修訂，替換原定案」才會寫入。舊的人工決定留在舊版。按「復原」會取回原文對應、舊稿及原決定。
3. 「⋯」→「審核與沿用」會列出有回執的判定與需要核對的內容。試著刪掉「我攤開地圖，上頭只有一片海。」整句，再打開「可能缺譯」查看相關日文與刪除內容。保留疑點、選取承接語意的譯文後註記合譯，或附理由確認刻意刪節。註記也可以復原。

![試讀版重開後定位第二個「老人」，左欄顯示前後兩句的差異。](r04-compare.png)

### 沿用與寫回規則

| 操作 | 副本採取的處理 |
|---|---|
| 只拆段或合段 | 保留初稿、純原文理解和文字判定。單獨檢查有明確段界依賴的紀錄。 |
| 改字，或換掉讀過的上下文 | 有句級回執才縮到句級，舊回執只到區塊就標該區塊待核對。跨章只比對實際引用過的譯文單元及來源對照。引用章未匯入、對應不明或仍有暫存時保留待核對。 |
| 成組改寫或刪除完整句段 | 保存整組來源或缺口，避免把未核實的合譯算成逐句通過。註記合譯後若承接文字再變，重新顯示可能缺譯。 |
| 手改、人工保留或定案 | 保護人工修改和刪除位置。既有鎖定、保留、駁回、局部稿及工作區暫存不能被候選取代。定案修訂另存，若版次不同，保留草稿供比較。 |
| 選用工作區備選稿 | 先比對匯入紀錄。只開放單元與一個原段能精確對應且仍是完整原選稿的情況。格式標記、局部殘稿或多段對應先擋下。 |
| 模型回覆晚到 | 核對請求的目標、原文、實際讀過的上下文、規則和人工保護。無關移位可以重新定位，依據已變只留候選。同一回覆重到不重複寫入。 |
| 批次套用稱呼 | 只檢查本章核准規則與逐處授權，排除不同稱謂、人工例外及受保護位置。另行確認後整批提交，中途出錯不留部分修改，一次復原整批。 |

[判定與缺口](reader_impact.py)從已關閉的副本核對可沿用的舊紀錄，保留人工定案、機器裁決與審核或複查的區別。未確認、待採用及缺少可靠回執的項目不算通過。純原文理解和細粒度依賴用固定回執驗證，不從舊稿猜測。[候選範圍](reader_proposals.py)、[定案修訂](reader_revisions.py)和[續接判定](reader_workflow.py)共用[版本交易](reader_history.py)。每次讀取續接清單都依現稿重核，重開後不會自行派送工作。

### R04 並行驗收的原文查詢

選取文字，稍停後按「查原文」，也可按右鍵或 F8。直接打字會收起工具。展開前後文、收起或按 Esc，保留閱讀位置與選取。跨段只知道整組對應時會明示「整組」。改選、輸入或換版後，晚到的查詢不能蓋回舊卡片。

![橫排跨段選文。原文卡片展開前後文，兩行譯文仍可見。](r05-lookup.png)

[原文查詢](reader_lookup.py)與[選取工具](../../desktop-wpf/tests/reader-session/Lookup.cs)只讀本機。這一批先驗原文對照，重譯與稱呼的驗收結果見頁首。

### 本批驗收紀錄

- [R04 原生視窗](../../desktop-wpf/tests/reader-session/ReviewCheck.cs)由程式在背景操作打包後的 WPF 控制項。第 1、2 版拆合定案段，另存與重開後仍是第 2 版。第 3 版採用修訂，第 4 版復原定案。再選用備選稿、復原、刪句、註記刪節，最後逐步復原到第 10 版，文字與原先相同。
- [R05 原生視窗](../../desktop-wpf/tests/reader-session/LookupCheck.cs)核對橫排、直排、反向跨段、開合卡片、選後輸入、換選和舊版拒收。實機輸入法與真人自然閱讀本批未重測。
- 分工驗證 [18 項沿用與缺口](test_reader_impact.py)、[12 項候選與例外](test_reader_proposals.py)、[6 項原文查詢](test_reader_lookup.py)。整合驗證 [6 項存檔流程](test_reader_workflow.py)、[人工保留](test_reader_document.py)及 [13 項舊存檔操作](test_reader_history.py)。包含撤銷授權、晚到與重複回覆、跨章復原和批次寫入中途失敗。沒有未經確認的覆寫。共用的桌面專案編譯成功，零警告、零錯誤。

---

## R03　關閉後還找得到剛才改的那一句嗎

試讀器每次載入整章，改字只重排受影響的段落。原先 40 段的取頁限制已從試讀入口移除，未實作按捲動分批載入。下列為 R03 當期紀錄。

打開「霧港來信・工作稿」，拖選文字就能打字或貼上。在「霧的另一頭」前按 Enter 可拆回原來的兩段，按 Backspace 又能接起來。連打會合成一次修改，換段和貼上各算一次。無須換頁、按 F2 或找儲存鍵。

移到上緣叫出工具列。從「目錄」切章或回書籤，Ctrl＋F 找本章譯文，「工作區」看原譯對照。點對照項目可回到那句。用 Ctrl＋Z、Ctrl＋Y 復原與重做。重新開啟後從「⋯ → 修改紀錄」讀取舊版，再選「還原為第幾版」。還原本身也可以復原。

「⋯ → 匯出本章試閱 EPUB」會在試讀副本的 editions 資料夾建立新的單語檔案。標題及導覽保留版號。已匯出的檔案不會跟著後續修改變動。缺稿、局部稿、圖片、連結、註腳和無法核對的標記會停止試閱輸出。圖位在這個原型中是受保護的菱形佔位。完整圖文、單雙語正式出版與舊成品回查另由 R06 驗收。

![R03 實際視窗。左欄同一組日文對應兩個修改後的譯文段，右欄仍可原地輸入。](r03-workspace.png)

### 監督驗收紀錄

2026-12-21，使用打包後的 [WPF 試讀器](../../desktop-wpf/tests/reader-session/SessionWindow.xaml)、[原生視窗驗收](../../desktop-wpf/tests/reader-session/SessionCheck.cs) 和隔離資料庫。自寫日文與繁中試讀本共兩章，首次啟動走既有 EPUB 匯入、選稿及舊合併。第一章原有 45 段，畫面為 44 段。用第 40、41 原段測跨翻譯區塊的改寫，章內另有重複句。視窗使用實際控制項、按鈕事件和本機核心，以程式操作。未要求真人再做 R01 的選字測試，未派送模型或記入 P5e-3。

| 檢查 | 觀察結果 |
|---|---|
| 跨段改字與貼上 | 從後往前選取，直接輸入。Ctrl＋Z 一次復原原文與選取方向。重做後再復原，改貼同時帶換段和段內換行的文字，仍可整筆復原及重做。選取外文字不變。 |
| 四種讀取結果 | 第 7 版的正文、工作區全部段落和解開 EPUB 讀回的文字相同。搜尋忽略換行，點回正文保留換段、段內換行和正確選取位置。兩個新段都可回查兩個原段。 |
| 接縫與續讀 | 舊合併接縫按 Enter 拆回。新增書籤，再到章首連打兩字，書籤位移兩字。換章、返回、重新開啟後選取方向、游標、閱讀位置及書籤相符。 |
| 復原順序 | 首章共 12 次版本變動，先後開啟三次。從第 9 版還原第 7 版，產生第 10 版。復原後回到還原前的內容。關閉前的最後輸入及第二章修改均保留，先前的試閱不變。 |
| 中斷與遺失回覆 | 模擬第一次寫入失敗，現稿未變，輸入仍在視窗，禁止發行及遺失輸入的關閉。從磁碟重新開啟可查看暫存，未主動重送。明確接回後模擬提交成功卻斷線，反覆查結果未增加寫入，恢復連線後只得到一版。另在 SQLite 交易途中模擬錯誤，無殘缺提交。沒有實機斷電。 |
| 長章與保護 | [原生控制項測試](../../desktop-wpf/tests/reader/DocumentCheck.cs)以 4,096 段連改 100 字，保留其餘首尾行物件。320 次橫直排異動的局部排版與完整重排相符。仍需配置新字串與調整後方座標，這項檢查不表示全程耗時固定。 |

**驗收中發現並修正**　清空整章再輸入曾遺失原譯對照，現在保留整組來源。匯入稿首段或末段清空再輸入曾多帶鄰段，已辨識舊段界。書籤落在被取代字內時重做曾多跳一格，已補雙向定位。讀取畫面時正文和書籤可能來自兩個版本，現由單一讀取交易取得。另一個視窗若又延長暫存，舊畫面無法將它刪掉。暫存也須核對原選文才能重建。

### 實作與邊界

- [輸入佇列](../../desktop-wpf/tests/reader-session/EditQueue.cs)只接收完成的輸入，暫存時以同一操作編號延長連打內容。停筆 550 毫秒、移動游標或開始另一個操作時收束。每組最多 100 筆。換章、讀取衍生結果及關閉前等待前面的修改確認。
- [工作階段](reader_session.py)透過本機標準輸入輸出呼叫 Python，核對書籍、章節、版本和原選文。第一次載入從已關閉的來源副本建立獨立現稿，之後只開啟試讀存檔。不同應用程式不可同時占用同一份試讀本。
- [存檔核心](reader_history.py)在獨立 SQLite 保存來源、回執、修改順序、位置和書籤。每次保存連同文字、結構、對照、保護和版本一起提交。以操作紀錄搭配每 32 次編輯的快照重建，中途復原、重做和還原以版本指向保留舊分支。原稿不隨手改重寫。僅沿用來源保護，存檔不代表模型已核對或人已定案。
- [同版讀取](reader_output.py)供試讀器內的工作區對照、本章搜尋、單章試閱共用。正式翻譯工作區尚未切換。輸入未確認時不可把舊版當成現稿匯出。儲存失敗可重試或另存文字，結果未知只查原回執。磁碟無法寫入或程式在暫存落盤前中斷時，不能保證找回尚在記憶體的最後輸入。
- 分批通過 [13 項儲存與保護案例](test_reader_history.py)及 [12 項輸出與定位案例](test_reader_output.py)。實測範圍止於隔離副本和自寫範例。未以自動化結果代替真人流暢度或正式版相容性驗收。

## 重建目前的 R05 試讀器

Windows x64，使用既有 .NET 10 SDK、Windows Desktop Runtime 和已具備工房核心相依套件的 Python。指定全新輸出目錄。建置只複製原始碼、相依版本清單和本機 Python 位置，試讀器仍需該環境。勿將本機建置目錄或試讀資料加入版本控制。

~~~powershell
$trial = Join-Path $env:TEMP ('Reader-R05-' + [guid]::NewGuid().ToString('N'))
& .\desktop-wpf\tests\reader-session\build.ps1 -Output $trial -Python (Get-Command python.exe).Source
$exe = Join-Path $trial '霧港來信・工作稿.exe'
& $exe
~~~

一般啟動使用程式目錄下的 workspace。需要重現上述視窗驗收時，用另一個不存在的目錄，成功回傳 0。只在相關路徑更動時執行對應檢查。

~~~powershell
$out = Join-Path $trial 'check'
$p = Start-Process -FilePath $exe -ArgumentList @('--check', ('"' + $out + '"')) -WindowStyle Hidden -PassThru -Wait
if ($p.ExitCode -ne 0) { throw '存檔或查原文驗收失敗' }
$review = Join-Path $trial 'check-review'
$p = Start-Process -FilePath $exe -ArgumentList @('--check-review', ('"' + $review + '"')) -WindowStyle Hidden -PassThru -Wait
if ($p.ExitCode -ne 0) { throw '定案或沿用驗收失敗' }
# 依更動的功能選擇 suggestions、terms、withdrawal 或 publication
$feature = 'suggestions'
$case = Join-Path $trial ('check-' + $feature)
$p = Start-Process -FilePath $exe -ArgumentList @("--check-$feature", ('"' + $case + '"')) -WindowStyle Hidden -PassThru -Wait
if ($p.ExitCode -ne 0) { throw '選取工具或出版驗收失敗' }
python -B experiments/reader/test_reader_workflow.py -v
python -B experiments/reader/test_reader_impact.py -v
python -B experiments/reader/test_reader_proposals.py -v
python -B experiments/reader/test_reader_lookup.py -v
python -B experiments/reader/test_reader_history.py -v
python -B experiments/reader/test_reader_output.py -v
~~~

開發時可從**已關閉且完整的隔離書庫副本**準備指定章節。給定來源資料夾、書籍識別和不存在的目的地，章節索引從零開始。準備完成後只開啟新副本。請勿指定正式書庫。

~~~powershell
python -B experiments/reader/reader_session.py $newProject --copy $closedCopy --book $bookId --chapters 0 1
& $exe --project $newProject
~~~

要連同舊工作的書籤與續讀位置一起準備，改用以下命令。每一步的目的目錄都必須尚未存在，父目錄須已存在。先關閉使用該副本的程式。也可省略第一行，將既有試讀本路徑指定給 $trialBook 後直接備份。

~~~powershell
python -B experiments/reader/reader_backup.py prepare $closedCopy $trialBook --book $bookId
python -B experiments/reader/reader_backup.py backup $trialBook $snapshot
python -B experiments/reader/reader_backup.py restore $snapshot $restored
& $exe --project $restored
~~~

---

## R01、R02　第一批驗收紀錄

以下說明早期不保存修改的短文版。R01 使用 WPF 正文控制項，R02 以唯讀方式建立現稿。第一批把同一組編輯操作交給兩邊核對。

### 讀者能否在原句直接修改

試用程式開啟自寫短文《霧港來信》。在「霧的另一頭」前退一格，應能直接接在「老人舉起提燈。」後面。反白後可直接打字。Enter 換段，Shift＋Enter 段內換行，Ctrl＋Z 復原，Ctrl＋Y 重做。切換橫直排、調整字級時維持選取。

**只在這個視窗試用。** 一般開啟不記錄使用者輸入，不讀書庫，不派送模型。關閉後還原樣稿。以下是編譯版使用自寫樣稿的 WPF 畫面。

| 橫排 | 直排放大後選取原句 |
|---|---|
| ![橫排短文](horizontal.png) | ![直排選取](vertical.png) |

### 驗收證據

| 問題 | 驗收方式與結果 |
|---|---|
| 點到的字會不會跑掉 | 用 WPF 文字範圍取得「霧」的畫面座標，與點擊位置換算、插入點來回核對。橫排 23、直排 25 均對到同一字。真實視窗另驗退格合段與一般字元輸入。 |
| 大字直排會不會裁到輸入法 | 144 DPI，740 × 540 DIP 視窗，橫直排各用 24、36 字級，量首字、次段首字、段尾。首次直排 36 有兩點上緣被裁掉。改為只縮小原生組字緩衝的字級後，12 個位置全部有焦點、未裁切，插入矩形左下角對齊正文游標。 |
| 讀、複製、取消會不會改稿 | 開啟時空白鍵捲頁。複製用記憶體接收器代替系統剪貼簿。模擬組字時 Enter 和 Esc 不先交給閱讀器，取消後保留原字、反向選取和游標，以上皆為零筆修改。完成選字只送一筆，可一次復原。 |
| 真人體驗 | 試用者回報基本操作正常。隔離桌面沒有啟用微軟注音，實際候選清單的逐點位置、真人每項操作耗時及誤觸次數未量測。這次不計入 P5e-3 自然初讀。 |
| 正式流程會不會意外變成可寫 | 試作由 `SetEditableText` 明確啟用，原 `SetPage` 會卸下編輯狀態，回到唯讀。正式桌面及試用專案 Release 建置均通過，未替換已安裝程式。 |

### 同一筆操作能否查回原文

[試用程式](../../desktop-wpf/tests/reader/TrialCheck.cs)從 WPF 的編輯事件輸出自寫樣稿的測試紀錄。[核對程式](verify_handoff.py)逐筆重播到[譯文文件](reader_document.py)。下表共 13 筆，文字、游標、閱讀位置、復原範圍與對應皆通過。

| 情境 | 操作 | 核對結果 |
|---|---:|---|
| 《霧港來信》 | 6 | 退格、復原、向後刪除、拆段、段內換行、復原。只改排版，接縫兩側仍能分別查回第 3、4 原段。 |
| 甲乙／丙丁／戊己 | 3 | 反向選取「乙」到「戊」後貼上兩行，只得到「甲新句／下句己」。甲、己仍分別對回原段，兩個新句都對回同一組三段。一次復原恢復原對應，可重做。 |
| 42 段重複文字 | 1 | 跨第 40、41 段，含補充平面字及組合字。只改那兩段，沒有跳到前方同字句。此處測整份文字的座標，跨頁即時延伸載入留給 R03。 |
| 編輯後形成新字素 | 3 | 在字尾加組合記號、用零寬連接符把兩個圖符合成一字、復原。初版核心拒絕接縫，修正後游標靠完整字素右側，逆操作與 WPF 一致。 |

另有 [20 項核心案例](test_reader_document.py)分批通過。含自建 EPUB、CRLF TXT、真實書庫結構、舊合併、歷次稿件、已驗句對、首尾空段、註腳、連結、注音、插圖、局部稿和缺稿。修改鄰段長度後，人工鎖定稿仍受保護。隔離副本重讀得到同一稿件和原文位置，未建立回寫資料。

## 第一批交給 R03 的約定（歷史紀錄）

- [正文輸入](../../desktop-wpf/Reading/Layout/ReaderEditor.cs)傳遞上一版的 UTF-16 左閉右開範圍、替換內容、操作類型，另附新版游標與閱讀位置。段界是 LF，段內換行是 U+2028，自動折行不寫入。輸入法組字只作暫時顯示。
- [唯讀載入](reader_document_sqlite.py)只處理已關閉、原檔和內部書檔齊備的隔離副本。遇未結清交易日誌拒絕載入。核心把介面偏移轉成碼點，維持穩定片段和來源範圍。精度以有依據的句對或原段為限，無法細分就保留整組。
- 文字變更與排版變更分開計版。復原需還原對照與保護狀態，不能把逆向文字當成全新翻譯。無法安全保留格式物件、人工保護、局部稿及缺稿時拒絕整次修改。
- 目前是短文記憶體試作。R03 要讓編輯事件帶上持久版本、操作編號與穩定位置，再接原子儲存、查回、重開復原及單語試閱。長章載入與輸入成本須另量，不能把短文整份重排與快照直接套到全書。

## 重現方式

使用既有 Windows x64、.NET 10 SDK、Python 3.11 與專案核心相依套件。從專案根目錄建置，試用版不需要安裝服務。

```powershell
dotnet build desktop-wpf/tests/reader/ReaderTrial.csproj -c Release
$trial = (Resolve-Path -LiteralPath 'desktop-wpf/tests/reader/bin/Release/net10.0-windows/霧港來信.exe').Path
& $trial
```

只有檢查受影響的路徑時才執行對應指令。兩個驗收參數各需一個不存在的輸出目錄，僅寫入自寫測例。一般試用不會輸出檔案。

```powershell
python -B experiments/reader/test_reader_document.py -v
$out = Join-Path $env:TEMP ('ReaderTrial-' + [guid]::NewGuid().ToString('N'))
$p = Start-Process -FilePath $trial -ArgumentList @('--check', ('"' + $out + '"')) -WindowStyle Hidden -PassThru -Wait
if ($p.ExitCode -ne 0) { throw 'WPF 操作驗收失敗' }
python -B experiments/reader/verify_handoff.py (Join-Path $out 'edits.json')
$p = Start-Process -FilePath $trial -ArgumentList @('--check-input', ('"' + $out + '-input"')) -WindowStyle Hidden -PassThru -Wait
if ($p.ExitCode -ne 0) { throw '輸入行為驗收失敗' }
```
