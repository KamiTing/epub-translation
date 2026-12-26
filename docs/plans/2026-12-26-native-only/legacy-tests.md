# 舊桌面測試與操作對照

[JavaScript 退場計畫](README.md) · [施工追蹤](../../../施工追蹤.md) · [WPF 歷史驗收](../../../desktop-wpf/VALIDATION.json)

G0 盤點 60 個 CJS、12 個 MJS，含測試工具及真人實驗輔助。這是本機的清單。公開版有 68 個，另外四個本機輔助檔只列名稱及驗收用途。每個檔案歸一個主要類別。有的檔案會同時走過幾個功能，移除前仍須逐項核對必要操作。

表中列的是**現有依據及驗收落點**。檔案列入清單不代表候選版已通過。B 的無 Node 驗收負責四個直接受相依影響的案例。A 負責草稿，C 負責安裝交接。G1 從一般入口驗四條任務，逐列記錄證據或尚未承接的操作，有必要操作仍只能用舊桌面時，保留舊版，禁止進入 D。

| 操作 | 舊測試與工具 | 原生或核心依據 | G1 核對重點 |
|---|---|---|---|
| 啟動與關閉 | `test_core_host.cjs`、`ui_close_save.cjs` | B 啟動三案與 C 安裝。核對同庫互斥、拒絕時無變更、正常離開和父端中斷釋鎖。A 補草稿視窗關閉後重開。 | 舊主程序 IPC 及 renderer 關閉回呼留作舊版對照。原生編輯未儲存時的離開提示另從一般入口核對。 |
| 模型與授權 | `antigravity-login.cjs`、`model_profiles.mjs`、`profile_roundtrip.mjs`、`ui_codex.cjs`、`ui_connection_errors.cjs`、`ui_login.cjs`、`ui_login_poll.cjs`、`ui_model_feedback.cjs`、`ui_model_picker.cjs`、`ui_model_roles.cjs` | B 七組舊設定與相容組。另對照 test_codex_login、test_antigravity、test_native_routes、test_native_delivery、test_model_feedback。 | 不能用拒絕舊角色證明可儲存合法角色。登入過期、連線失敗、模型重選與金鑰不落盤各自核對。 |
| 暫存與並行修改 | `test_draft_queue.mjs`、`test_session_store.mjs`、`test_work_request_state.mjs`、`ui_legacy_state.cjs`、`ui_reliability.cjs` | A 回執、版本與副本，test_manual_drafts、test_project_state、test_dispatch_state、test_reliable_dispatch。 | 保留 SQLite 工作資料。舊 localStorage 與純介面偏好不搬移、不清除。結果未明只查紀錄。 |
| 首頁、書庫與導覽 | `ui.cjs`、`ui_pages.cjs`、`ui_steps.cjs`、`ui_workspace.cjs`、`ui_library.cjs`、`ui_large_navigation.cjs`、`ui_import_navigation.cjs` | WPF-4 四條任務，desktop-wpf/tests/catalog 及 preview.ps1，test_library、test_import_jobs。 | 路由、DOM 選擇器和原按鈕名稱隨舊介面封存。必須仍能找到既有稿、取消匯入、回到原工作。 |
| 來源、整理與章節 | `source_assignments.mjs`、`ui_formatter.cjs`、`ui_hierarchy_028.cjs`、`ui_segmentation.cjs`、`ui_series_sources.cjs`、`ui_integration_0241.cjs`、`ui_integration_0271.cjs` | 系列跨卷任務，test_formatter、test_source_coverage、test_series_sources、test_volume_plan。 | 核對來源語言、清理預覽、衝突配對不外送。檢查舊版能修、原生只能看的來源操作。 |
| 對照、手改與差異 | `diff_navigation.mjs`、`parallel_groups.mjs`、`test_projection.mjs`、`test_text_diff.mjs`、`ui_editing.cjs`、`ui_format.cjs`、`ui_inline_groups.cjs` | test_pre_snapshot、test_pre_batch、test_native_suggestion、test_paragraph_joins，WPF-4 逐段人工任務。 | 組字、保護標記、反向選取與取消不能損失正文。R05 試讀證據不能替代正式入口。 |
| 人物、稱呼與跨卷 | `ui_discovery.cjs`、`ui_parallel_memory.cjs`、`ui_scene_reference.cjs`、`ui_cross_volume.cjs`、`ui_volume_handoff_034.cjs` | 系列跨卷任務，test_native_knowledge、test_batch_rename、test_graph_conflicts、test_volume_handoff、test_reference_examples。 | 檢查同字例外、逐處權限、來源撤銷、已用紀錄與後卷接續。 |
| 簡繁轉換與工作流程 | `ui_offline_flow.cjs`、`ui_tw_conversion.cjs`、`ui_pipeline.cjs`、`ui_workflow.cjs`、`ui_waiting_031.cjs`、`ui_obligations_031.cjs`、`ui_products_033.cjs` | 日文全自動、簡中本機轉繁任務。test_pre_workflow、test_tw_conversion、test_work_obligations、test_native_work。 | 核對範圍、首次與續跑實際次數，區分已有選稿、局部稿、待處理及匯出阻擋。 |
| 審核、上下文及局部修補 | `review_payload.cjs`、`test_review_policy.mjs`、`ui_chapter_review.cjs`、`ui_combined_review.cjs`、`ui_context_preview.cjs`、`ui_fix_0321.cjs`、`ui_independent_checks_029.cjs`、`ui_issues.cjs`、`ui_resolution_030.cjs`、`ui_review_modes_036.cjs` | 日文人工與自動兩條。test_native_review、test_workflow_policy、test_machine_resolution、test_context_windows、test_pre_batch。 | 核對原文對照和核准的資料範圍。長篇上下文預覽、舊疑點處置、局部修補及例外細項需從使用者入口確認可達。 |
| 閱讀與成品 | `test_edition_files.cjs`、`test_reader_terms.mjs`、`ui_edition_recovery.cjs`、`ui_images.cjs`、`ui_reader.cjs`、`ui_reader_hierarchy.cjs`、`ui_reader_jobs.cjs` | test_native_reader、test_native_publication、test_reader_images、test_editions、desktop-wpf/tests/reading.ps1。 | 確認舊成品獨立可讀、另存失敗保留原檔、選稿和未保存草稿分離。R06 新稿不在此階段啟用。 |
| 舊測試編排或實機測量 | `run_hierarchy.cjs`、`ui_integrated_live.cjs`、`ux_live_models.cjs`、`ux_real_long.cjs`、`ux_review_walkthrough.cjs` | 盤點測試支援與人工操作步驟。以各列合成案例承接資料保護，保留原測量紀錄。 | 舊 Electron 測試執行器歸檔，本案不觸發真模型、訂閱、個人書稿或長文重翻。 |

## 不能互相代替的證據

- B 要保留舊版兩個互斥測試先收到版本不符的反例。只有相容原生核心實際報出占用、原持有者仍可使用、關閉後可重開，才能核對互斥。
- 七組舊設定都以 Qwen4 做初譯，現行原生桌面限制 Qwen4 只做知識提取。分別記錄拒絕原因、原設定是否保留及派送次數。另列允許模型的正向往返，不能把替身當成沿用舊模型成功。
- C 回退使用 0.45.1 程式讀取已更新的隔離書庫。備份還原另驗，不能用還原舊資料證明回退保留新稿。
- D 只複驗差異影響的行為。若清理會改動驗收入口、腳本或對照資料，須補上可重現的新入口並保留 G1 依據。
