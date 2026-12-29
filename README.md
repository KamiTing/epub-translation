# 譯本工房 0.46.1｜Windows 原生正式版

把日文或簡體中文的 EPUB、TXT 譯為臺灣繁體中文，從同一個書庫整理系列、編修工作稿和閱讀已匯出的成品。桌面使用 WPF，核心使用 Python。建置、安裝、執行與必要驗收均不需要 JavaScript 執行環境。

**[0.46.1 正式版](docs/evaluations/2026-12-27-native/0.46.1.md)** 提供原始碼與[建置、升級及回退說明](desktop-wpf/tests/native-install.md)。既有書庫請先備份並驗證能還原，再用完整套件更新。個人書庫、譯稿、模型和本機執行環境不隨原始碼發布。

**閱讀時可以直接改稿。** 在書庫按「試讀工作稿」，或在翻譯工作區按「試讀」。切到「譯文」，點入正文或框選後直接輸入，修改會自動儲存。成品維持唯讀。[操作說明](desktop-wpf/README.md) · [整合與回退紀錄](docs/evaluations/2026-12-26-native-only/rc7.md) · [獨立試讀實驗](experiments/reader/README.md)

## 第一次使用

**從舊版原始碼更新時**，請先閱讀[原生版歷史整理與接續方式](docs/evaluations/2026-12-26-native-only/retirement.md)。舊桌面與網頁原型只保留在本機壓縮備份。已安裝的 WPF 程式與書庫可照常使用。

1. 先依[環境與建置說明](desktop-wpf/README.md)在 Windows x64 建立新目錄。需要 .NET 10 SDK、Desktop Runtime、PowerShell 7 和裝好[鎖定套件](requirements.lock.txt)的 Python 3.11。原始碼不含個人書庫、登入資訊及模型。
2. 在新目錄開啟「譯本工房.exe」。用 `--sample` 進入合成範例，或直接開啟獨立空庫。匯入書籍後進工作區，選章節及範圍，再預覽會處理的段落和資料去向。
3. 已依[安裝與回退說明](desktop-wpf/tests/native-install.md)完成獨立安裝時，才用「啟動譯本工房.cmd」。若看到書庫占用，先儲存並關閉持有書庫的程式。若提示修復，先核對套件、Python 和原書庫。請勿刪除鎖檔、用空庫代替或以舊庫覆蓋新稿。

## 翻譯和閱讀

- 日文預設使用本機 Sakura，簡中預設使用 OpenCC。模型、API 金鑰、思考程度及訂閱後端的選擇見[原生操作說明](desktop-wpf/README.md)。先確認派送目的地，再開始工作。
- 沿用已完成的譯文時仍會核對完整性。手動鎖定稿保留。暫存及晚到的副本可比較再決定採用，回執不明時先查回。
- 「系列工房」可登錄原稿和參考譯本、核准稱呼、限制引用和撤回授權。Ctrl＋F 可在工作區搜尋原文和現稿。
- 試讀中可合段、拆段和復原。選文請模型重譯，經比較並採用才寫回。匯出的成品獨立保存，之後修改工作稿不會改到舊成品。

## 接續工作與待確認段落

Codex 訂閱現在使用工房專用環境。若提示登入，請在模型設定完成一次官方登入。中斷後可按「查回原結果」。尚未確認的派送會繼續保留，請勿直接重送。

先看續跑預覽的「本次已存」與「待補」，再核對下一個接續階段。完成幾段、整章是否結束、曾派送幾次是三個不同數字。若只想查進度，取消預覽就能返回。已定案或受保護的段落不需重新翻譯。若遇到待處理的手動草稿，先比對現稿、暫存和晚到副本，再決定要保留哪一份。

## 建置、驗收及回退

[本版識別](NATIVE-RELEASE.json) · [交付檢查](RELEASE-CHECKLIST.md) · [D 封存與回退](docs/evaluations/2026-12-26-native-only/d.md) · [G1 四條工作流程](docs/evaluations/2026-12-26-native-only/g1.md) · [無 Node 驗收](tests/native-checks.md)

回退只換程式，使用獨立保存的 0.45.1 原生套件和相同書庫。舊桌面另行封存，不會自動啟動。原生版不搬移或清除舊介面的偏好與未儲存內容。

[總設計](總設計.md) · [施工追蹤](施工追蹤.md) · [決策與取捨](docs/decisions/README.md) · [實驗與驗收](docs/experiments/README.md) · [歷史索引](docs/archive/README.md) · [版本歷程](CHANGELOG.md) · [原始碼授權](LICENSE) · [第三方相依](THIRD_PARTY.json)

歷史資料可查閱[上一版完整說明與舊介面操作對照](https://github.com/KamiTing/epub-translation/blob/a96de79276c6d4702ea6575d487c301545e5f2e8/README.md)、[原生正式版及歷次驗收](desktop-wpf/VALIDATION.json)及[舊桌面 0.42.8 紀錄](VALIDATION.json)。歷史建置指令僅適用於該次來源。
