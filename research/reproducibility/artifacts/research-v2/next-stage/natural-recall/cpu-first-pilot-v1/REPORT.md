# TravelMemo｜CPU-first 小型補強 A→B→C→D1
[Redacted line: local or private operational detail.]
## 1. 來源、選題與驗收
五個前期研究目錄的 manifest 雜湊均通過；沿用原始 Q0 暫定參照與 B20 原問句完全相同的 5 題（Q032、Q059、Q002、Q046、Q028），四類新增操作及直接控制。已知開發資料，非盲審。PROTOCOL.md 在實作及回放前保存 D1 4/5、無錯誤提案與執行錯誤、完整證據核對；D2/D3 仍保留先前提案門檻。只以既有標記在 unscored.json 保存後計分。事件 ID 集合命中不等於所有語意或自然語言回答正確。
## 2. A 語意契約
make_atoms 保留原 condition、角色及 cue；相同來源或明示事件花費、相同角色及數值、asserted、無 visit binding、數值來源出現在 cue 時才合併；保留 also_cue 與 compile_log。Q059 實際合併「花了七十元」與 price=70。不同金額、角色、每杯/事件總額不得合併。此為保守的局部正規化，不是通用語意等價系統；現有 cue/condition 在部分其他形狀仍可能需護欄與 schema 驗證，未做全面30題入口回歸。
## 3. B/C CPU-first 執行器
cpu_executor.py 為隔離原型。保持原 E5/BM25/RRF、K=5，封存 NEXT/位置掃描八跳。直接集合查詢採完整受限範圍掃描，未知不作否定，不能用 Top-K 宣稱 all。依賴請求只使用前請求唯一已支持的事件；無證據不任意挑選。多訪只支援兩次、明示 first date 與 next-day binding 的有限形狀；反向投影、前提確認、graded 探索有護欄但尚未證明廣泛能力。多訪正向自然題未成功；反向投影只有負向隔離測試，不聲稱已完成。多訪/集合中的描述性 cue、投影與選擇條件的區別、完整性仍待改進。保留未知及不支援。
[Redacted line: local or private operational detail.]
## 4. D1 回放
初版 Q059 KeyError: field（將 cue 當 condition）及測試 fixture 的 certainty 重複關鍵字；原程式與結果保留 initial-*。fix.py 修正、補回歸，另加前提形狀、visit count 與直接無謂詞護欄。修正後 17/17 測試通過，五題無執行錯誤。
| 問句 | 前輪 Q0 guarded-local | 本輪 | 原因 |
|---|---|---|---|
| Q032 | supported_proposal | supported_proposal（FR14-B04，命中） | 直接範圍及品項成功 |
| Q059 | insufficient_evidence | insufficient_evidence | 金額合併成功，正確錨點 FR03-B02 位於候選首位，但「看完老火車和轉盤機關」無詞面充分支持 |
| Q002 | unsupported | needs_clarification | 第一請求的攤位錨點未定位，第二請求依賴被正確攔下 |
| Q046 | unsupported | needs_clarification | OR 及完整範圍可進執行，騎車 scope／休息線索未充分驗證，不能宣稱集合完整 |
| Q028 | unsupported | needs_clarification | 兩次造訪日期綁定可進執行，漁港事件與所問景象辨認不足 |
[Redacted line: local or private operational detail.]
## 5. 決策
目前不應再用大量個案特規擴充規則。下一次若要繼續，先比較通用的局部原文證據片段/角色化屬性（含可選寫入時抽取）與既有 Luna 按需候選核對；後者需確認隱私與明確預算。保留本機零新增模型 baseline。重點不是再改資料集，而是獲得可泛化的自然語意匹配，區分定位線索與所問屬性、查詢條件和集合閉合性。若仍無收益，縮小產品承諾為有來源候選及澄清，而非強制回答複雜自然題。本輪不自動繼續擴大。
## 6. 參考與重現
延續 query-understanding-paired-v1/LITERATURE.md（33篇論文及模型卡）及 hardware-constrained-design-v1/DECISION.md。未新增文獻方法或重新核對所有舊書目；本輪只使用既有研究概念：TOP/QDMR 角色與依賴，FEVER/FActScore/ALCE/Sufficient Context 三值、原子證據、來源，BM25/E5/RRF 舊檢索。使用專案 .venv Python 執行 test_cpu.py、run_pilot.py，離線 E5；重跑使用新目錄，不覆寫封存。 
