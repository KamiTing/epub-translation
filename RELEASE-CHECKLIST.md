## 0.39.0　同名定位與事件補讀

- 同一句裡的同名人物可以逐處指定。預覽顯示位置，Sakura 拆片、局部重翻及補譯沿用原處的指示。位置不明或譯名錯置時，保留現稿並送核對。
- 長篇從可讀的證據組累計不同的相符線索，減少共同地點干擾。相同人物、稱呼及證據在同一視窗內共用，維持來源、方向與反證。
- MCP 與相容 API 可先依人物、物品或事件及時期查摘要，再選擇要讀的完整證據。摘要也受揭露與授權限制。必要證據未讀齊時暫停採用。
- 兩批離線驗收涵蓋 108 個不同案例。保留既有模型、審核與人工定案設定。新材料的知識提取及實際翻譯效果留待後續驗收。

## 0.38.0　K10b 逐段取用系列知識

- Sakura 逐片保留全書與卷內指示、有效譯名和當處指定。局部重翻限制在所選段落。
- 長篇依同場景的唯讀前句補找人物，分組保留直接關係、身分依據及反證。兩人皆可能時保留歧義。
- MCP 和相容 API 能按本窗識別碼補讀，檢查缺頁、授權、版本及預算。續跑核對已交付的依據，保護人工定案稿。
- 一併交付系列資料的分側提取、分批預覽與引用介面。未改預設模型及審核政策。

## 0.37.1　既有分頁續讀與 Breeze2 分批

- 已校準的同一客戶端升級容量後，原請求保留頁序。身分不符或校準缺級仍阻擋。
- Breeze2 以含行號、保護字及換行的實際輸入分批。60 行案例拆成兩窗，回組完整。

# 譯本工房交付檢查

每次更新先核對版本與變更內容，再更新驗收紀錄及施工追蹤，將完成的程式推到公開 GitHub 並確認遠端版本。近期驗收依 [VALIDATION.json](VALIDATION.json) 為準。

## 選擇本次必要的驗收

下列項目按變更風險選用。只驗新行為及直接受影響的路徑，修正後只重跑失敗或受改動影響的案例。正式同步後只檢查啟動和關鍵操作。完整回歸留給大版本或重大架構變更。實書或付費模型另依授權使用，事後清理隔離書庫。

## 0.37.0　本機繁中轉換

- [轉換案例](tests/test_tw_conversion.py)檢查單義字、核准名稱、跨窗回組、簡中直轉與載入失敗續跑。核對本機服務所有權和行內格式。實測採隔離合成輸入，詳見 [交付驗證](VALIDATION.json)。
- 正式桌面確認設定可保存及重新讀取，不重跑模型。保留 OpenCC 預設及 0.36.0 的雙查和定案規則。

## 0.36.0 交付計量、定位及兩種定案方式

- [核心案例](tests/test_workflow_036.py)驗證寫出回執、版本限制、疑點和反證、12 段切換及三種停點。額外驗收按風險選擇，詳見 [本次紀錄](VALIDATION.json)。
- [桌面程式](tests/ui_review_modes_036.cjs)使用獨立書庫，檢查切換後的段數、對照、保留、駁回、下一段和重開位置。
- [校準工具](tests/calibrate_mcp.py)會發出真實訂閱請求，僅於另有授權時執行。版本不同時退回基準上限，不要把舊機器的校準資料放進發行包。

## 0.35.0 逐卷出版

- [桌面跨卷驗收](tests/ui_cross_volume.cjs)使用獨立書庫和本機合成回覆。比對兩個工作檔的實際交付、卷界暫停後撤權、逐卷出版與版本回退。操作紀錄見 [E03b](docs/evaluations/2026-12-14-cross-volume/README.md)。
- [分卷案例](tests/test_volume_publication.py)檢查共用 XHTML、TXT、跨卷連結與預覽後移章。整本匯出保留既有檢查。

## 0.34.0 跨卷接續

- [接續案例](tests/test_volume_handoff.py)涵蓋換卷暫停、重開、卷次調整、遠端授權、前情撤回、派送查回與晚到回覆。重點是前卷未重送、舊回覆不會改掉新選稿。
- [桌面操作](tests/ui_volume_handoff_034.cjs)以本機合成短文核對分卷進度，從暫停工作按一次繼續，確認同一工作檔只補下一卷。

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
    - 在執行測試的同一個終端環境先執行 `node --version`。WSL 非互動環境可能缺少使用者的 Node 路徑。必要時僅將已確認的 Linux Node 所在目錄加入該次測試程序的 PATH，再確認 Python 能以 `shutil.which('node')` 找到它。
    - 確認 `test_actual_ui_profiles_through_save_worker_and_receipt` 實際通過。Windows 專用的 Codex 安裝偵測測試在 Windows 執行。按完整測試名稱跨平台核對，同時列出執行次數、不同測試方法數與仍未涵蓋的項目。
13. 在 Windows 隔離書庫執行 `node tests/ui_integration_0241.cjs`，核對混合段落、剩餘範圍、舊設定重開、模擬服務收到的請求、推理差異確認、原書定位、註腳及成品重開。搭配 `ui_model_roles`、`ui_reliability`、`ui_context_preview`、`ui_formatter`、`ui_inline_groups` 五組桌面測試。
14. 用舊版建立隔離工作再交新版開啟。驗證舊工作可回寫、不能捏造原書證據，未定案內容才會進入語言核對。另以離線實書核對分流覆蓋與位置，分開記錄自動判斷量與正確性，不用分流比例推估準確率。

15. C01 在隔離書庫執行 `tests/test_series_sources.py`、`tests/source_assignments.mjs` 和 `tests/ui_series_sources.cjs`。核對多卷 TXT、短篇、混合用途、共享頁面、原始位置、授權、換檔、揭露調整和撤回。只登錄參考檔時不得建立工作。只登錄配對範圍時不得產生雙語譯例。
16. 用正式舊版建立隔離的版本 6 書庫，再用新版開兩次。檢查自動建立一份可讀的資料庫備份。用備份搭配相應原檔與結構稿確認舊版能還原。重新核對人工定案、草稿和工作數。避免用個人書庫測試升級。
17. C02 用隔離正文、圖源及雙側對照，測試拆合、亂序、缺段、短篇和撤回。核對每處補圖、原文完整及舊成品保留。
18. C03 跑 `tests/test_parallel_memory.py`、`tests/parallel_groups.mjs` 與 `tests/ui_parallel_memory.cjs`。核對單語與雙語證據、同名、稱呼、關係方向、局部沿用、明確外送許可、補讀及晚到結果。實書、資料庫、截圖與原始回覆只在本機驗收。

19. C04 跑場景、對齊、窗口和整合重啟測試。取證須有可核對的原文範圍，反證不能被合成摘要吞掉。人工定案或局部重試不可再發布整章理解。核對分卷不增加獨立請求。
20. V03 用 tests/progress_benchmark.py 跑兩本書、兩個連線與 2,001 段。核對另書事件重建 0 章、當書單段變更重建 1 章與全書統計、交易回滾恢復正確結果。
21. C05 驗證「允許引用已核對的原句」及本書三種選項。跑 tests/test_reference_examples.py 與 tests/ui_scene_reference.cjs。只核准名稱不可外送全文，雙語引句要有雙側證據。驗證撤回、逾時回覆、預覽和採用。用隔離書庫驗證版本 7 升級至 8，核對原項目未自動取得整句授權，並以備份和原檔測試舊程式可讀回。

22. 0.27.1 A、B 用兩個連線驗證重疊確認、重送、寫入失敗回滾、唯讀盤點與解除衝突。核對稱呼核准、撤回、搬移與儲存點回滾。舊版人工定案要能沿用，禁止重派。
23. 0.27.1 C～E 跑 `tests/benchmark_0271.py`，記錄六種情境的 SQL 數和五次中位數、各階段來源讀取次數。另驗單語與雙語分隔、跨場景舊收據、權限撤回、逐筆取消與模型閒置釋放。實機只用自製文字及已有權重。
24. 0.27.1 F 跑 `tests/test_image_limits.py`、`tests/test_reader_images.py`。驗證尺寸、影格、靜態 SVG、超限拒絕、連續取圖與變更後重查。用 `tests/ui_integration_0271.cjs` 及既有來源、進度與閱讀流程驗收桌面版。

25. H01、H02 以有卷 EPUB、未分卷連載、TXT 及舊書庫檢查四層識別碼、來源位置與同區塊多段。切換書籍，重開並核對段落、收合、搜尋和窄視窗。
26. H03 在 `tests/test_hierarchy.py`、`tests/ui_hierarchy_028.cjs` 驗證系列與單段選取、去重、局部保存、完整合併、人工定案與暫停續跑。單段局部完成時核對進度與「無需重跑」。
27. H04、H05 測試改名、顯示排版、跨卷移章、還原、Web 分卷訊號、前卷授權及撤回。驗證本機理解接遠端核對時的可見範圍，以及改變指引後人工定案和無關章節的沿用。隔離確認書庫 8 升 9，備份可開啟。

28. D01 跑 `tests/test_independent_checks.py` 和 `tests/ui_independent_checks_029.cjs`。檢查審核、複查四種開關組合，確認未啟用和檢查通過可區分。核對現稿與候選、撤回、換稿、同版機器修正、人工定案、部分回執和歷史沿用。
29. 核對說話者切換、同名、跨窗反證、局部重試、長段切片和缺頁拒收。確認原文證據可跳轉、舊版駁回不翻案。以 0.28.0 隔離暫停工作複驗完整和部分回執，接續時不重跑初譯和長篇理解。

30. D02、D03 跑 `tests/test_resolution_windows.py`、`tests/test_projection.mjs` 及 `tests/ui_resolution_030.cjs`。同名三處只改第二處，跨換行、隱藏格式、版本錯置與範圍外寫入須攔截。確認人工定案不重跑。
31. 核對同批引句去重、必要反證漏一字、主張相依、錯誤回執、超限拆批和部分回覆。檢查暫停後只接續未判定項目，結果未知不重送。另用 0.29.0 的隔離暫停工作驗證接續。

32. E01 跑 `tests/test_work_obligations.py`、`tests/test_review_guards.py` 與 `tests/reuse_acceptance.py`。核對同章等待、爭議稱呼、跨窗補讀、反證、撤權、重切選區、只補缺票及 100 段中只重驗 1 段。用 `python -B tests/reuse_upgrade.py <舊版程式根目錄>` 在隔離書庫生成舊版暫停工作，核對新版接續與完成後零重送。
33. E03a 跑 `tests/ui_obligations_031.cjs` 及 `tests/ui_waiting_031.cjs`，核對清理、輸入、暫停重開、人工定案、唯讀成品、工作稿回退和等待導覽。P4、V01 跑 `tests/test_validation_evidence.py`。盲評金鑰、實際譯稿和書庫留在本機。僅用固定回覆驗證流程時，品質及模型用量保持未驗。

34. E01g、E01h、P4a、V01a 執行 `tests/test_delivery_dependencies.py`、`tests/test_validation_evidence.py` 及 `tests/test_manuscript.py`，核對線索傳遞、跨章等待、錯誤定位及純譯本標題、空行。另用 `tests/reuse_upgrade.py` 以舊版暫停的三段工作驗證接續。
35. P3c、P3d 執行 `tests/test_check_projection.py`、`tests/test_repair_routing.py` 和 `tests/check_acceptance.py`。新舊比較用 `EPUB_APP_ROOT` 分別指向舊版與本版。首包及分頁量以相同序列化方式計算，確認兩版的判定目標與預期選稿一致。分開記錄 Token 與未知結果。
36. P3a、P3b 執行 `tests/test_check_coverage.py`、`tests/test_review_policy.mjs`、`node tests/ui_obligations_031.cjs --sampling`。核對預設雙查、單查、兩者皆關、調高比例、人工指定、保留否決與擴查。完整雙查保留為預設，調整前須另驗 P4。

## 0.32.1 的接續與匯出

- 執行 `tests/test_delivery_dependencies.py`、`tests/test_check_coverage.py`、`tests/test_machine_resolution.py` 和 `tests/test_work_obligations.py`。逐案比對實際交付範圍、待補查、重試代次、既有候選及人工保護。用 `tests/reuse_upgrade.py` 驗證舊版暫停後接續。
- 用 `tests/preview_benchmark.py` 在兩個版本量測相同的合成章節，記錄 SQL、決策讀回量、持鎖時間及預覽耗時。時間僅供觀察，沿用及派送數須完全一致。
- `tests/test_batch_rename.py` 驗證兩條連線競寫、暫存、部分衝突及整批回滾。`tests/test_publication_titles.py` 重開 EPUB，核對正文、標題、目錄階層和連結。
- 在正式目錄用隔離書庫執行 `tests/ui_fix_0321.cjs`，檢查預覽可見、補查段號及衝突後的重新預覽。再以 `tests/ui_obligations_031.cjs` 一般及 `--sampling` 兩條路徑確認暫停重開、少送和唯讀成品。

## 0.33.0 的三項判定

- 用 `tests/test_chapter_products.py` 驗兩位同名者、代詞與稱呼、交錯視窗、摘要解除限制及分卷訊號。缺少來源、位置不唯一、舊回執被改或原文證據未交付時不能憑空核准。
- 在第一次關係判定後關庫重開。檢視原選稿與回執、實際送出的未決項目及角色呼叫次數。重驗局部修改、全章混合沿用、人工定案、撤回判定和已發布成品不受後續改稿影響。
- 用 `tests/reuse_upgrade.py` 從前一版接續，逐段比對審核和複查。舊回覆沿用原有依據，新合併輸出使用 v3，舊 v2 仍可讀。
- 用正式目錄的 `tests/ui_products_033.cjs` 操作隔離書庫。驗無關記憶不擋正式匯出、待判譯法擋正式版、明確確認試閱、由原文跳到人物證據。舊下載入口同樣檢查待判與確認。
- 只用自製短文和受控回覆判斷狀態與接續。模型品質、自然分卷、實書盲評和跨卷接續另行記錄。

## 發布前

1. 解決需求驗收清單的剩餘項目，更新版本及使用說明。
2. 由明確允許的檔案清單建立乾淨套件，掃描憑證與個人資料，產生 SHA-256 清單。
3. 更新前備份會變動的程式與清單。若會修改資料，先備份受影響的資料。保留第三方原始碼和既有工作書庫。
4. 用更新後程式開隔離測試資料，核對正式版的工作稿、匯出內容及實際操作結果。
5. 依施工追蹤的交付提醒更新公開 GitHub。只提交允許的程式、測試和文件，確認遠端 main 版本及施工紀錄，禁止提交書稿與使用者資料。

大型模型下載、執行第三方安裝腳本、整本真實小說翻譯不包含在此次發布程序。
