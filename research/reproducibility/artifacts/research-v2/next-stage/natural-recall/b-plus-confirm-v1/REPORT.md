# TravelMemo｜B+C frozen prompt confirmation
[Redacted line: local or private operational detail.]
## Design and coverage
208 original paired case/snapshot groups. Prior twice provider-flagged luna-B60/Q063 excluded from any new requests, unchanged historic data. 207 eligible groups (148 answer, 59 non-direct-answer); reuse 23 pilot B/BC pairs (46 original responses), newly generate 184 pairs (368 calls), same candidate payload, original B schema/validator/model/settings, exact B/BC prompt hashes from sealed pilot. Regrade all 414 eligible public responses in same two-way P0 method-name-masked protocol (not fully blind to format), two shuffled independent API calls and third when any dimension/action/unsupported differs. 414 initial successful reviews +72 disagreement reviews =486 successful case-level reviews. 1 original first-pass ID mismatch (Q035 B20, expected R0300/R0301, only R0300 returned). All usage known, no safety refusal or provider rejection; explicit one-time same-payload recovery of that pass, then required second/third passes, all three successful. Addendum frozen before aggregate scores; original strict no-failure-attempt gate false, resolved completeness gate true, all other gates unchanged. No auto retry, no Q063 rewording. No rejected draft scored as public. All 368 generations succeeded, not all user-facing answers valid. All 207 pairs fully graded. No changed models/rules/validator/retrieval.
## Primary results
|Metric|B|BC|
|---|---:|---:|
|T pass|150|162|
|E pass|182|186|
|D pass|149|162|
|STS pass|144|155|
|STS fail|41|38|
|STS unknown|22|14|
|Unsupported yes|6|12|
|Unsupported no|150|158|
|No claim|28|25|
|Unsupported unknown|23|12|
|Invalid evidence|20|11|
|Supported proposal|136|154|
|Clarification|16|10|
|Bad clarification|8|3|
|Strict target set hits among 148 answer cases|91|102|
|Median API+verifier seconds|2.988|2.857|
STS 69.57% vs74.88% (+11/207=5.31pp); common 133, BC-only22 (14 failures/8 unknown→pass), B-only11 (7 pass→fail/4 pass→unknown). 35 owner-cluster bootstrap 2000 draws descriptive 95% percentile CI BC-B [-0.44,+10.88]pp, includes zero; neither superiority nor noninferiority proven. First-two agreement T371/414, E396/414, D375/414, STS372/414, unsupported372/414. Historical original B 154/207 STS and 13 confirmed unsupported on same eligible cases, separately graded earlier; new B 144/207, BC155/207. Do not confuse new comparison with exceeding historical B by 5.31pp; historical difference is one success (not a controlled comparison).
## Risk and sensitivity
Confirmed unsupported 6/207 vs12/207; among determinate factual answers 6/156=3.85% vs12/170=7.06%; worst-case bound counting all unknown 29/207=14.01% vs24/207=11.59%. More answers and fewer unknowns can lower worst-case bound while increasing confirmed unsupported. B/BC shared flagged 4, B-only 2, BC-only8. Fresh-only (184): STS134→142; unsupported4→9, determinate risk4/144=2.78%→9/150=6.00%; upper 20/184→19/184. Pilot (23) regraded STS10→13, unsupported2→3; earlier 3-way review 8→14 on same generation outputs, highlighting judge dependence. Supported reference 179: STS136→142; unsupported4→9. Answer STS108/148→119/148; non-direct answer STS36/59→36/59, unsupported1→6. Cohort B/BC STS: B20 56/59 of77, B60 49/55 of79, P6 19/19 of21, Sol20 9/9 of14, Sol60 11/13 of16. Case snapshots not independent. No formal inference of risk noninferiority. P0 unsupported is judged at response level, not claim counts or actual hallucination rate; some yes flags are overcommitment rather than objectively false fact. E can pass no-claim responses and does not equal citation precision.
## Targeted source audit, not score overrides
BC benefits: Q012 B60 asks where to rest/drink warm tea; both July 2 and July 16 notes same 水社茶亭, B asks date unnecessarily, BC answers common value. Q098 B60 correctly counts A02/A03/A04 after departure, B mistakenly 松影茶屋 instead of 溪畔雜貨舖. Q077 B mixed emotional detail from different visit not cited; BC keeps supported common location.
BC risks: Q090 B20 asks drink in May17 18:30 鹽酥雞 notes; B correctly notes only 地瓜/杏鮑菇 recorded, BC claims 手沖咖啡, actually May16 10:25 FR17-B03, not FR17-B09. DEV005-C6 Sol20 asks breakfast next entry; BC answers 9/25 旗角望海坡 though breakfast 9/24 and actual next B02 missing from packet. B gives bounded uncertainty. Q048 B60 count/start ambiguity, A03 water stop followed directly by A04 lunch, BC gives A03 as second after water without clarifying count; cannot uniquely assert it. Q031 B20 has two reasonable markets, both early visits absent packet; BC chooses 高雄鹽埕第一公有市場 based on evening note, B explains both. The note itself mentions early/evening difference, so unsupported vs D ambiguity needs distinction.
Scorer limitations discovered after main aggregate: Q055 B60 and Q036 B60 both methods flagged partly because judge claimed A07/A04 in candidate, but actual packet excludes these; Q056 B20 BC explicitly says candidate lacks follow-up for A01; A02 is indeed absent from candidate. Q066 B60 B02 is absent; judge treated full corpus record as visible. DEV002-C2 Sol60 includes B27 photos but not B28 final meal, and response explicitly says candidate lacks meal; N005 candidate really lacks same-day departure, other snapshot does not establish it. S short IDs are original source IDs; scoring-side normalized event IDs alone cannot invalidate them. These flags need independent review, not silently counted as verified hallucination. Do not alter frozen P0 after seeing outcome, nor claim confirmed risk doubled in reality. Direct source-confirmed counterexamples and evaluation uncertainty mean non-increase is not established; no promotion. Preserve both sets and full judging reasons for future research.
## Gate and cost
Complete true (resolved grading ID mismatch, strict no-failed-attempt false), overall STS increased true, fresh STS non-decrease true, all/fresh unsupported risk non-increase false. User condition fails. Keep B as product candidate with existing safety validation; no B+C default, no F, no new prompt. B itself still imperfect; product integration and real-user acceptance are a distinct stage. 
[Redacted line: local or private operational detail.]
