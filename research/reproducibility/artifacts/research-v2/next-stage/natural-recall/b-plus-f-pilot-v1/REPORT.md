# B+C+F final small paired pilot
2026-12-02. Frozen B architecture, BC prompt, BCF prompt, retrieval packets, Response schema and deterministic verifier. No changes to original B/BC 48 responses or previous run manifests. Q063 excluded from all new API calls because the prior identical request was flagged twice. 23 of 24 original diagnostic case/snapshot groups; not representative of full 208. F increment adds recall cue / required condition / requested fact distinction and necessary source grounding, no schema or additional runtime calls.
## API diagnosis
[Redacted line: local or private operational detail.]
## Comparison
Same 23 cases, 69 published responses (46 original B/BC +23 BCF); anonymized method labels, two shuffled rating passes each, 17 cases with at least one disagreement received third pass; per-dimension majority and unresolved if no consensus. 63 successful judge calls, 3 local preflight rejections not billable HTTP requests. Same-model AI review, not independent human gold. Original single-pass/offline results remain separate.
|Metric|B|BC|BCF|
|---|---:|---:|---:|
|T pass|9|14|13|
|E pass|16|21|19|
|D pass|8|14|13|
|STS pass|8|14|13|
|STS fail|9|7|8|
|STS unresolved|6|2|2|
|Unsupported yes|2|1|2|
|Unsupported no|11|18|18|
|No claim|4|2|0|
|Unsupported uncertain|6|2|3|
|Invalid evidence|6|2|3|
|Bad clarify|1|0|0|
|Median API + verifier sec|2.008|2.070|2.009|
STS 34.78/60.87/56.52%. BC versus B seven gains (4 fail and 3 unknown), one loss; seven common successes. BCF versus BC two gains (1 fail and 1 unknown), three losses (2 fail and 1 unknown), 11 common successes. Bounds treating all unknowns as pass: B 8–14, BC 14–16, BCF 13–15; not a statistically established superiority. Unsupported among determinate factual assertions 2/13,1/19,2/20; denominators differ, small n, judge uncertainty. Strata STS B/BC/BCF: F_unique 2/3/2 of6; C_advantage 2/3/4 of6; B_unsupported 1/3/2 of5; B_success_control 3/5/5 of6. One draw per prompt; not same as historical 74% overall baseline or independent holdout.
## F effects
Gains: Q095 B20 explicitly gives condition-specific Hualien/Taitung starts (B and BC choose Hualien only); Q091 B60 Hualien station earliest record, both B/BC invalid evidence. Losses: Q011 B20 BCF mentions correct 水社月台 but concludes cannot confirm due to city granularity (D/T failed); DEV006-C1 BCF draft correct store but deterministic check fails, no published answer (STS failed); DEV006-C4 BCF draft correct store but wrong contextual event and failed check, no published answer (STS unresolved). Q064 BCF claims neighboring events only camp preparation despite missing next-event record, unsupported. Q033 B20 all three still select one date despite two trips. These are observed response differences, not proof the F prompt causally produced each error.
## Decision
[Redacted line: local or private operational detail.]
## Cost
23 new generations +63 new successful ratings =86 HTTP requests; no new unknown usage. This increment $0.10601336 conservative ledger, 609689 input/37558 output. Total pilot 151 requests (2 prior unknown charged reservations), $0.16511395 committed/$0.50 ceiling, $0.14970399 measured at conservative rates, 870996 verified input/50481 output. Local preflight failures not included as HTTP calls. Prior runs untouched.
