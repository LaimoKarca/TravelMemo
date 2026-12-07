from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date, time
from itertools import combinations, pairwise
import re

from p6_common import BOOLEAN, STRING, WORK, Ledger, StopStudy, array, object_schema, read, write
from experiments.recall_v3_corpus import LOW_OVERLAP, NEAR_DUPLICATE, _normalize, _overlap
from pipeline import HOP_WORDS, exact_date, rare_bigrams


PRIORITY = {"Q018", "Q019", "Q065", "Q068", "Q079"}
SOURCE = WORK / "formal-v1"
P5 = SOURCE / "p5-audit/v1/candidate"
OVERLAY = WORK / "p51-repair-v1/review-overlay.json"
BANDS = ("20", "60")
TASK_MAP = {
    "direct": "direct", "adjacent": "adjacent", "exact_hop": "exact_hop",
    "first_matching": "first_matching", "conditional_after": "temporal_match",
    "temporal_match": "temporal_match", "temporal_range": "temporal_range",
    "associative": "associative", "comparison": "comparison", "attribute_query": "attribute_query",
    "premise": "premise", "clarify": "clarify",
}
DECISIONS = {"answer", "clarify", "insufficient", "correct_premise"}
TEMPORAL = {"adjacent", "exact_hop", "first_matching", "temporal_match", "temporal_range"}
LOCAL_DATE = re.compile(r"(?:\d{1,2}|[一二三四五六七八九十]+)\s*月\s*(?:\d{1,2}|[一二三四五六七八九十廿]+)\s*[日號号]")


def fail(condition, message):
    if not condition:
        raise ValueError(message)


def corpus_index(corpus, *, strict=True):
    trips = {row["id"]: row for row in corpus["trips"]}
    events = {row["id"]: row for row in corpus["events"]}
    edges = {(row["from_id"], row["to_id"]) for row in corpus["edges"]}
    fail(len(trips) == len(corpus["trips"]) and len(events) == len(corpus["events"]), "重複手記或足跡 ID")
    fail(len(edges) == len(corpus["edges"]), "重複 NEXT")
    groups = defaultdict(list)
    owners = defaultdict(list)
    for row in events.values():
        trip = trips.get(row["trip_id"])
        fail(trip and trip["owner_id"] == row["owner_id"], f"足跡歸屬錯誤 {row['id']}")
        fail(date.fromisoformat(trip["start_date"]) <= date.fromisoformat(row["date"])
             <= date.fromisoformat(trip["end_date"]), f"日期超出手記 {row['id']}")
        if row["time"]:
            time.fromisoformat(row["time"])
        groups[row["trip_id"]].append(row)
        owners[row["owner_id"]].append(row)
    expected = set()
    for rows in groups.values():
        rows.sort(key=lambda row: row["position"])
        fail([x["position"] for x in rows] == list(range(len(rows))), "位置不連續")
        fail(all(left["date"] <= right["date"] for left, right in pairwise(rows)), "日期與位置衝突")
        if strict:
            fail(all(not left["time"] or not right["time"] or left["date"] != right["date"]
                     or left["time"] <= right["time"] for left, right in pairwise(rows)), "時間與位置衝突")
        expected.update((left["id"], right["id"]) for left, right in pairwise(rows))
    fail(edges == expected, "NEXT 與手記順序不一致")
    return events, edges, owners


def validate_label(label, owner, index):
    events, edges, _ = index
    fields = ("anchors", "answers", "alternatives", "evidence", "identifiable_entity_ids")
    for key in fields:
        ids = label.get(key, [])
        fail(len(ids) == len(set(ids)), f"{key} 有重複足跡")
        fail(all(x in events and events[x]["owner_id"] == owner for x in ids), f"{key} 有無效或越權足跡")
    fail(label.get("decision") in DECISIONS, "未知回答決策")
    fail(label.get("direction") in {"next", "prev", "none", "ambiguous"}, "未知時間方向")
    answers = set(label.get("answers", ()))
    anchors = set(label.get("anchors", ()))
    if label["decision"] in {"answer", "correct_premise"}:
        fail(bool(answers), "可回答題缺少答案")
    if label["decision"] in {"clarify", "insufficient"}:
        fail(not answers, "非回答題不得使用候選冒充正式答案")
    direction = label["direction"]
    paths = label.get("paths", [])
    for path in paths:
        fail(len(path) >= 2 and len(set(path)) == len(path) and path[0] in anchors and path[-1] in answers,
             "路徑、錨點或目標不一致")
        fail(direction in {"next", "prev"}, "路徑未指定方向")
        ordered = path if direction == "next" else path[::-1]
        fail(all(pair in edges for pair in pairwise(ordered)), "路徑未逐邊通過 NEXT")
        start, end = label.get("range_start"), label.get("range_end")
        when = events[path[-1]]["date"]
        fail((not start or start <= when) and (not end or when <= end), "目標超出日期範圍")
    for source in label.get("quotes", []):
        row = events.get(source["event_id"])
        fail(row and row["owner_id"] == owner and bool(source["quote"].strip()) and
             any(source["quote"] in str(row.get(field, ""))
                 for field in ("place_name", "city", "date", "time", "notes")), "引用不存在於同旅人手記")
    return label


def _evidence_ids(label):
    return list(dict.fromkeys(item if isinstance(item, str) else item["id"]
                              for item in label.get("evidence", ())))


def normalized_label(label):
    result = deepcopy(label)
    result["evidence"] = _evidence_ids(label)
    result.setdefault("alternatives", [])
    result.setdefault("identifiable_entity_ids", result.get("answers", []))
    result.setdefault("supported_facts", [])
    return result


def lexical_profile(text, label, index, owner):
    events, _, owners = index
    here = owners[owner]
    source_ids = list(dict.fromkeys(label.get("anchors", []) + label.get("answers", [])))
    if not source_ids:
        source_ids = label.get("identifiable_entity_ids") or label.get("evidence", [])
    norm = _normalize(text)
    names = sorted({name for row in here for name in (row["place_name"], *row.get("aliases", []))
                    if _normalize(name) and _normalize(name) in norm})
    sources = [events[key] for key in source_ids if key in events]
    source_set = set(source_ids)
    overlaps = {row["id"]: _overlap(text, row["notes"]) for row in here}
    rare = rare_bigrams(text, sources, here)
    source_max = max((overlaps[row["id"]] for row in sources), default=None)
    spans = sorted({norm[i:i+6] for row in sources for i in range(max(0, len(norm)-5))
                    if norm[i:i+6] in _normalize(row["notes"])})
    partial = sorted({name for row in here for name in [row["place_name"]]
                      if len(_normalize(name)) >= 6 and _normalize(name) not in norm and
                      any(_normalize(name)[j:j+5] in norm for j in range(len(_normalize(name))-4))})
    anchor_first = max((overlaps[key] for key in label.get("anchors") or source_ids), default=None)
    return {
        "names": names, "precise_date": exact_date(text) or bool(LOCAL_DATE.search(text)),
        "specified_hop": bool(HOP_WORDS.search(text)), "source_max": source_max, "p5_anchor_first_max": anchor_first,
        "competing_max": max((score for key, score in overlaps.items() if key not in source_set), default=None),
        "rare_bigrams": rare, "shared_six_character_spans": spans, "partial_name_cues": partial,
        "low_overlap": anchor_first is not None and anchor_first <= LOW_OVERLAP,
    }


def core_reasons(label, profile, semantic):
    return [reason for failed, reason in (
        (label["decision"] != "answer", "nonanswer_decision"),
        (not label.get("anchors") or not any(len(path) >= 3 for path in label.get("paths", ())), "nonadjacent_path_missing"),
        (not profile["low_overlap"], "overlap_above_limit_or_missing"),
        (bool(profile["names"]), "explicit_place"),
        (profile["precise_date"], "explicit_date"),
        (profile["specified_hop"], "explicit_hop"),
        (not semantic.get("natural"), "naturalness_unconfirmed"),
        (not semantic.get("sufficient"), "source_support_unconfirmed"),
        (not semantic.get("temporal_required"), "temporal_requirement_unconfirmed"),
        (not semantic.get("unique_scope"), "unresolved_scope"),
        (bool(semantic.get("lexical_leak")), "identifying_fragment"),
    ) if failed]


def source_inputs():
    cases = read(P5 / "cases.json")
    overlay = {row["blind_id"]: row for row in read(OVERLAY)["records"]}
    originals = {row["case_id"]: row for row in read(SOURCE / "questions.json")}
    corpora = {band: read(SOURCE / f"corpus{band}.json") for band in BANDS}
    indexes = {band: corpus_index(corpora[band], strict=False) for band in BANDS}
    fail(len(cases) == len(originals) == 100 and len(overlay) == 53, "Luna 稽核輸入數量錯誤")
    for row in cases:
        fail(originals[row["case_id"]]["query_text"] == row["query_text"], "原題與盲審映射不一致")
        if row["blind_id"] in overlay:
            fail(overlay[row["blind_id"]]["case_id"] == row["case_id"], "P5.1 映射不一致")
    fail(all(indexes["60"][0].get(key) == row for key, row in indexes["20"][0].items()), "B20 事件並非 B60 子集")
    return cases, overlay, corpora, indexes


REVIEW_ROW = object_schema(
    id=STRING, query=STRING, status={"type": "string", "enum": ["affirm", "wording_only", "pending"]},
    reason=STRING, natural=BOOLEAN, sufficient=BOOLEAN, temporal_required=BOOLEAN,
    unique_scope=BOOLEAN, lexical_leak=BOOLEAN,
)
REVIEW_SCHEMA = object_schema(rows=array(REVIEW_ROW))


def _review_request(items, *, priority):
    instructions = (
        "複核 P5.1 五題的問句、原始紀錄與候選裁決。"
        if priority else "複核 Luna 的待裁決題。語意和證據相同時，可用 wording_only 改善繁體中文口語。"
    )
    return {"task": instructions + (
        "判斷自然度、證據充分性、是否需要時間順序、範圍是否可裁決、原文是否直接定位。"
        "affirm 維持給定問句與兩份既有標記，wording_only 只能提出等義改寫，"
        "兩種快照有標記衝突、參照不明或候選不足以判斷就用 pending 並指出爭議。"
        "有合理澄清決策可以 affirm。勿聲稱已得到作者確認。query 回傳採用的完整問句。"
    ), "items": items}


def _packet(row, draft, indexes):
    owner = row["owner_id"]
    evidence = {}
    for band in BANDS:
        label = draft["bands"][band]
        events, _, owners = indexes[band]
        ids = set(label.get("anchors", []) + label.get("answers", []) + label.get("alternatives", []) +
                  label.get("identifiable_entity_ids", []) + _evidence_ids(label))
        contexts = [item for item in owners[owner] if item["id"] in ids]
        if band == "60":
            contexts = [item for item in contexts if item["id"] not in indexes["20"][0]]
        evidence[band] = {"label": {key: label.get(key) for key in
                                    ("decision", "anchors", "answers", "alternatives", "direction", "clarification")},
                          "sources": [[item[key] for key in ("id", "date", "time", "place_name", "category", "notes")]
                                      for item in contexts]}
    return {"id": row["blind_id"], "query": draft["query_text"], "original": row["query_text"],
            "issue": row["judgment"]["note"], "action": row["judgment"]["action"], "bands": evidence}


def _fix_overlap(a, b):
    if a == b:
        return True
    return _overlap(a, b) >= NEAR_DUPLICATE


def request_rows(root, stage, key, request, schema, validate):
    from sol_runner import SolRunnerError

    ledger = Ledger(root)
    checkpoint = root / "stage-data" / f"{stage}-{key}.json"
    if (root / "stopped.json").exists():
        raise StopStudy("研究已觸發停止條件")
    if checkpoint.is_file():
        return validate(read(checkpoint))
    seen = [row for row in ledger.records() if row["stage"] == stage and row["batch"] == key]
    previous_errors = []
    for row in reversed(seen):
        saved = ledger.log / f'{row["attempt"]:02}' / "runner/output.json"
        if saved.is_file():
            try:
                output = read(saved)
                result = validate(output)
                write(checkpoint, output)
                return result
            except ValueError as error:
                previous_errors.append(str(error))
    while len(seen) < 2:
        packet = {**request, **({"repair_only": previous_errors} if seen and previous_errors else {})}
        try:
            output = ledger.call(stage, key, packet, schema)
            result = validate(output)
            write(checkpoint, output)
            if (root / "stopped.json").exists():
                raise StopStudy("已保存第 25 次結果，研究停止")
            return result
        except (ValueError, SolRunnerError) as error:
            previous_errors.append(str(error))
            seen = [row for row in ledger.records() if row["stage"] == stage and row["batch"] == key]
    return None


def validate_review(value, expected):
    rows = {row["id"]: row for row in value["rows"]}
    fail(len(rows) == len(value["rows"]) and set(rows) == set(expected), "複核回覆題號不一致")
    for key, row in rows.items():
        if row["status"] == "affirm":
            fail(row["query"] == expected[key], f"{key} 務必照錄 affirm 問句")
        fail(bool(row["reason"].strip()) and bool(row["query"].strip()), f"{key} 缺少複核說明")
    return rows


def draft_for(row, overlay):
    proposal = overlay.get(row["blind_id"], {}).get("proposal", {})
    if proposal.get("query_text") and proposal.get("bands"):
        return {"query_text": proposal["query_text"], "bands": proposal["bands"], "proposed": True}
    return {"query_text": row["query_text"], "bands": {band: row["bands"][band]["label"] for band in BANDS},
            "proposed": False}


def _pilot_accepts(blind_id, draft, indexes, owner):
    for band in BANDS:
        label = normalized_label(draft["bands"][band])
        # P5.1's citations are directly traceable note excerpts and conditional paths stay with the proposal.
        validate_label(label, owner, indexes[band])
        for anchor, path in draft["bands"][band].get("conditional_paths_after_clarification", {}).items():
            events, edges, _ = indexes[band]
            fail(path and path[0] == anchor and all(key in events and events[key]["owner_id"] == owner for key in path)
                 and all(edge in edges for edge in pairwise(path)), "條件路徑錯誤")
    return blind_id


def prepare_pilot(root):
    cases, overlay, _, indexes = source_inputs()
    rows = []
    for row in sorted(cases, key=lambda item: item["blind_id"]):
        if row["blind_id"] not in PRIORITY:
            continue
        draft = draft_for(row, overlay)
        _pilot_accepts(row["blind_id"], draft, indexes, row["owner_id"])
        rows.append({**_packet(row, draft, indexes), "proposal": draft,
                     "original_author_review": row["a"], "quality": {
                         band: lexical_profile(draft["query_text"], draft["bands"][band], indexes[band], row["owner_id"])
                         for band in BANDS}})
    write(root / "luna/pilot-structural.json", rows)
    return rows


def run_pilot(root):
    rows = prepare_pilot(root)
    keep = {row["id"]: row["query"] for row in rows}
    return request_rows(root, "pilot", "five", _review_request(
        [{key: row[key] for key in ("id", "query", "original", "issue", "action", "bands")} for row in rows],
        priority=True), REVIEW_SCHEMA, lambda value: validate_review(value, keep))


def _baseline_semantic(row):
    author = row["a"]["label"]
    return {
        "natural": int(author["naturalness"]) >= 4 and int(author["clarity"]) >= 4
                    and author["algorithmic_wording"] != "yes",
        "sufficient": row["judgment"]["grade"] == "PASS",
        "temporal_required": all(
            label["reference_operator"] in TEMPORAL | {"conditional_after"} and bool(label["anchors"])
            for label in (item["label"] for item in row["bands"].values())
        ),
        "unique_scope": row["judgment"]["grade"] == "PASS",
        "lexical_leak": False,
    }


def _decision_flags(row, label, profile):
    reference = label.get("reference_operator", label.get("task"))
    return {
        "intent": reference, "decision": label["decision"], "explicit_place": bool(profile["names"]),
        "precise_date": profile["precise_date"], "low_overlap": profile["low_overlap"],
        "nonadjacent_target": any(len(x) >= 3 for x in label.get("paths", [])),
        "one_answer": len(label.get("answers", [])) == 1, "paired": row["paired"],
        "source_fact_supported": label.get("evidence_sufficient") == "yes",
        "similar_visits": row["stratum"] == "similar_visits",
    }


def review_remaining(root, cases, overlay, indexes):
    batches = defaultdict(list)
    for row in sorted(cases, key=lambda item: item["blind_id"]):
        blind_id = row["blind_id"]
        if blind_id in overlay and blind_id not in PRIORITY:
            batches[overlay[blind_id]["group"]].append(_packet(row, draft_for(row, overlay), indexes))
    reviews = {}
    for group, packets in sorted(batches.items()):
        try:
            result = request_rows(root, "revision", group, _review_request(packets, priority=False), REVIEW_SCHEMA,
                                  lambda value: validate_review(value, {row["id"]: row["query"] for row in packets}))
        except StopStudy:
            if (root / "stopped.json").exists():
                raise
            # The Luna ceiling preserves the independent dataset allocation.
            break
        reviews.update(result or {})
    return reviews


def build_revision(root, *, use_model=False):
    cases, overlay, _, indexes = source_inputs()
    pilot_path = root / "stage-data/pilot-five.json"
    if use_model and not pilot_path.is_file():
        run_pilot(root)
    reviews = {}
    if pilot_path.is_file():
        reviews.update({row["id"]: row for row in read(pilot_path)["rows"]})
    if use_model:
        reviews.update(review_remaining(root, cases, overlay, indexes))
    else:
        for path in sorted((root / "stage-data").glob("revision-*.json")):
            reviews.update({row["id"]: row for row in read(path)["rows"]})
    rows, bands = [], {band: {"questions": [], "labels": {}} for band in BANDS}
    for row in sorted(cases, key=lambda item: item["blind_id"]):
        key = row["blind_id"]
        draft = draft_for(row, overlay)
        review = reviews.get(key)
        text = review["query"] if review and review["status"] == "wording_only" else draft["query_text"]
        semantic = review or _baseline_semantic(row)
        issues = []
        if review and review["status"] == "pending":
            issues.append("AI 語義複核仍有爭議")
        if not review and key in overlay:
            issues.append("待語義複核")
        output = {"blind_id": key, "original_case_id": row["case_id"], "original_query": row["query_text"],
                  "query": text, "owner_id": row["owner_id"], "original_grade": row["judgment"],
                  "author": row["a"], "semantic_review": semantic, "author_confirmed_new_revision": False,
                  "proposal": overlay[key]["proposal"] if key in overlay else None, "bands": {}}
        for band in BANDS:
            label = normalized_label(draft["bands"][band])
            validate_label(label, row["owner_id"], indexes[band])
            profile = lexical_profile(text, label, indexes[band], row["owner_id"])
            original_flags = row["bands"][band].get("core_exclusions", [])
            core = core_reasons(label, profile, semantic)
            scoreable = not issues and (row["judgment"]["grade"] == "PASS" or bool(review))
            reasons = [*core, *([] if scoreable else ["unresolved_revision"])]
            output["bands"][band] = {
                "label": label, "legacy_label": row["bands"][band]["label"],
                "source_receipt": row["bands"][band]["receipt"], "lexical": profile,
                "facets": _decision_flags(row, label, profile), "previous_core_exclusions": original_flags,
                "core_exclusions": reasons, "scoreable": scoreable, "issues": issues,
            }
            if scoreable:
                public = {field: row[field] for field in ("owner_id", "stratum", "scenario_id", "paired")}
                bands[band]["questions"].append({**public, "case_id": key, "query_text": text,
                                                "filters": {}, "context": None})
                bands[band]["labels"][key] = {**label, "facets": output["bands"][band]["facets"],
                                              "core": not reasons}
        rows.append(output)
    chosen = Counter("修訂" if x["query"] != x["original_query"] else "原句" for x in rows
                     if all(x["bands"][band]["scoreable"] for band in BANDS))
    novel_cores = {band: [key for key, label in bands[band]["labels"].items() if label["core"]] for band in BANDS}
    audit = {
        "total": len(rows), "question_results": dict(chosen), "pending": len(rows) - sum(chosen.values()),
        "valid_by_band": {band: len(bands[band]["questions"]) for band in BANDS},
        "core_by_band": novel_cores,
        "original_core_25": [
            {"id": row["blind_id"], "core_structural_changes": {
                band: row["bands"][band]["core_exclusions"] for band in BANDS
            }, "wording_repairable": row["blind_id"] in overlay and
               overlay[row["blind_id"]]["group"] in {"wording", "priority"},
             "counterfactual_edit_not_authorized": bool(any(
                 {"explicit_date", "nonadjacent_path_missing"} & set(row["bands"][band]["core_exclusions"])
                 for band in BANDS))}
            for row, raw in zip(rows, sorted(cases, key=lambda item: item["blind_id"]))
            if raw["stratum"] == "no_name_low_nonadjacent"
        ],
        "near_duplicates": [
            [left["blind_id"], right["blind_id"], similarity] for left, right in combinations(rows, 2)
            if (similarity := _overlap(left["query"], right["query"])) >= NEAR_DUPLICATE
        ],
        "pilot": {"total": 5, "semantically_scoreable": sum(
            row["blind_id"] in PRIORITY and all(row["bands"][band]["scoreable"] for band in BANDS) for row in rows),
            **Ledger(root).summary()},
    }
    return rows, bands, audit


def save_revision(root, *, use_model=False, provisional=False):
    rows, bands, audit = build_revision(root, use_model=use_model)
    output = root / "luna" / ("provisional" if provisional else "revision")
    write(output / "quality.json", audit)
    write(output / "cases.json", rows)
    for band in BANDS:
        write(output / f"questions{band}.json", bands[band]["questions"])
        write(output / f"labels{band}.json", bands[band]["labels"])
    return audit
