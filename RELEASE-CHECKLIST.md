# 譯本工房交付檢查

每次更新先核對版本與變更內容，再更新驗收紀錄及施工追蹤，將完成的程式推到私人 GitHub 並確認遠端版本。近期驗收依 [VALIDATION.json](VALIDATION.json) 為準。

## 模型與工作範圍

- 使用隔離書庫跑 tests/ui_model_roles.cjs，核對語言分流、暫停工作、系列頁提取設定和重開。加上 --catalog 時才核對已登入的實際模型清單。此驗收不派送遠端翻譯。
- 核對本機測試使用固定合成資料，權重不連同程式發布。未驗證的推理強度、用量或速度不得由其他欄位推算。檢查 4 升 5 的書庫備份，保留舊工作與人工定案。

## 套件範圍

- 自有程式：`core`、`desktop`、`ui`。
- 自製範例：`fixtures`；不收錄使用者匯入的電子書。
- 可重現測試原始碼；不收錄 `tests/artifacts`、測試資料庫、測試瀏覽器設定、真實模型實驗輸出。
- 建置及相依套件清單、授權清單、README、變更說明。
- 排除 `.runtime`、`node_modules`、`data`、`__pycache__`、登入憑證、模型權重。原始碼 ZIP 不是免安裝的可攜式執行檔。

## 本機驗收

1. 使用既有相依套件建置：`npm run build`。
2. 執行 Python 單元與整合測試；Windows 暫存目錄使用可寫測試目錄。
3. 執行 `node tests/test_session_store.mjs`。
4. 執行 readerTerms 與 projection 測試；以 Windows 原生 UI 工具實際走新版流程。舊 UI runner 選擇器不列為本次證據。
5. 格式整理可執行 `node tests/ui_formatter.cjs` 使用合成短文和隔離書庫。檢查排除清單、文字順序、排版、插圖與還原，實書節錄留在本機。
6. 檢視閱讀、工作區及書庫操作畫面，記錄限制，不用合成測試推論真實翻譯品質。
7. 若更動舊資料，先在隔離副本驗證升級與回退，直接檢查原文、選稿、修訂、詞庫和匯出結果。
8. B01 使用隔離書庫執行 `node tests/ui_inline_groups.cjs` 檢查原稿讀音。實書使用 `docs/evaluations/2026-12-12-ruby/verify_ruby.py` 核對兩個專用轉接器的離線往返、注音和圖位。只上傳合成測試與彙總數字。
9. B02 用隔離書庫跑 `tests/test_draft_wire.py`，核對五種初譯通道的待譯行、唯讀邊界、截斷與暫停。實測時分開模型載入、存稿時間和引擎用量。記錄候選與選用差異，將原文、實際請求、回覆和工作檔保留在本機。發布前核對去除書稿的 `docs/evaluations/2026-12-12-draft-input/results.json`。
10. F02、V02、E00 執行 `tests/test_source_coverage.py`、`tests/test_manual_drafts.py`、`tests/test_reliable_dispatch.py` 和 `tests/test_dispatch_exit.py`。後者只會在獨立測試目錄強制結束自建子程序，以本機模擬服務驗證實際 HTTP 讀取。確認舊資料庫可由備份在隔離目錄讀回。
11. 執行所有 `tests/*.mjs`，包含未以 test_ 開頭的差異導覽。用 `node tests/ui_reliability.cjs` 開啟合成書庫，驗證匯出阻擋、存稿中繼續輸入、晚到副本、派送復原、放棄與重啟。遠端服務只使用合成資料和模擬回應。
12. 0.24.1 集中執行 Windows 與 Linux 的 `python -m unittest discover -s tests -v`，記錄各平台跳過項目與補驗結果。另跑所有 `tests/*.mjs`。不要將缺少執行環境的跳過項目算成通過。
13. 在 Windows 隔離書庫執行 `node tests/ui_integration_0241.cjs`，核對混合段落、剩餘範圍、舊設定重開、模擬服務收到的請求、推理差異確認、原書定位、註腳及成品重開。搭配 `ui_model_roles`、`ui_reliability`、`ui_context_preview`、`ui_formatter`、`ui_inline_groups` 五組桌面測試。
14. 用舊版建立隔離工作再交新版開啟。驗證舊工作可回寫、不能捏造原書證據，未定案內容才會進入語言核對。另以離線實書核對分流覆蓋與位置，分開記錄自動判斷量與正確性，不用分流比例推估準確率。

15. C01 在隔離書庫執行 `tests/test_series_sources.py`、`tests/source_assignments.mjs` 和 `tests/ui_series_sources.cjs`。核對多卷 TXT、短篇、混合用途、共享頁面、原始位置、授權、換檔、揭露調整和撤回。只登錄參考檔時不得建立工作。只登錄配對範圍時不得產生雙語譯例。
16. 用正式舊版建立隔離的版本 6 書庫，再用新版開兩次。檢查自動建立一份可讀的資料庫備份。用備份搭配相應原檔與結構稿確認舊版能還原。重新核對人工定案、草稿和工作數。避免用個人書庫測試升級。
17. C02 用隔離正文、圖源及雙側對照，測試拆合、亂序、缺段、短篇和撤回。核對每處補圖、原文完整及舊成品保留。
18. C03 跑 `tests/test_parallel_memory.py`、`tests/parallel_groups.mjs` 與 `tests/ui_parallel_memory.cjs`。核對單語與雙語證據、同名、稱呼、關係方向、局部沿用、明確外送許可、補讀及晚到結果。實書、資料庫、截圖與原始回覆只在本機驗收。

## 發布前

1. 解決需求驗收清單的剩餘項目，更新版本及使用說明。
2. 由明確允許的檔案清單建立乾淨套件，掃描憑證與個人資料，產生 SHA-256 清單。
3. 更新前備份會變動的程式與清單。若會修改資料，先備份受影響的資料。保留第三方原始碼和既有工作書庫。
4. 用更新後程式開隔離測試資料，核對正式版的工作稿、匯出內容及實際操作結果。
5. 依施工追蹤的交付提醒更新私人 GitHub。只提交允許的程式、測試和文件，確認遠端 main 版本及施工紀錄，禁止提交書稿與使用者資料。

大型模型下載、執行第三方安裝腳本、整本真實小說翻譯不包含在此次發布程序。
