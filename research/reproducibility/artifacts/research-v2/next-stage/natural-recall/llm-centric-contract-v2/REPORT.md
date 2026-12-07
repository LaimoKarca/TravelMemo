# TravelMemo｜AI 與 Query Executor 協作契約 v2
2026-12-02。D1仍不通過；保留直接Luna為重要基線，下一步應簡化混合架構與修正語意契約，不全面擴大。原型與事後修正均未改正式產品、不部署、不新增常駐模型。

## 1. 固定實驗設計
五個既有B20合成開發題Q032/Q059/Q002/Q046/Q028，每人20筆足跡，共100筆。前期封存及題目原文核對，資料synthetic=true，不使用真實私人手記。L0沿用已封存規則基線；L1固定暫定Q0＋新版Luna證據＋typed executor；L2新Luna解析＋新版證據＋同executor；L3直接Luna＋來源選擇式回答。L1/L2/L3模型見同owner全20筆，混合執行器仍受RRF K5及8跳等約束，因此非同最終候選集或圖譜消融；不推論GraphRAG因果貢獻。Q0為AI暫定參照非完美oracle。先存未評輸出再讀標記，已知開發資料非獨立測試。語意審查由當前ChatGPT依原文進行，非獨立標註。
D1預設門檻至少4/5完整必要語意且事件集合命中、無錯誤提案、無執行錯誤。事件ID完全命中只是必要條件，未達不執行D2/D3。

## 2. 協作契約 v2
- 單一對外 atom ID，保留request ID與原角色；來源由程式切分句/分句、固定source ID、字元位置、事件版本與全事件SHA-256；模型選來源而非重打引句。不存在、重複、跨事件非scope、過期或非法投影拒絕。Luna投影非metadata的原文片段，程式投影地點、日期、城市、事件ID；直接Luna由每個回答part的target sources推導事件ID。
- scope.activity允許同owner/trip/date、兩個位置內且Engine.path存在的跨事件引用，其他條件仍須同事件。原始v2路徑檢查實際接受NEXT或有連續位置的fallback，未硬性要求NEXT；後續須收緊或明訂位置fallback，不宣稱已完成嚴格圖邊校驗。Q046實際模型未引用相鄰騎行句，仍不算完整scope證據。
- 集合/多訪target新增not_recorded：模型明列已讀但未發現符合選擇條件的有限紀錄；未回傳維持unknown。內部將not_recorded映射為候選排除(CON)，保留record_state及完整notes片段，不可在最終呈現為世界事實被反駁；未經獨立校準。日期及數值仍由程式核對。
- 多訪list/compare及date.next_day等價編譯；原問題與計畫覆蓋由Luna自查，不等於獨立檢核。17項離線測試通過，包含上一輪錯誤輸出仍拒絕，不事後猜測ID。所有模型輸入與輸出保存。

## 3. 真實模型回放結果
| 題目 | L0 | L1 v2 | L2 v2 | L3 v2 |
|---|---|---|---|---|
| Q032 | 命中 | 命中 | unsupported | 命中 |
| Q059 | 缺證 | 命中 | 命中 | 命中 |
| Q002 | 澄清 | 命中 | 命中 | 命中 |
| Q046 | 澄清 | 命中（scope來源不足） | unsupported | 命中（scope來源不足） |
| Q028 | 澄清 | 澄清 | 澄清 | 命中 |
上一輪L0/L1/L2/L3=1/2/3/4除以5；本輪=1/4/2/5除以5。四組均沒有與既有標記不符的supported_proposal，無execution_error，L2兩題unsupported。L1提升2題、L2少1題、L3提升1題。小樣本、多次迭代開發案例、不同新模型取樣輸出及輸入提示，不能將全部差異單獨歸因於契約；不能宣稱安全率、泛化或正式答對率。
上一輪6筆原子判定因ID/非逐字引用拒絕；本輪0筆原子拒絕、4筆額外/不合法投影拒絕（兩個place_name、event_details、activity）。不同輸出形狀，不能直接比較總錯誤率。四筆多為非所需或程式負責的投影，不影響相應已有正確metadata提案。

## 4. 逐題分析
Q032：L1與L3定位FR14-B04鹽埕牛肉麵房，L3所述2025-02-16 12:00與原metadata一致。L2將「有點想不起來」變成target.memory_confidence tentative條件，舊compile拒絕；另將高雄旅程變成city限制，未保留旅程語意。應分開使用者記憶信心、事件本身不確定性及旅程範圍，不將任意tentative刪除。
Q059：L1/L2/L3正確FR03-B03；L2本輪保留彰化旅程scope。L3表述「點了一杯紅茶，花了七十元」符合原文，不推定喝完。錨點是FR03-B02老火車/轉盤機關。定位相容性不等於證明使用者完成整個參觀。
Q002：L1/L2及L3完整命中FR11-A04和FR11-A05。L1/L2投影半份蝦仁肉圓與魚皮湯、沿水池散步看孩子追水花、找陰影坐下及午後感受的實際手記；不再只回category「景點」。L3答案文字與兩目標來源ID一致，但參照永樂市場只有地點日期時間，未引用逛攤位n1；需將完整來源鏈另行核對。
Q046：L1同日五筆完整掃描，模型將其他四筆target排為not_recorded，找到FR05-B08補水休息處。其scope.activity理由稱有同日相鄰騎行脈絡，但source IDs只列FR05-B08.n1（補水），未列FR05-B07.n1（前鎮河岸自行車道騎行），因此即使事件集合正確，scope證據未完整；L3同樣只引用休息處，未附騎行脈絡。L2對NONE建立anchor「5月17日騎車途中」，無法編譯；不能直接刪除錨點，須將活動期間和日期明確轉scope。not_recorded的四筆判定與本開發資料相容，但未獨立校準。
Q028：L3正確兩次白礁漁港FR18-A05/A06，時間及內容均有source IDs。L2已能編譯MULTI_VISIT，但原執行器選定visit後仍把binding送給底層metadata condition，回傳visit-relative binding unsupported，造成日期unknown。不是模型找不到事件。

## 5. 零API事後修正（與原回放分離）
binding_replay.py以BoundHybrid修正：只有MULTI_VISIT中已選定visit_1/visit_2的具體metadata條件才消耗binding，未解析next_day不移除；保留原binding於trace。完全重建並比對原模型可見packet，不改任何Luna輸出、原始程式或分數，僅重播兩個多訪配置。L1仍需澄清（首日其他候選未判讀），L2由澄清變為正確提案FR18-A05/A06，完整兩次景象原文投影，日期及時段通過確定性驗證，故L2事後開發回放3/5（原始實測2/5不變），無額外API。修正未全面驗證其他多訪形狀。
D1：L1 4/5事件命中但Q046缺範圍證據；L2原2/5，修正後3/5；L3 5/5事件命中但Q046及Q002必要參照來源不足。不可宣稱4/5完整且有充分證據，故No-Go。D2/D3 not_run，不擴大全部資料。

## 6. 成本與硬體
[Redacted line: local or private operational detail.]

## 7. 下一步（尚未執行）
已經取得兩個值得區分的訊號：固定參照的語意證據+執行器可達4/5事件命中；直接Luna在小而完整上下文可達5/5。複雜typed parser仍帶來額外錯誤及兩次API負擔，不宜無限疊加IR規則。建議下一輪先比較「RRF/圖譜取證→Luna直接帶來源回答→程式驗證確定性條件/引用/權限」的精簡混合架構，與現有L2在相同有界候選包比較；複雜時間/集合才動用最小typed操作，不要求每題都經重型Query Plan。保留證據鏈（跨事件需真實引用各段）及缺證澄清；將記憶信心獨立、活動scope與時間範圍型別修好、嚴格圖邊或明示位置fallback，建立少量既有未參與修正題及反例測試。先驗收小型案例再D2/D3，禁止全面生成/擴大及正式部署。
文獻沿用HPE、ALCE、QDMR、FEVER、FActScore，新增查核HotpotQA及QASPER；詳LITERATURE.md。