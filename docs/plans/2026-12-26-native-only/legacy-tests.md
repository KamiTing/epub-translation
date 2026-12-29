# 舊桌面測試與操作對照

[JavaScript 退場計畫](README.md) · [施工追蹤](../../../施工追蹤.md) · [WPF 歷史驗收](../../../desktop-wpf/VALIDATION.json)

**D 已完成。** [還原與承接證據](../../evaluations/2026-12-26-native-only/d.md) · [移除前測試來源](https://github.com/KamiTing/epub-translation/tree/a96de79276c6d4702ea6575d487c301545e5f2e8/tests) · [現行驗收指令](https://github.com/KamiTing/epub-translation/blob/e64fda4afc07dd15da7b9b7cc35f736a490d5825/RELEASE-CHECKLIST.md)。本表 68 個受版本控制的 CJS／MJS 均已封存，另移除兩個只服務舊桌面的 Python 入口。四支本機專用 CJS 已改為僅在本機壓縮保存。以下記錄各階段的判斷。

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

## G1 補驗結論｜0.46.0-rc.5

**已補齊四類原生操作。** [實測數據與沿用依據](../../evaluations/2026-12-26-native-only/g1.md) · [候選來源](https://github.com/KamiTing/epub-translation/tree/2b93603118546e10bad707ef65952ed5f69aad34)。下表列出覆蓋原缺口的入口。以下 rc.2 清單保留當時判定，供 D 逐項核對。

| 原缺口 | 可用的原生操作及實測 |
|---|---|
| 清理復原 | 單檔或批次「查看清理對照」→「保留這組」，另選換行縮排。重開、取消、試閱及重複匯入已驗。出版頁可回看原文清理。 |
| 來源授權 | 系列「來源與授權」→ 停用、啟用、重新授權。錯配經確認才保存，局部核對及撤回不相互擴權。 |
| 逐項疑點 | 待辦「逐項疑點」與「人物分批與反證」。驗單項判定及重開、同詞第 2 處、依據及歷史。暫停機器工作可預覽未解疑點修補上限與重試。 |
| 上下文與接續 | 原文旁「檢視模型上下文」。五階段、分窗、實際保存頁分開顯示。續跑依回執標示本機整理或待處理視窗。手改另驗保護標記、反向選取及 WPF 組字取消。 |

## G1 當時核對｜0.46.0-rc.2

[同版驗收結果](../../evaluations/2026-12-26-native-only/g1.md) · [受驗來源 9e659e2](https://github.com/KamiTing/epub-translation/tree/b4dff09287e9ff1a621aea090f7ada0185aa9b50)

以下依前表的 11 類各列一筆。**四個合成任務通過仍須保留備援**。候選版缺少某項操作時，核心函式能單獨執行，只能證明有可沿用的能力。下列原碼路徑均從上方受驗來源根目錄起算。

| 操作 | rc.2 所得證據 | 判定與限制 |
|---|---|---|
| 啟動與關閉 | 一般啟動檔、占用與釋鎖、未存修改關閉時選繼續編輯、關閉重開 | 固定情境通過 |
| 模型與授權 | 舊角色與合法設定各 7 組。WPF 固定服務回 401 後由人重查，回 200 並改選。另驗登出時不取清單、失敗不回顯金鑰 | 固定服務及核心通過，沒有操作真帳號或驗第三方網頁登入 |
| 暫存與並行修改 | A 13 組及 B 草稿檢查。晚到副本、競爭寫入、失聯後查回執 | 固定情境通過，不遷移舊前端偏好 |
| 首頁、書庫與導覽 | 從空庫匯入、重開尋稿、取消匯入、工作稿與唯讀成品分開、依系列篩選 | 固定情境通過 |
| 來源、整理與章節 | 四檔批次核對、卷次重複被擋、配對卷次不同會警告但仍可存。合成 TXT 自動排除 3 組，署名也被排除 | **缺逐組恢復、清理前後及空白控制**。不同卷次有可能刻意配對，本次退回更正，未驗錯配保存後的提取 |
| 對照、手改與差異 | 日文兩路從試讀定位、手改、回原位、舊檢查失效。合成稿取消離開保留輸入，核心驗 UTF-16 與同字位置 | 固定情境通過。正式入口反向選取、組字取消及受保護標記仍須定向覆核，R05 試閱不抵用 |
| 人物、稱呼與跨卷 | 核准、範圍與例外、跨卷引用、撤回、歷史回執。另有來源替換與授權失效的核心測試 | **缺從原生介面停用整份既有來源與重授權**。逐項撤回稱呼無法停用整份來源 |
| 簡繁轉換與工作流程 | OpenCC 只補缺段與正式出版阻擋、全自動暫停續跑 2＋6、人工同範圍重開預覽 0 | 固定情境通過。續跑預覽未區分本機彙整和下一筆模型請求。暫停後調整未決修補上限與重試另待補 |
| 審核、上下文及局部修補 | 已驗區塊核對、歷史、定案與改稿後提示。對照 `ui_issues.cjs`、`ui_resolution_030.cjs`、`ui_context_preview.cjs` 及原生路由 | **缺逐項判定與指定疑點修補、人物分批反證、階段內容與已送輸入檢閱**。一般選文重寫不能替代 |
| 閱讀與成品 | 橫直排幾何、局部稿試讀、唯讀成品重開、續改不影響舊成品。原生另存有同名與失敗保護 | 固定情境通過。R06 整書及真人閱讀仍另驗 |
| 舊測試編排與實機測量 | B 無 Node 測試、C 原生回退與四條一般入口旅程 | 證據已對照。不啟動舊測試器或付費模型，由 D 封存並在工作副本移除 |

### rc.2 發現的四類落差與原驗收條件

1. **保留被自動排除的指定文字。** `ui/Formatter.jsx` 可保留特定群組、切換換行和縮排。`desktop-wpf/Series/Batch/BatchPublication.cs` 的 Register 只送各章語言設定。用同一份 TXT 預覽，保留署名、維持排除廣告、單獨還原空白，再試取消和重開。須核對原檔、既有工作稿和輸出各自的變化。
2. **停止來源授權。** 比對 `ui/SeriesSources.jsx` 與 `desktop-wpf/Series/Batch/BatchPublication.cs`、`desktop-wpf/Series/Evidence/CitationRange.cs`。在已有核准與回執的合成系列中停用一份來源，確認後續提取、引用與外送都停止。重新啟用不得自動恢復舊權限，原稿、定案、成品、歷史引用仍可追查。配對有警告時另核對使用者明確同意的範圍。
3. **讓一則疑點有自己的決定。** `core/native_review.py` 與 `desktop-wpf/Review/ReviewWindow.xaml` 提供區塊動作、部分歷史和原證。用同區塊兩則疑點驗只關閉其一、保留另一則、查歷史與改稿後的狀態。再對同句三個同名位置只修第 2 處，送出前核對疑點、版本、原因、選文及目標。現在 `core/desktop_suggestion.py` 保護選取範圍，未帶該疑點的身分、依據及決議版本。另用兩批人物結果核對批次、支持與反證，及 `tests/ui_fix_0321.cjs` 暫停後修正上限、只重試未解項。
4. **分清會送什麼與已送什麼。** `desktop-wpf/Workflow/WorkflowPresentation.cs` 有範圍、角色及成本摘要。`desktop-wpf/CoreApi.cs` 尚無對等的上下文、分析預覽與已送輸入讀取入口。以既有稿件驗送前五階段試算、長篇分窗、證據與預算，切窗保留焦點並保護定案。送後另讀當次實際保存的輸入，不能以最新預覽推測。對照 `ui/ContextPreview.jsx`、`ui/ChapterReview.jsx`。

rc.2 當時已實測第 1 項的現況，其餘由舊測試、原生控制項、路由與請求欄位辨識。rc.3 至 rc.5 按上述條件補驗，結果見本頁 G1 補驗結論。
