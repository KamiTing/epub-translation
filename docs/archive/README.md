# 譯本工房｜歷史索引

[總設計](../../總設計.md) · [施工追蹤](../../施工追蹤.md) · [決策與取捨](../decisions/README.md) · [實驗與驗收](../experiments/README.md)

這裡保留舊代號、當時的交付邊界和原始出處。查現有待辦時只看施工追蹤，舊稿內的勾選、排程和「下一步」停在當時。

## 2026-12-27 整理基準

| 來源 | 用途 |
|---|---|
| [設　原總設計](https://github.com/KamiTing/epub-translation/blob/bedca9a52dd2f7b71d3c4eee1e3b93a190aa0b20/docs/plans/README.md) | 0.46.0 主線，2,958 行。含早期提案、規則、試作設計、操作與實驗。 |
| [追　原施工追蹤](https://github.com/KamiTing/epub-translation/blob/bedca9a52dd2f7b71d3c4eee1e3b93a190aa0b20/施工追蹤.md) | 同一提交，1,830 行。保留逐版驗收、數據、舊入口及當時的限制。 |
| 開　未發布開發紀錄 | 本機開發分支 e63360d，施工追蹤 1,869 行。與公開版的差異見下表。開發編號供本機查閱，GitHub 正式版不含這批程式。 |
| 本機研究紀錄 | 另存整理前的兩份原稿。2,044 行的本機追蹤另有早期研究、驗收畫面與私人工作檔索引。公開頁只保留去識別化結果。 |

「設」「追」「開」後面的數字是上述固定稿的行號。可用章名、任務代號或關鍵字在原稿搜尋。固定版也保留當時所有相對連結的起點。

**待辦如何銜接。** 追有 43 項未勾。P5e-2 補證、P5e-3 剩餘提醒、K07 增量證據各增一項，K09 原三項已有離線結果，剩下的人工作業及次章採用合列一項。開與本機合計去重後為 44 項。原表中的 47 是較早的一次盤點。
已取得離線證據的部分不重排。無核取方塊的限制、停排項和觸發條件仍見施工追蹤。不同任務共用同一回執時，用量與成本只計一次。

### 從舊排程找回未結條件

| 舊稿位置 | 現行代號與差異 |
|---|---|
| 追 267、297～299、322～326，開 281、309～317、346～359 | P5e-1-01、P5e-2-01～04、P5e-3-01～06。未見初讀、逐段親閱、原稿獨立核對與交付版操作各留證據 |
| 追 653～677，開 686～710 | K01～K04 各兩項。K05 的錯配與補證限制另保留，沒有宣告整卷完成 |
| 追 693～710，開 726～748 | K06 四項、K07 三項、K08 兩項。小樣與離線核對不替代跨卷效果 |
| 追 720～722，開 755～761 | K09-01。逐角色預覽、中文查證與離線比較已做，真人查閱耗時、真人錯連及次章模型採用仍各自驗收 |
| 追 767～769，開 806～808 | K10c-01～03。按前文是否有可檢驗的用途選題 |
| 追 781～812，開 820～851 | GUI-H01、P5b-H01、P4e-H01、C05b-H01、E03a-01、V01-01 |
| 追 823～836，開 862～875 | P5d-01～03、X01、X02、X04。X03 停排 |

## 未發布的七次開發紀錄

本表描述取得證據的先後。原凍結稿、隔離副本和補譯候選各有自己的版本，不能把後來的修補算入原始盲評。

| 開發提交 | 這次確認了什麼 | 限制 |
|---|---|---|
| 95eb62c | P5e-2 回查 P5e-3 兩章，已採稿能對回同版雙查由 3 增為 5／12。另驗 K07～K09 的身分、授權和逐角色交付 | 另一批 19 份換稿雙退，按末稿是否與初稿相同為 13／6，按能否拆分修訂也是 13／6，兩組分類不能互換。只留一處草稿，缺整合稿核對 |
| dce83a0 | 現稿、退回候選與共享知識分開。核對 4 塊中 7 處，補一份同版依據至 6／12。副本匯出硬阻擋從 6 降至 0 | 仍要明確確認。模擬確認重開 108＋85 段。抽掉一筆身分複查回執，舊預檢即失效，3 塊重新受阻 |
| ae2fc42 | P0 共用指定範圍、逐處判定與整稿再查。P1 核對稱呼、施受和重複片語，P2 分清候選狀態。3 份局修共 10 處 | 六案實測新增 9 份回執、沿用 1 案。5 案有處理依據，餘案遺失先前的補正，漏掉因果仍整稿通過 |
| 82aaf64 | 在同一版現稿上合併相容修改，至多 6 處。六案回放辨識 7 項待核疑點，修正處、疑點與整稿分開核對 | 舊整稿判決不能推算各處都通過。重開和採用須重查依據 |
| f45aa49 | 已知位置的局修只補一句，保留 4 處舊修訂。兩輪各通過 5／5 處修改與 3／3 項疑點，三次共 108.10 秒 | 未驗無提示發現能力，未寫回原稿，未完成正式 GUI 自動採用 |
| 8548006 | 改前稿 13 段盲查。Hydrogen 放行，Astra 自行指出因果遺漏，兩次共 58.07 秒 | 單案觀察，不推估整書召回率 |
| e63360d | 以同一批回執重播跨段引句，保留完整原證，定位第 8 段，三次誤選前文都被攔下。51 項定向檢查通過 | 另 12 段未改，無新增模型呼叫。8 項正文提醒與 19 項知識尚待處理 |

## 正式交付與驗收

以下行號均取自「追」。沿革依功能歸類，逐日紀錄仍在追 1754～1830。

| 版本與工作 | 當時確認的範圍 | 查證 |
|---|---|---|
| 0.46.0，G0、A／B／C、G1、D、R06 | 原生四條任務、退場封存、接續預覽、閱讀器整合、章末、共用作者章標、審核狀態和升級回退。真人通過入口切換 | 追 1～213 · [正式交付](https://github.com/KamiTing/epub-translation/blob/bedca9a52dd2f7b71d3c4eee1e3b93a190aa0b20/docs/evaluations/2026-12-26-native-only/0.46.0.md) · [原生交接](https://github.com/KamiTing/epub-translation/blob/bedca9a52dd2f7b71d3c4eee1e3b93a190aa0b20/docs/evaluations/2026-12-26-native-only/README.md) |
| R01～R05 閱讀器、API-01～04、0.45.1 | 原位輸入、文件、保存、保護、就地工具。Gemini／Claude、Windows 認證、官方 API、分階段檔位。沿用仍驗完整性 | 追 45～199 · [試讀實驗](https://github.com/KamiTing/epub-translation/blob/bedca9a52dd2f7b71d3c4eee1e3b93a190aa0b20/experiments/reader/README.md) · [整合界線](https://github.com/KamiTing/epub-translation/blob/bedca9a52dd2f7b71d3c4eee1e3b93a190aa0b20/docs/evaluations/2026-12-26-native-only/rc7.md) |
| PRE-01～06、WPF-0～4、GUI-01～11 | 從舊版操作逐項移交到純核心、原生書庫、翻譯、訂正、試讀與系列工房 | 追 214～261、347～466、840～936 · [原生遷移](https://github.com/KamiTing/epub-translation/blob/bedca9a52dd2f7b71d3c4eee1e3b93a190aa0b20/docs/plans/2026-12-26-native-only/README.md) |
| P5a～P5e | 盲評、預讀、模型效益、檔位、讀者工時和後文採用。透過版本區別程式驗收與真人證據 | 追 262～346、467～606、774～839、1045～1080 · [實驗](../experiments/README.md) |
| 0.40.0，TC01～TC07 | 覆蓋、缺口、中文暫譯、查核、補譯、沿用、出版 | 追 937～1044 · [完整性](../architecture/04-review.md) |
| 0.38.0～0.39.2，K10b-1～11、K10a、K06、K09 | 依角色檢索、預算與證據補讀、同名定位、跨章稱呼及事實核對。K01～K10 的較大範圍試驗另計 | 追 607～773、1081～1209 · [系列知識](../architecture/02-knowledge.md) |
| 0.37.0、0.37.1，TW01～TW05、修正 A／B | 臺灣用語轉換、名稱保護、接續、頁面和預算 | 追 1227～1313 · [上下文](../architecture/03-translation.md) |
| 0.36.0 的 T01／T02、風險 R01／R02、M01，後續 P4 | 傳輸計量、分頁、疑點與鄰文、兩種定案方式、雙查基準 | 追 1210～1226、1314～1381 · [流程](https://github.com/KamiTing/epub-translation/blob/bedca9a52dd2f7b71d3c4eee1e3b93a190aa0b20/docs/evaluations/2026-12-14-workflow/README.md) · [P4](https://github.com/KamiTing/epub-translation/blob/bedca9a52dd2f7b71d3c4eee1e3b93a190aa0b20/docs/evaluations/2026-12-14-p4/README.md) |
| 0.33.0～0.35.0，D04、E02、E03b | 正文、記憶、出版分開。同工作跨卷接續、按卷匯出及不同工作檔逐檔確認 | 追 1382～1431 · [三項判定](https://github.com/KamiTing/epub-translation/blob/bedca9a52dd2f7b71d3c4eee1e3b93a190aa0b20/docs/evaluations/2026-12-14-products/README.md) · [跨卷](https://github.com/KamiTing/epub-translation/blob/bedca9a52dd2f7b71d3c4eee1e3b93a190aa0b20/docs/evaluations/2026-12-14-cross-volume/README.md) |
| 0.30.1～0.32.1，E01、P3a～d、A～F | 授權與交易、逐處失效、整輪對照與分流 | 追 1432～1496 · [沿用](https://github.com/KamiTing/epub-translation/blob/bedca9a52dd2f7b71d3c4eee1e3b93a190aa0b20/docs/evaluations/2026-12-13-reuse/README.md) · [六項修正](https://github.com/KamiTing/epub-translation/blob/bedca9a52dd2f7b71d3c4eee1e3b93a190aa0b20/docs/evaluations/2026-12-14-fix-0321/README.md) |
| 0.26.0～0.30.0，C02～C05、V03、H01～05、D01～03 | 版本對齊、記憶、場景、階層、獨立查核、局修、圖譜分批及 0.27.1 A～F | 追 1506～1520、1579～1628、1667～1698 · [歷史比對](https://github.com/KamiTing/epub-translation/blob/bedca9a52dd2f7b71d3c4eee1e3b93a190aa0b20/docs/plans/IMPLEMENTATION-AUDIT.md) |
| 0.18.0～0.25.0，A、F、B、V02、E00、C01 | 統一書稿、格式修復與分流、派送復原、整合修補與來源管理 | 追 1497～1505、1521～1581、1629～1666、1699～1753 · [版本歷程](https://github.com/KamiTing/epub-translation/blob/bedca9a52dd2f7b71d3c4eee1e3b93a190aa0b20/CHANGELOG.md) |

## 從早期規劃找到新位置

- **設 1～254、1754～2311**　首頁、閱讀、原生介面與重構。閱讀器舊節號 1.4、2.5、8.5、10.5 請搭配 [桌面與閱讀器](../architecture/06-desktop.md)、[保存、沿用和接續](../architecture/05-reuse.md)。
- **設 255～439**　內部書稿、五種範圍、原檔整理、插圖與出版結構，見 [格式與來源](../architecture/01-format.md)。
- **設 440～650、2570～2913**　原文、正確譯本及雙側來源、人物四層、K01～K10。規則見 [知識](../architecture/02-knowledge.md)，K10a／b／c 與 C05b 的證據見 [實驗](../experiments/README.md)。
- **設 651～1028**　角色、模型分工與知識選取，見 [翻譯](../architecture/03-translation.md)及 [連線](../architecture/07-providers.md)。
- **設 1029～1369**　兩道檢查、修正、風險分級及 TC 完整性，見 [審核](../architecture/04-review.md)。兩輪檢查報告的 F01～F06 對應 0.32.1-A～F，與格式轉換的 F01／F02 分開。
- **設 1370～1604**　沿用、撤回、跨卷、中斷、成本與隱私，見 [接續](../architecture/05-reuse.md)與 [派送](../architecture/07-providers.md)。
- **設 1605～1753、2312～2569**　TW05、D04、E03、P4、P5 量測與停止條件，見 [實驗](../experiments/README.md)。
- **設 2914～2958**　早期研究 03、11、12、14～18、20、23、34、36、38、56、58，12 月 5～15 日各版提案、節省前提、系列架構、可靠性、WPF 與模型實驗的原案對照。後續取捨查 [決策](../decisions/README.md)。

**0.32.1 對照**　A／F01 現稿依賴、B／F02 範圍外擴查、C／F03 修補政策接續、D／F04 共用讀取快照、E／F05 批次改名保護、F／F06 巢狀目錄。詳見設 1737～1753、追 1432～1448。

**舊代號有三種 R。** 0.36.0 的 R01、R02 是風險定位。原生閱讀器 R01～R06 是輸入到出版。更早的本機證據表用 R01～R13 索引下列交付。

| 本機早期索引 | 對應交付 |
|---|---|
| R01、R02、R03 | 單書四階段與續跑、系列匯入與獨立成品、0.18.0 TWBook v1 |
| R04、R05、R06 | 0.18.1 分卷操作、離線取窗基準、0.19.0 A01～A04 |
| R07、R08、R09 | F01 自動整理、B01 連續句群與讀音、B02 初譯通道 |
| R10、R11、R12、R13 | F02／V02／E00、B03、0.24.1-A～F、C01 |

新交付按版本補一列，附證據與限制。凍結稿、正文、讀者評語、憑證和備份維持本機保存。
