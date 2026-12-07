# TravelMemo｜完整配對回放

閱讀：[REPORT.md](REPORT.md)、[LITERATURE.md](LITERATURE.md)。延續上一輪 CONTRACT-v3.md，原封存不變。研究結論 No-Go，NLI 保留研究配置。
- paired.py：378筆本機配對回放及候選封存。
- nli_pilot.py、nli_r1.py、nli_r2.py：三版本機NLI開發驗證，原失敗結果保留。
- provider_replay.py：同候選包兩種護欄provider各378筆。
- inspect_failures.py：逐題追蹤。
- local/guarded-local/guarded-nli-results.json、各 summary、provider-differences.json：結果。
- nli-runtime.json：本機推論耗時，不是正式產品延遲。
[Redacted line: local or private operational detail.]
