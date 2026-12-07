"""Audit existing labels. The retrieval implementation is never used to infer a label."""

from collections import Counter
from copy import deepcopy
from itertools import pairwise
from pathlib import Path
import sys
import unicodedata

HERE = Path(__file__).resolve().parent
P6 = HERE.parent / "p6-v1"
OUTPUT = HERE / "recovery/v2"
sys.path.insert(0, str(P6))
from p6_common import read, write
from p6_data import corpus_index, validate_label, lexical_profile, core_reasons
from p6_new import _label_rows, _slots


def name_key(value):
    return unicodedata.normalize("NFKC", value).strip().casefold()


def map_reference(value, owner, index):
    events, _, owners = index
    if value in events:
        if events[value]["owner_id"] == owner:
            return value
        raise ValueError("足跡屬於其他旅人")
    matches = {
        event["id"] for event in owners[owner]
        if name_key(value) in {name_key(name) for name in (event["place_name"], *event.get("aliases", []))}
    }
    if len(matches) != 1:
        raise ValueError("事件名稱無唯一確切對應")
    return matches.pop()


def contiguous_path(start, end, direction, index):
    events, edges, owners = index
    a, b = events[start], events[end]
    delta = 1 if direction == "next" else -1
    if a["trip_id"] != b["trip_id"] or (b["position"] - a["position"]) * delta <= 0:
        raise ValueError("路徑端點與方向不一致")
    line = {e["position"]: e["id"] for e in owners[a["owner_id"]] if e["trip_id"] == a["trip_id"]}
    path = [line[pos] for pos in range(a["position"], b["position"] + delta, delta)]
    if not all(edge in edges for edge in pairwise(path if delta == 1 else path[::-1])):
        raise ValueError("重建路徑含無效 NEXT")
    return path


# The archived questions and notes were read without using rankings. Each entry
# authorizes just the stated lower-bound path, for questions with explicit later bounds.
# Both bounds remain in the original label and are checked against the target separately.
REVIEWED_WINDOWS = {
    "N003": ("PX10-A03", "PX10-A06", "PX10-A08"),
    "N004": ("PX07-A01", "PX07-A03", "PX07-A05"),
    "N010": ("PX10-B04", "PX10-B06", "PX10-B08"),
    "N021": ("PX08-A04", "PX08-A06", "PX08-A07"),
    "N022": ("PX09-A02", "PX09-A04", "PX09-A06"),
    "N024": ("PX08-B05", "PX08-B07", "PX08-B09"),
    "N025": ("PX07-B03", "PX07-B05", "PX07-B07"),
    "N026": ("PX09-B06", "PX09-B08", "PX09-B09"),
}

REVIEWED_DIRECT = {
    "N002": "PX05-A07", "N006": "PX04-A04", "N007": "PX04-A05",
    "N018": "PX06-A03", "N019": "PX04-B07", "N020": "PX05-A07", "N030": "PX06-B06",
}


def stage_check(raw, case, slot, index):
    owner = slot["owner"]
    candidate = deepcopy(raw)
    changes = []
    for field in ("anchors", "answers", "alternatives", "identifiable_entity_ids"):
        candidate[field] = [map_reference(value, owner, index) for value in raw[field]]
        if candidate[field] != raw[field]:
            changes.append(f"{field}: unique_name_to_id")
    for source in candidate["quotes"]:
        source["event_id"] = map_reference(source["event_id"], owner, index)
    if candidate["quotes"] != raw["quotes"]:
        changes.append("quotes: unique_name_to_id")
    if case in REVIEWED_DIRECT:
        target = REVIEWED_DIRECT[case]
        if candidate["answers"] != [target] or not any(q["event_id"] == target for q in candidate["quotes"]):
            raise ValueError("直接回憶題的事件缺少原始引文")
        proof = []
        for path in candidate["paths"]:
            if not path or path[-1] != target or path[0] not in candidate["anchors"]:
                raise ValueError("附帶時序的端點不同")
            if len(path) > 1:
                direction = "next" if index[0][path[0]]["position"] < index[0][target]["position"] else "prev"
                if contiguous_path(path[0], target, direction, index) != path:
                    raise ValueError("附帶時序無法逐邊核對")
                proof.append(path)
        candidate.update(paths=[], anchors=[], direction="none", temporal_required=False)
        changes.append("place_identification_with_optional_order_context")
    elif case in REVIEWED_WINDOWS:
        start, target, end = REVIEWED_WINDOWS[case]
        if candidate["answers"] != [target] or not {start, end} <= set(candidate["anchors"]):
            raise ValueError("原始端點與獨立複核對照不符")
        for event_id in (start, target, end):
            map_reference(event_id, owner, index)
        candidate["paths"] = [contiguous_path(start, target, "next", index),
                              contiguous_path(end, target, "prev", index)]
        # The current scoring contract supports one direction. Keep the complete
        # two-sided proof in the audit, with the after edge chain as primary.
        proof = candidate["paths"].copy()
        candidate["direction"] = "next"
        candidate["paths"] = candidate["paths"][:1]
        changes.append("verified_ordered_window")
    else:
        proof = None
    checked = _label_rows({"labels": [candidate]}, {case: slot}, index)[case]
    return checked, changes, proof


def question_row(key, owner, query):
    return {"case_id": key, "owner_id": owner, "query_text": query, "context": None, "filters": {}}


def label_with_facets(text, owner, label, index):
    profile = lexical_profile(text, label, index, owner)
    exclusions = core_reasons(label, profile, label)
    temporal = bool(label.get("paths"))
    return {**label, "core": not exclusions, "core_exclusions": exclusions, "lexical": profile, "facets": {
        "intent": label["task"], "decision": label["decision"], "explicit_place": bool(profile["names"]),
        "precise_date": profile["precise_date"], "low_overlap": profile["low_overlap"],
        "nonadjacent_target": any(len(path) >= 3 for path in label.get("paths", [])),
        "one_answer": len(label["answers"]) == 1, "source_fact_supported": label.get("sufficient", False),
        "time_evidence": temporal,
    }}


def recover_independent():
    folder = P6 / "independent"
    index = corpus_index(read(folder / "corpus.json"))
    questions = read(folder / "all-questions.json")
    slots = _slots()
    rows = {}
    for filename in sorted((P6 / "model-attempts").glob("*/runner/output.json")):
        raw = read(filename)
        if not isinstance(raw, dict) or not isinstance(raw.get("labels"), list):
            continue
        ids = Counter(x["id"] for x in raw["labels"])
        for original in raw["labels"]:
            key = original["id"]
            if ids[key] != 1 or key not in questions:
                continue
            owner = slots[key]["owner"]
            query = questions[key]["text"]
            row = {"question_id": key, "query_text": query, "owner_id": owner, "original_label": original,
                   "candidate_label": None, "repair_type": [], "validation_status": "unresolved",
                   "remaining_ambiguity": "", "evidence_event_ids": [], "evidence_quotes": [],
                   "provenance": {"label": filename.relative_to(HERE.parent).as_posix(),
                                  "corpus": "p6-v1/independent/corpus.json"}}
            try:
                label, changes, proof = stage_check(original, key, slots[key], index)
                # Preserve the recorded answer and evidence policy, regardless of stratum quota.
                if label["decision"] in {"answer", "correct_premise"} and not label["sufficient"]:
                    raise ValueError("原始標記未確認答案證據充分")
                label = label_with_facets(query, owner, label, index)
                row.update(candidate_label=label, repair_type=changes, evidence_event_ids=label["evidence"],
                           evidence_quotes=label["quotes"], validation_status="repaired" if changes else "verified")
                if proof:
                    row["context_paths"] = proof
            except ValueError as error:
                row["remaining_ambiguity"] = str(error)
            old = rows.get(key)
            if old is None or (old["candidate_label"] is None and row["candidate_label"] is not None):
                rows[key] = row
    write(OUTPUT / "independent.json", list(rows.values()))
    return rows


def recover_sol():
    from pipeline import label_signature

    folder = HERE.parent / "sol-core-v1/runs/dev"
    counts = {}
    for band in ("20", "60"):
        corpus = read(folder / f"diary-export/F{band}.json")
        index = corpus_index(corpus, strict=False)
        records = []
        for diary in sorted(folder.glob("DEV*/diary/sealed.json")):
            group = diary.parent.parent
            for question in sorted(group.glob("question-*/sealed.json")):
                case = question.parent.name.split("-")[-1]
                key = f"{group.name}-{case}"
                text = read(question)["result"]["question"]
                labels = {}
                for round_id in (1, 2):
                    file = group / f"evidence-F{band}-R{round_id}/sealed.json"
                    if file.is_file() and case in (result := read(file)["result"]):
                        labels[file.relative_to(folder).as_posix()] = result[case]
                row = {"question_id": key, "query_text": text, "owner_id": group.name, "original_label": labels,
                       "candidate_label": None, "repair_type": [], "validation_status": "unresolved",
                       "remaining_ambiguity": "", "evidence_event_ids": [], "evidence_quotes": [],
                       "provenance": {"question": question.relative_to(folder).as_posix(), "band": band}}
                try:
                    if len(labels) != 2:
                        raise ValueError("缺少已封存的雙輪證據")
                    left, right = labels.values()
                    if label_signature(left) != label_signature(right):
                        raise ValueError("兩次既有判讀不同，需人工裁決")
                    label = {**left, "answers": left["targets"], "direction": left["relations"],
                             "decision": {"insufficient_evidence": "insufficient", "needs_clarification": "clarify"}.get(
                                 left["decision"], left["decision"]),
                             "quotes": [], "evidence": [ref["event_id"] for ref in left["evidence"]],
                             "identifiable_entity_ids": left["targets"], "core": False}
                    label["quotes"] = [{"event_id": ref["event_id"], "quote": ref["quote"]} for ref in left["evidence"]]
                    label["sufficient"] = label["decision"] in {"answer", "correct_premise"}
                    label["task"] = {"conditional_after": "temporal_match"}.get(label["task"], label["task"])
                    label["reference_operator"] = label["task"]
                    validate_label(label, group.name, index)
                    label = label_with_facets(text, group.name, label, index)
                    row.update(candidate_label=label, evidence_event_ids=label["evidence"], evidence_quotes=label["quotes"],
                               validation_status="verified")
                except (ValueError, KeyError) as error:
                    row["remaining_ambiguity"] = str(error)
                records.append(row)
        counts[band] = dict(Counter(row["validation_status"] for row in records))
        write(OUTPUT / f"sol{band}.json", records)
    return counts


def main():
    raw = recover_independent()
    luna = {}
    for band in ("20", "60"):
        labels = read(P6 / f"luna/revision/labels{band}.json")
        corpus = read(P6.parent / f"formal-v1/corpus{band}.json")
        index = corpus_index(corpus, strict=False)
        for row in read(P6 / f"luna/revision/questions{band}.json"):
            validate_label(labels[row["case_id"]], row["owner_id"], index)
        luna[band] = {"decisions": len(labels), "with_targets": sum(bool(x["answers"]) for x in labels.values()),
                      "unresolved": 100 - len(labels), "strict": sum(bool(x["core"]) for x in labels.values())}
    counts = {"p6": dict(Counter(row["validation_status"] for row in raw.values())),
              "luna": luna, "sol": recover_sol(), "new_questions": 0, "model_calls": 0}
    write(OUTPUT / "checkpoint.json", counts)
    print(counts)


if __name__ == "__main__":
    main()
