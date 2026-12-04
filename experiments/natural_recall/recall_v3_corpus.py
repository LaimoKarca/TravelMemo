"""Build and audit local natural-recall research data in explicit, sealed stages."""

import argparse
import hashlib
import json
import random
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date, time
from itertools import combinations, pairwise
from pathlib import Path

VERSION = "recall-v3-dev1"
SEED = 18429
LOW_OVERLAP = 0.065535
NEAR_DUPLICATE = 0.72
PROMPT = (
    "依這張有限回憶卡，用臺灣繁體中文轉成一句想找回旅遊記憶的口語問題。"
    "只用卡片明示的線索及詢問方式。保留不確定語氣，不補地名、停留站數或票價。"
    "只回傳問題文字，不回答問題。"
)
STAGES = ("diaries", "cards", "questions", "evidence", "quality")
DECISIONS = {"answer", "clarify", "insufficient", "correct_premise"}
TASKS = {
    "direct", "adjacent", "exact_hop", "first_matching", "temporal_range",
    "conditional_after", "associative", "comparison",
}
FORMAL_QUOTAS = {
    "exact": 15,
    "no_name_high": 15,
    "no_name_low": 20,
    "no_name_low_nonadjacent": 25,
    "similar_visits": 10,
    "false_premise": 10,
    "missing_evidence": 5,
}


def _load(directory, name):
    return json.loads((directory / name).read_text(encoding="utf-8"))


def _hash(directory, name):
    return hashlib.sha256((directory / name).read_bytes()).hexdigest()


def _seal_name(phase):
    return f"sealed-{phase}.json"


def verify(directory, phase="quality"):
    """Check every manifest and its links to both inputs and outputs."""
    last = STAGES.index(phase)
    for index, name in enumerate(STAGES[:last + 1]):
        manifest = _load(directory, _seal_name(name))
        if manifest["phase"] != name or manifest["seed"] != SEED or manifest["version"] != VERSION:
            raise ValueError(f"Unexpected stage metadata: {name}")
        previous = _seal_name(STAGES[index - 1]) if index else None
        expected = _hash(directory, previous) if previous else None
        if expected != manifest["previous_manifest_sha256"]:
            raise ValueError(f"Previous manifest changed: {name}")
        for filename, digest in manifest["files_sha256"].items():
            if _hash(directory, filename) != digest:
                raise ValueError(f"Sealed research input or output changed: {filename}")
    return _load(directory, _seal_name(phase))


def _unique(values, label):
    output = list(values)
    if len(output) != len(set(output)):
        raise ValueError(f"Duplicate {label}")
    return output


def _corpus(source):
    trips, events, edges = [], [], []
    _unique((person["owner_id"] for person in source["travelers"]), "owner")
    for person in source["travelers"]:
        owner = person["owner_id"]
        _unique((trip["suffix"] for trip in person["trips"]), "trip")
        for trip in person["trips"]:
            trip_id = f'{owner}-{trip["suffix"]}'
            dates = _unique((date.fromisoformat(day["date"]) for day in trip["days"]), "date")
            if not dates or dates != sorted(dates):
                raise ValueError(f"Invalid diary dates: {trip_id}")
            trip_events = []
            for day in trip["days"]:
                recorded = [time.fromisoformat(clock) for clock, *_ in day["stops"] if clock]
                if recorded != sorted(recorded) or not day["stops"]:
                    raise ValueError(f"Invalid diary times: {trip_id}/{day['date']}")
                for clock, place, category, notes in day["stops"]:
                    event_id = f"{trip_id}{len(trip_events) + 1:02d}"
                    trip_events.append({"id": event_id, "trip_id": trip_id, "owner_id": owner,
                                        "position": len(trip_events), "date": day["date"], "time": clock,
                                        "place_name": place, "city": trip["city"], "category": category,
                                        "notes": notes, "address": "", "version": 1, "place_id": event_id})
            trips.append({"id": trip_id, "owner_id": owner, "name": trip["name"], "version": 1,
                          "description": "", "timezone": "Asia/Taipei", "start_date": str(dates[0]),
                          "end_date": str(dates[-1])})
            events.extend(trip_events)
            edges.extend({"from_id": left["id"], "to_id": right["id"]} for left, right in pairwise(trip_events))
    return {"version": VERSION, "synthetic": True, "trips": trips, "events": events, "edges": edges}


def _normalize(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def _overlap(left, right):
    def bigrams(value):
        value = _normalize(value)
        return set(pairwise(value))

    a, b = bigrams(left), bigrams(right)
    return len(a & b) / len(a | b) if a and b else 0.0


def _names(text, events):
    normalized = _normalize(text)
    return {event["place_name"] for event in events if _normalize(event["place_name"]) in normalized}


def _card_outputs(corpus, cards):
    keys = _unique((card["case_id"] for card in cards), "card")
    valid_owners = {trip["owner_id"] for trip in corpus["trips"]}
    owners = {event["id"]: event["owner_id"] for event in corpus["events"]}
    output = {}
    for key, card in zip(keys, cards, strict=True):
        clues = card["writer"]["clues"]
        exposure = card["exposure"]
        if set(card["writer"]) != {"clues"} or not clues or not all(isinstance(x, str) and x for x in clues):
            raise ValueError(f"Only a nonempty clue list is allowed at the writer boundary: {key}")
        if not re.fullmatch(r"[A-Z0-9-]+", key) or card["owner_id"] not in valid_owners:
            raise ValueError(f"Invalid card key or owner: {key}")
        text = " ".join(clues)
        diary_notes = {_normalize(event["notes"]) for event in corpus["events"]}
        if any(event_id in text for event_id in owners) or any(
            len(note) >= 8 and note in _normalize(text) for note in diary_notes
        ):
            raise ValueError(f"Diary verbatim or event identifier in writer input: {key}")
        if exposure != "exact" and _names(text, corpus["events"]):
            raise ValueError(f"Place name in no-name writer input: {key}")
        output[f"writer-inputs/{key}.json"] = {"instruction": PROMPT, "clues": clues}
    return output


def _question_outputs(corpus, cards, draft):
    if set(draft) != {card["case_id"] for card in cards}:
        raise ValueError("Need exactly one question per memory card")
    order = list(cards)
    random.Random(SEED).shuffle(order)
    questions = []
    for card in order:
        key = card["case_id"]
        question = draft[key]
        if not isinstance(question, str) or not question.strip() or len(question) > 250:
            raise ValueError(f"Invalid question: {key}")
        if card["exposure"] != "exact" and _names(question, corpus["events"]):
            raise ValueError(f"Named place leaked into question: {key}")
        if any(event["id"] in question for event in corpus["events"]):
            raise ValueError(f"Event identifier leaked into question: {key}")
        questions.append({k: card[k] for k in ("case_id", "owner_id", "stratum", "scenario_id", "paired", "exposure")}
                         | {"query_text": question})
    _unique((_normalize(q["query_text"]) for q in questions), "query")
    answer_input = [{k: question[k] for k in ("case_id", "owner_id", "query_text")} for question in questions]
    return {"questions.json": questions, "evidence-input.json": answer_input}


def _checked_labels(corpus, questions, labels):
    if set(labels) != {q["case_id"] for q in questions}:
        raise ValueError("Evidence set differs from question set")
    valid_edges = {(edge["from_id"], edge["to_id"]) for edge in corpus["edges"]}
    events = {event["id"]: event for event in corpus["events"]}
    for question in questions:
        key = question["case_id"]
        label = labels[key]
        owner = question["owner_id"]
        for field in ("anchors", "answers", "alternatives", "evidence"):
            if any(event_id not in events or events[event_id]["owner_id"] != owner
                   for event_id in _unique(label[field], field)):
                raise ValueError(f"Foreign or missing evidence: {key}")
        task, decision, direction = (label[k] for k in ("task", "decision", "direction"))
        if task not in TASKS or decision not in DECISIONS or direction not in {"none", "next", "prev"}:
            raise ValueError(f"Unknown label: {key}")
        if label.get("reference_operator", task) not in TASKS or not label.get("rationale"):
            raise ValueError(f"Missing reference operation or evidence rationale: {key}")
        if set(label["answers"]) - set(label["evidence"]):
            raise ValueError(f"Answer lacks a source: {key}")
        if bool(label["answers"]) != (decision in {"answer", "correct_premise"}):
            raise ValueError(f"Answer presence contradicts decision: {key}")
        if decision == "clarify" and len(label["alternatives"]) < 2:
            raise ValueError(f"Clarification needs at least two concrete candidates: {key}")
        if task == "direct" and label["anchors"]:
            raise ValueError(f"Direct questions do not use a self anchor: {key}")
        for path in label["paths"]:
            _unique(path, "path event")
            if (len(path) < 2 or direction == "none" or path[0] not in label["anchors"]
                    or path[-1] not in label["answers"] or set(path) - set(label["evidence"])):
                raise ValueError(f"Path fails anchor, target, or evidence check: {key}")
            edges = pairwise(path if direction == "next" else path[::-1])
            if any(edge not in valid_edges for edge in edges):
                raise ValueError(f"Path crosses scope or skips a NEXT edge: {key}")
    return labels


def _quality(corpus, questions, labels):
    events = {event["id"]: event for event in corpus["events"]}
    rows = []
    for q in questions:
        label = labels[q["case_id"]]
        text = q["query_text"]
        sources = [events[event_id] for event_id in label["anchors"] or label["answers"] or label["evidence"]]
        owned = [event for event in events.values() if event["owner_id"] == q["owner_id"]]
        categories = {source["category"] for source in sources}
        positive_ids = {source["id"] for source in sources}
        rows.append({
            "case_id": q["case_id"], "owner_id": q["owner_id"], "stratum": q["stratum"],
            "scenario_id": q["scenario_id"], "paired": q["paired"], "exposure": q["exposure"],
            "task": label["task"], "decision": label["decision"],
            "target_events": label["answers"], "target_trips": sorted({events[x]["trip_id"] for x in label["answers"]}),
            "explicit_known_poi": sorted(_names(text, owned)),
            "source_note_bigram_jaccard": max((_overlap(text, x["notes"]) for x in sources), default=None),
            "max_other_note_bigram_jaccard": max((_overlap(text, x["notes"]) for x in owned
                                                 if x["id"] not in positive_ids), default=None),
            "same_category_distractors": sum(x["category"] in categories and x["id"] not in positive_ids for x in owned),
            "plausible_alternatives": len(label["alternatives"]),
        })
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["scenario_id"]].append(row)
    for scenario, group in grouped.items():
        if len(group) == 1 and not group[0]["paired"]:
            continue
        if (len(group) != 3 or not all(row["paired"] for row in group)
                or len({row["owner_id"] for row in group}) != 1
                or {row["exposure"] for row in group} != {"exact", "high", "low"}
                or len({tuple(row["target_events"]) for row in group}) != 1
                or len({(row["task"], row["decision"]) for row in group}) != 1):
            raise ValueError(f"Invalid paired scenario: {scenario}")
    owner_coverage = {}
    for owner in sorted({event["owner_id"] for event in events.values()}):
        group = [row for row in rows if row["owner_id"] == owner]
        trip_ids = {trip["id"] for trip in corpus["trips"] if trip["owner_id"] == owner}
        targeted = {trip_id for row in group for trip_id in row["target_trips"]}
        targets = {event_id for row in group for event_id in row["target_events"]}
        owner_coverage[owner] = {"questions": len(group), "target_trips": sorted(targeted),
                                 "unique_targets": len(targets), "untargeted_trips": sorted(trip_ids - targeted)}
    near = [{"left": a["case_id"], "right": b["case_id"], "score": round(score, 5),
             "same_scenario": a["scenario_id"] == b["scenario_id"]}
            for a, b in combinations(questions, 2)
            if (score := _overlap(a["query_text"], b["query_text"])) >= NEAR_DUPLICATE]
    exposure_warnings = [row["case_id"] for row in rows if row["source_note_bigram_jaccard"] is not None
                         and (row["exposure"] == "low" and row["source_note_bigram_jaccard"] > LOW_OVERLAP
                              or row["exposure"] == "high" and row["source_note_bigram_jaccard"] <= LOW_OVERLAP)]
    distributions = {key: dict(Counter(row[key] for row in rows))
                     for key in ("owner_id", "stratum", "task", "exposure", "decision")}
    distributions["trip_targets_per_question"] = dict(Counter(trip for row in rows for trip in row["target_trips"]))
    distributions["target_events_per_question"] = dict(Counter(event for row in rows for event in row["target_events"]))
    return {"version": VERSION, "profile": "local-development", "questions": len(rows), "events": len(events),
            "owner_coverage": owner_coverage, "distinct_scenarios": len(grouped),
            "paired_questions": sum(row["paired"] for row in rows),
            "independent_questions": sum(not row["paired"] for row in rows),
            "distributions": distributions, "near_duplicates": near, "overlap_threshold": LOW_OVERLAP,
            "exposure_mismatch": exposure_warnings, "by_case": rows,
            "naturalness": "Requires author judgment. Bigram overlap is a diagnostic."}


def stage(directory, phase):
    """Validate all required inputs before sealing a stage. Never replace prior artifacts."""
    index = STAGES.index(phase)
    previous = _seal_name(STAGES[index - 1]) if index else None
    manifest_name = _seal_name(phase)
    if (directory / manifest_name).exists():
        raise FileExistsError(f"Phase is already sealed: {phase}")
    if previous:
        verify(directory, STAGES[index - 1])
    if phase == "diaries":
        inputs = ["diaries.json"]
        out = {"corpus.json": _corpus(_load(directory, inputs[0]))}
    else:
        corpus = _load(directory, "corpus.json")
        if phase == "cards":
            inputs = ["memory-cards.json"]
            out = _card_outputs(corpus, _load(directory, inputs[0]))
        elif phase == "questions":
            inputs = ["question-draft.json"]
            out = _question_outputs(corpus, _load(directory, "memory-cards.json"), _load(directory, inputs[0]))
        elif phase == "evidence":
            inputs = ["evidence-draft.json"]
            out = {"labels.json": _checked_labels(corpus, _load(directory, "questions.json"),
                                                  _load(directory, inputs[0]))}
        else:
            inputs = []
            out = {"quality.json": _quality(corpus, _load(directory, "questions.json"),
                                            _load(directory, "labels.json"))}
    existing = [name for name in out if (directory / name).exists()]
    if existing:
        raise FileExistsError(f"Refusing to replace staged outputs: {existing}")
    for filename, value in out.items():
        path = directory / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
    manifest = {"version": VERSION, "phase": phase, "seed": SEED, "previous_manifest": previous,
                "previous_manifest_sha256": _hash(directory, previous) if previous else None,
                "files_sha256": {name: _hash(directory, name) for name in (*inputs, *out)}}
    with (directory / manifest_name).open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, indent=2)
        handle.write("\n")
    return manifest


def formal_dry_run():
    return {"mode": "dry_run", "paid_api_calls": 0, "owners": 20, "questions": 100, "questions_per_owner": 5,
            "paired_scenarios": 10, "independent_scenarios": 70, "quotas": FORMAL_QUOTAS,
            "nonadjacent_quotas": {"bounded_single_event": 12, "bounded_matching_list": 8, "same_day_range": 5},
            "explicit_hop_controls": 5,
            "requested_batches": {"diaries": 20, "single_card_question": 100, "evidence": 20},
            "estimated_tokens": {"input": 430_000, "output": 318_000},
            "estimated_usd": 0.202, "with_retry_headroom_usd": 0.2525,
            "approval_required": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=(*STAGES, "verify", "formal-dry-run"))
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--through", choices=STAGES, default="quality")
    args = parser.parse_args()
    if args.action == "formal-dry-run":
        out = formal_dry_run()
    elif args.directory is None:
        parser.error("--directory is required")
    elif args.action == "verify":
        out = verify(args.directory, args.through)
    else:
        out = stage(args.directory, args.action)
    print(json.dumps(out, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
