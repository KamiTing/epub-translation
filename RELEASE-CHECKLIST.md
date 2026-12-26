# 譯本工房原生交付檢查

本頁適用於原生正式版 0.46.0。[正式版驗收](docs/evaluations/2026-12-26-native-only/0.46.0.md) · [候選版結果](docs/evaluations/2026-12-26-native-only/rc7.md) · [D 基準](docs/evaluations/2026-12-26-native-only/d.md) · [G1 整合基準](docs/evaluations/2026-12-26-native-only/g1.md) · [舊版歷次檢查](https://github.com/KamiTing/epub-translation/blob/b94ee9c1586c97ebfcad5f669c066460efadb6bf/RELEASE-CHECKLIST.md)

## 交付前

- 在發行目錄外保留可還原的舊桌面、相依鎖檔、授權、程式來源及 0.45.1 原生備援。用合成資料核對選稿、人工修訂和舊成品。不得以正式書庫試驗。
- 從乾淨的 Git 工作副本建置。關閉環境中對 Node、npm、Electron 和 esbuild 的依賴。只需 [WPF 建置環境](desktop-wpf/README.md)與已安裝 [Python 鎖定版本](requirements.lock.txt)的直譯器。輸出及檢查目錄須在來源外，建置目的地須未使用。
- 保留 Python 版本識別與 WPF 版號。API、書庫版號和回退來源需與受驗版相符。先核對 G1 的輸入差異，再按[施工計畫](docs/plans/2026-12-26-native-only/README.md)決定複驗範圍。

## 建置與核對

從本儲存庫根目錄以 PowerShell 7 執行。先指定 `$Python`、`$Dotnet` 的執行檔完整路徑與新的 `$Package` 目錄。請使用本次自行建置的可信套件和同一個 Python。

```powershell
& $Python -I -B -X utf8 .\core\build_identity.py --core-only
.\desktop-wpf\build.ps1 -Python $Python -DotNet $Dotnet -Output $Package
& $Python -I -B -X utf8 .\tests\check_native_delivery.py --package $Package
```

- 檢查工具以 Git 追蹤清單及磁碟上的實際位元組核對兩份來源清單與 Python 套件授權，並掃描本機套件及驗證 `native.json`。使用此專案保存的換行格式。跨目錄建置的原生組件可能有不同摘要，受驗樣本的識別見 [NATIVE-RELEASE.json](NATIVE-RELEASE.json)。
- 僅在發行維護時，先審過待提交的檔案，將新增及移除納入 Git 索引，再用 `& $Python -I -B -X utf8 .\tests\check_native_delivery.py --write --package $Package` 更新 [路徑索引](DELIVERY-MANIFEST.json) 與 [長度及 SHA-256](SHA256-MANIFEST.json)。兩份清單不含自身、施工追蹤、docs 與 experiments。不要提交本機套件、書庫、金鑰、模型或封存檔。
- 原始碼沿用 [LICENSE](LICENSE)。[THIRD_PARTY.json](THIRD_PARTY.json) 列出執行核心所需的 16 個 Python 套件。系統提供的 .NET Desktop Runtime、Python 環境及使用者另外選用的模型或 CLI 不隨來源發送。已退出的元件授權保留在舊版封存中。

## 實際操作

閱讀器變更要在隔離副本查驗工作稿、書籤、選取範圍、確認過的譯文與舊成品。模擬寫入成功但視窗遺失回覆，確認只讀回執。未核對的閱讀器暫存會擋住該書匯出及整庫交接。切換後再啟動本機模型並重開程式，確認執行紀錄沒有改動發行檔。

1. 走[無 Node 的必要測試](tests/native-checks.md)中受變更影響的項目，核對預設核心、獨立匯出、損壞拒絕和升版續跑。不可用略過代替通過。
2. 依[安裝演練](desktop-wpf/tests/native-install.md)使用一般啟動檔。只驗回退時，於該頁的 `installation.py` 參數附加 `--sections rollback`。依序用新版寫入，0.45.1 讀回，再用新版讀回。核對同一庫的最新修訂、書籤、既有派送及回執，不以備份書庫覆蓋新稿。
3. 逐條對照日文自動、日文人工、簡中轉繁、系列跨卷的來源、案例、預期值及結果。僅在受影響或無法舉證時重跑。未通過時停在隔離候選版，保全最新資料與原安裝。
