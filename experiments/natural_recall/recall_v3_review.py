"""Prepare and preserve two-stage, author-blind review of a formal recall corpus."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
from collections import Counter
from datetime import date
from io import StringIO
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.natural_recall.recall_v3_corpus import DECISIONS, TASKS

VERSION = "author-blind-review-v1"
SEED = 120617
PHASES = ("a", "b20", "b60")
BATCH_COUNT = 10
BATCHES = range(1, BATCH_COUNT + 1)
SOURCES = ("questions.json", "corpus20.json", "corpus60.json")
A_COLUMNS = (
    "question_id", "naturalness", "clarity", "algorithmic_wording", "interpretations",
    "recommendation", "reason",
)
B_COLUMNS = (
    "question_id", "task", "clue_strength", "decision", "anchors", "answers", "alternatives",
    "evidence", "events_identified", "direction", "paths", "range_start", "range_end",
    "requested_fact", "supported_facts", "corrected_fact", "evidence_sufficient",
    "clarification", "rationale", "recommendation", "density_change",
)
RECOMMENDATIONS = {"keep", "revise", "exclude"}
CLUE_STRENGTHS = {"exact", "paraphrase", "fragment", "uncertain", "false_premise"}
PATH_TASKS = {"adjacent", "exact_hop", "first_matching", "conditional_after"}
DIFF_FIELDS = ("task", "decision", "anchors", "answers", "alternatives", "evidence",
               "paths", "direction", "requested_fact", "supported_facts", "clarification")


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _dump(value):
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _exclusive_dir(directory, files):
    """Publish an entire batch only after all files can be written."""
    directory = Path(directory)
    if directory.exists():
        raise FileExistsError(directory)
    directory.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory.parent, prefix=".pending-") as scratch:
        staged = Path(scratch) / "ready"
        staged.mkdir()
        for filename, content in files.items():
            target = staged / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            value = content if isinstance(content, bytes) else content.encode("utf-8")
            target.write_bytes(value)
        staged.rename(directory)
    return directory


def _home(study):
    return study / "author-review"


def _index(study):
    private = _home(study) / "_private"
    index = _read(private / "assignment.json")
    if index["version"] != VERSION or index["source_sha256"] != {name: _sha(study / name) for name in SOURCES}:
        raise ValueError("Formal question or corpus sources changed after preparation")
    return index


def prepare(study):
    questions = _read(study / SOURCES[0])
    if not isinstance(questions, list) or len(questions) != 100:
        raise ValueError("Exactly 100 finalized questions are required")
    by_owner = {}
    ids = set()
    for question in questions:
        case, owner, query = (question[field] for field in ("case_id", "owner_id", "query_text"))
        if not all(isinstance(value, str) and value.strip() for value in (case, owner, query)) or case in ids:
            raise ValueError("Question IDs, owners and text must be valid and unique")
        ids.add(case)
        by_owner.setdefault(owner, []).append(question)
    if len(by_owner) != 20 or any(len(rows) != 5 for rows in by_owner.values()):
        raise ValueError("Each of the 20 travelers must have five questions")
    for density in (20, 60):
        corpus = _read(study / f"corpus{density}.json")
        if set(by_owner) != {row["owner_id"] for row in corpus["events"]}:
            raise ValueError(f"Questions and corpus{density} travelers do not match")

    generator = random.Random(SEED)
    owners = sorted(by_owner)
    generator.shuffle(owners)
    aliases = {owner: f"{num:02}" for num, owner in enumerate(owners, 1)}
    batches = {}
    for batch in BATCHES:
        group = owners[(batch - 1) * 2:batch * 2]
        rows = [question for owner in group for question in sorted(by_owner[owner], key=lambda item: item["case_id"])]
        generator.shuffle(rows)
        batches[str(batch)] = [
            {"question_id": f"Q{(batch - 1) * 10 + number:03}", "case_id": row["case_id"],
             "owner_id": row["owner_id"], "query_text": row["query_text"]}
            for number, row in enumerate(rows, 1)
        ]
    result = _exclusive_dir(_home(study), {
        "README.md": GUIDE,
        "_private/assignment.json": _dump({
            "version": VERSION, "seed": SEED, "owners": aliases, "batches": batches,
            "source_sha256": {name: _sha(study / name) for name in SOURCES},
        }),
    })
    for batch in BATCHES:
        packet(study, "a", batch)
    return result


def _batch(study, phase, batch):
    if phase not in PHASES or batch not in BATCHES:
        raise ValueError("Unknown phase or batch")
    root = _home(study)
    return root / "records" / phase / f"{batch:02}"


def _current(study, phase, batch):
    directory = _batch(study, phase, batch)
    if not directory.exists():
        return None
    revisions = sorted(directory.glob("v[0-9][0-9][0-9]"))
    if not revisions:
        return None
    for number, revision in enumerate(revisions, 1):
        receipt = _read(revision / "receipt.json")
        hashes = {name: _sha(revision / name) for name in ("raw.md", "submitted.csv", "checked.json")}
        if (revision.name != f"v{number:03}" or receipt["files_sha256"] != hashes
                or receipt["phase"] != phase or receipt["batch"] != batch
                or receipt["revision"] != number
                or receipt["previous_sha256"] != (
                    _sha(revisions[number - 2] / "receipt.json") if number > 1 else None
                )):
            raise ValueError(f"Author submission changed or revision chain broken: {phase}/{batch}")
    return revisions[-1]


def _complete(study, phase):
    return all(_current(study, phase, batch) for batch in BATCHES)


def status(study):
    _index(study)
    return {phase: sum(_current(study, phase, batch) is not None for batch in BATCHES) for phase in PHASES}


def _unlock(study, phase, batch):
    if phase != "a" and not _complete(study, "a"):
        raise ValueError("Complete all Phase A batches before revealing any travel records")
    if phase == "b60" and _current(study, "b20", batch) is None:
        raise ValueError("Save this batch's B20 judgment before revealing its B60 journal")


def _blank(columns, ids):
    buffer = StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows({"question_id": question_id} for question_id in ids)
    return "\ufeff" + buffer.getvalue()


def _display(value):
    return str(value or "未記錄").replace("|", "\\|").replace("\r", "").replace("\n", "<br>")


def _journals(corpus, owners, aliases):
    lines = []
    for owner in owners:
        lines.extend(["", f"## 旅人 {aliases[owner]} 的完整手記", ""])
        for trip in corpus["trips"]:
            if trip["owner_id"] != owner:
                continue
            lines.extend([f"### {trip.get('name', trip['id'])}", "",
                          "| 足跡 ID | 日期 | 時間 | 地點 | 地區 | 類別 | 隨筆 |",
                          "| --- | --- | --- | --- | --- | --- | --- |"])
            events = [event for event in corpus["events"] if event["trip_id"] == trip["id"]
                      and event["owner_id"] == owner]
            for event in sorted(events, key=lambda item: item["position"]):
                values = [event.get(field) for field in ("id", "date", "time", "place_name", "city", "category", "notes")]
                lines.append("| " + " | ".join(map(_display, values)) + " |")
            lines.append("")
    return lines


def packet(study, phase, batch):
    _batch(study, phase, batch)
    index = _index(study)
    _unlock(study, phase, batch)
    destination = _home(study) / "packets" / phase / f"{batch:02}"
    if destination.is_dir():
        return destination
    questions = index["batches"][str(batch)]
    lines = [f"# 作者盲審｜{phase.upper()} 第 {batch:02} 批", "",
             "[返回操作說明](../../../README.md) · [空白表單](blank.csv)", ""]
    if phase == "a":
        lines.extend(("請按自然度、清楚度、刻意措辭、可能的解讀及保留建議逐題回答。", ""))
    else:
        lines.extend(("請依下方指定旅人的手記，判斷可回答、需澄清、證據不足或可更正前提。可直接使用地點與日期作答。",
                      "若有相似候選、部分事實或不確定，請保留你的判斷及理由。", ""))
        if phase == "b60":
            lines.extend(("請說明較多足跡是否改變你的判斷，例如多了合理候選、改變答案或沒有差異。", ""))
    for question in questions:
        title = question["question_id"]
        if phase != "a":
            title += f" · 旅人 {index['owners'][question['owner_id']]}"
        lines.extend((f"### {title}", "", question["query_text"], ""))
    if phase != "a":
        corpus = _read(study / f"corpus{phase[1:]}.json")
        owners = list(dict.fromkeys(row["owner_id"] for row in questions))
        lines.extend(_journals(corpus, owners, index["owners"]))
    fields = A_COLUMNS if phase == "a" else B_COLUMNS
    return _exclusive_dir(destination, {
        "questions.md": "\n".join(lines) + "\n",
        "blank.csv": _blank(fields, (row["question_id"] for row in questions)),
    })


def _list(value, separator="|"):
    parts = [part.strip() for part in value.split(separator) if part.strip()]
    if len(set(parts)) != len(parts):
        raise ValueError("Duplicate ID or fact")
    return parts


def _a_label(row):
    if row["naturalness"] not in {"1", "2", "3", "4", "5"} or row["clarity"] not in {"1", "2", "3", "4", "5"}:
        raise ValueError("Naturalness and clarity each need a score from 1 to 5")
    if row["algorithmic_wording"] not in {"yes", "no", "uncertain"}:
        raise ValueError("Algorithmic wording must be yes, no or uncertain")
    if not row["interpretations"] or not row["reason"]:
        raise ValueError("State the interpretation and reason for the recommendation")
    return row


def evidence_label(row, owner, corpus):
    task, decision, direction = (row[key] for key in ("task", "decision", "direction"))
    if task not in TASKS | {"undetermined"} or decision not in DECISIONS or direction not in {"none", "next", "prev"}:
        raise ValueError("Unknown task, decision or direction")
    if row["clue_strength"] not in CLUE_STRENGTHS or not row["rationale"]:
        raise ValueError("Provide the clue strength and judgment rationale")
    label = {key: _list(row[key]) for key in ("anchors", "answers", "alternatives", "evidence")}
    label["identifiable_entity_ids"] = _list(row["events_identified"])
    evidence = set(label["evidence"])
    if task == "direct" and label["anchors"]:
        raise ValueError("A direct answer does not serve as its own anchor")
    if bool(label["answers"]) != (decision in {"answer", "correct_premise"}):
        raise ValueError("Answer presence contradicts the decision")
    if set(label["answers"]) - evidence or set(label["identifiable_entity_ids"]) - evidence:
        raise ValueError("Answer and identifiable event IDs require a source")
    if decision == "clarify" and not row["clarification"]:
        raise ValueError("State a question that would resolve the ambiguity")
    if decision == "correct_premise" and not row["corrected_fact"]:
        raise ValueError("State the corrected fact and cite its source")
    events = {event["id"]: event for event in corpus["events"] if event["owner_id"] == owner}
    if any(set(values) - events.keys() for values in label.values()):
        raise ValueError("Missing event or event belongs to another owner or density")
    if label["answers"] and task in PATH_TASKS and (direction == "none" or not label["anchors"]):
        raise ValueError("An answer about order requires a direction and anchor")
    paths = _paths(row["paths"], label, events, corpus["edges"], direction)
    if direction != "none" and label["anchors"] and label["answers"] and {path[-1] for path in paths} != set(label["answers"]):
        raise ValueError("Each answer about order needs one verified anchor path")
    if task == "adjacent" and any(len(path) != 2 for path in paths):
        raise ValueError("An adjacent result must be one NEXT hop")
    if task == "exact_hop" and len({len(path) for path in paths}) > 1:
        raise ValueError("Fixed-hop paths must use the same number of edges")
    for name in ("range_start", "range_end"):
        if row[name] and date.fromisoformat(row[name]).isoformat() != row[name]:
            raise ValueError("Date scope uses YYYY-MM-DD")
    if row["range_start"] and row["range_end"] and row["range_start"] > row["range_end"]:
        raise ValueError("Date scope is reversed")
    for event_id in label["answers"]:
        observed = events[event_id]["date"]
        if ((row["range_start"] and observed < row["range_start"])
                or (row["range_end"] and observed > row["range_end"])):
            raise ValueError("Answer lies outside the author-specified date scope")

    facts = _list(row["supported_facts"])
    if facts and not evidence:
        raise ValueError("Factual claims require evidence")
    if decision in {"answer", "correct_premise"} and row["requested_fact"] and not (facts or row["corrected_fact"]):
        raise ValueError("A factual answer requires the supported statement and its source")
    sufficient = row["evidence_sufficient"] or ("yes" if label["answers"] else "no")
    if (sufficient not in {"yes", "no", "uncertain"}
            or (sufficient == "yes") != bool(label["answers"])):
        raise ValueError("Evidence sufficiency contradicts the decision")
    return {
        **label, "task": task, "reference_operator": task, "direction": direction, "decision": decision,
        "paths": paths, "hops": [len(path) - 1 for path in paths],
        "evidence": sorted(evidence | {event_id for path in paths for event_id in path}),
        "supported_facts": facts, "evidence_sufficient": sufficient,
        **{key: row[key] for key in ("clue_strength", "requested_fact", "corrected_fact",
                                     "range_start", "range_end", "clarification", "rationale",
                                     "recommendation", "density_change")},
    }


def _paths(value, label, events, edges, direction):
    paths = [_list(path, ">") for path in _list(value, "/")]
    if not paths and direction != "none" and len(label["anchors"]) == 1:
        anchor = label["anchors"][0]
        for answer in label["answers"]:
            start, end = events[anchor], events[answer]
            candidates = [row for row in events.values() if row["trip_id"] == start["trip_id"]
                          and min(start["position"], end["position"]) <= row["position"]
                          <= max(start["position"], end["position"])]
            if end["trip_id"] != start["trip_id"]:
                raise ValueError("A NEXT path cannot cross trips")
            ordered = sorted(candidates, key=lambda row: row["position"], reverse=direction == "prev")
            paths.append([row["id"] for row in ordered])
    valid_edges = {(edge["from_id"], edge["to_id"]) for edge in edges}
    for path in paths:
        if (len(path) < 2 or direction == "none" or set(path) - events.keys()
                or path[0] not in label["anchors"] or path[-1] not in label["answers"]):
            raise ValueError("Path must connect a valid anchor and answer")
        earlier_first = path if direction == "next" else path[::-1]
        for start, end in pairwise(earlier_first):
            if ((start, end) not in valid_edges or events[start]["trip_id"] != events[end]["trip_id"]
                    or events[start]["position"] + 1 != events[end]["position"]
                    or events[start]["date"] > events[end]["date"]):
                raise ValueError("Path crosses trips, reverses dates or skips a NEXT edge")
    return paths


def _rows(source, columns, ids):
    with source.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    if tuple(reader.fieldnames or ()) != columns or any(None in row or None in row.values() for row in rows):
        raise ValueError("Use the unmodified CSV schema from the corresponding blank form")
    identifiers = [row["question_id"] for row in rows]
    if Counter(identifiers) != Counter(ids):
        raise ValueError("Submission must contain each of the batch's ten anonymous IDs exactly once")
    return {row["question_id"]: {key: value.strip() for key, value in row.items()} for row in rows}


def save(study, phase, batch, raw, table, *, revision=False, revision_reason=""):
    index = _index(study)
    _unlock(study, phase, batch)
    directory = _batch(study, phase, batch)
    if (_home(study) / "sealed").exists():
        raise ValueError("This review is finalized; create a separate version for a new review")
    prior = _current(study, phase, batch)
    if prior is not None and not revision:
        raise FileExistsError("A submission already exists; use a stated, separate revision")
    if revision and (prior is None or not revision_reason.strip() or not all(_complete(study, p) for p in PHASES)):
        raise ValueError("A revision requires an original submission, completed blind review and reason")
    if not raw.read_text(encoding="utf-8-sig").strip():
        raise ValueError("Save the actual author reply before transcribing it")
    assigned = index["batches"][str(batch)]
    columns = A_COLUMNS if phase == "a" else B_COLUMNS
    submitted = _rows(table, columns, (q["question_id"] for q in assigned))
    corpus = _read(study / f"corpus{phase[1:]}.json") if phase != "a" else None
    checked = {}
    for question in assigned:
        question_id = question["question_id"]
        row = submitted[question_id]
        try:
            if row["recommendation"] not in RECOMMENDATIONS:
                raise ValueError("Recommendation must be keep, revise or exclude")
            if phase == "b60" and not row["density_change"]:
                raise ValueError("Describe any differences after seeing all 60 events or state no change")
            checked[question_id] = (_a_label(row) if corpus is None else evidence_label(row, question["owner_id"], corpus))
        except ValueError as exc:
            raise ValueError(f"{question_id}: {exc}") from exc
    number = int(prior.name[1:]) + 1 if prior else 1
    files = {"raw.md": raw.read_bytes(), "submitted.csv": table.read_bytes(), "checked.json": _dump(checked).encode("utf-8")}
    receipt = {"phase": phase, "batch": batch, "revision": number, "revision_reason": revision_reason,
               "previous_sha256": _sha(prior / "receipt.json") if prior else None,
               "files_sha256": {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}}
    return _exclusive_dir(directory / f"v{number:03}", {**files, "receipt.json": _dump(receipt)})


def _reviews(study):
    index = _index(study)
    if not all(_complete(study, phase) for phase in PHASES):
        raise ValueError("Complete all three review phases before comparing author judgments")
    records, receipts = {}, {}
    for phase in PHASES:
        rows = {}
        for batch in BATCHES:
            latest = _current(study, phase, batch)
            label = _read(latest / "checked.json")
            receipt = latest / "receipt.json"
            receipts[receipt.relative_to(_home(study)).as_posix()] = _sha(receipt)
            for entry in index["batches"][str(batch)]:
                rows[entry["case_id"]] = label[entry["question_id"]]
        records[phase] = rows
    return records, receipts


def compare(study):
    records, receipts = _reviews(study)
    density_diffs = {}
    summary = {"type": "Single-author review of synthetic records", "differences": {},
               "prelabel_coverage": {}, "density_changes": density_diffs}
    for phase in ("b20", "b60"):
        prelabels, coverage = _prelabels(study, phase[1:], records[phase].keys())
        summary["prelabel_coverage"][phase] = coverage
        summary["differences"][phase] = {
            case: differences for case, prelabel in prelabels.items()
            if (differences := _differences(records[phase][case], prelabel, DIFF_FIELDS))
        }
    for case, label in records["b60"].items():
        changed = _differences(label, records["b20"][case], ("anchors", "answers", "paths", "decision"))
        if changed:
            density_diffs[case] = changed
    summary["receipt_sha256"] = receipts
    return summary


def _prelabels(study, density, cases):
    complete = study / f"prelabels{density}.json"
    partial = study / "partial-precheck" / f"validated-labels{density}.json"
    source = None
    digest = None
    labels = {}
    if complete.is_file():
        source = complete
        digest = _sha(source)
        labels = _read(source)
    elif partial.is_file():
        source = partial
        digest = _sha(source)
        manifest = _read(partial.parent / "manifest.json")
        if manifest["files_sha256"].get(source.name) != digest:
            raise ValueError(f"Partial prelabels changed after validation: {source.name}")
        current_sources = {
            phase: _sha(study / "restricted" / f"sealed-{phase}.json")
            for phase in ("diaries", "cards", "questions")
        }
        if manifest["source_seals_sha256"] != current_sources:
            raise ValueError("Partial prelabels were validated against different sources")
        labels = _read(source)
    if not isinstance(labels, dict) or any(not isinstance(label, dict) for label in labels.values()):
        raise ValueError("Prelabels must be keyed by formal case ID")
    if unknown := labels.keys() - cases:
        raise ValueError(f"Prelabels contain unknown cases: {', '.join(sorted(unknown))}")
    missing = sorted(cases - labels.keys())
    if source == complete and missing:
        raise ValueError("Complete prelabel and author case sets differ")
    availability = "unavailable" if not labels else "partial" if missing else "complete"
    return labels, {
        "status": availability, "author_cases": len(cases), "compared": len(labels),
        "missing": len(missing), "missing_case_ids": missing,
        "source": source.relative_to(study).as_posix() if source else None, "sha256": digest,
    }


def _differences(left, right, fields):
    orderless = {"anchors", "answers", "alternatives", "evidence", "supported_facts"}
    changed = {}
    for field in fields:
        a, b = left.get(field), right.get(field)
        if field in orderless:
            equal = set(a or ()) == set(b or ())
        elif field == "paths":
            equal = {tuple(path) for path in (a or ())} == {tuple(path) for path in (b or ())}
        else:
            equal = (a or None) == (b or None)
        if not equal:
            changed[field] = {"reviewed": a, "comparison": b}
    return changed


def seal(study, protocol, methods, *, confirm):
    if not confirm:
        raise ValueError("Author final confirmation is required")
    index = _index(study)
    records, receipts = _reviews(study)
    pending = []
    excluded = {}
    for case in records["a"]:
        opinions = {phase: records[phase][case]["recommendation"] for phase in PHASES}
        if "revise" in opinions.values() or len(set(opinions.values())) != 1:
            pending.append(case)
        elif opinions["a"] == "exclude":
            excluded[case] = {"naturalness": records["a"][case]["reason"],
                              "evidence20": records["b20"][case]["rationale"],
                              "evidence60": records["b60"][case]["rationale"]}
    if pending:
        raise ValueError("Resolve author retention dispositions before sealing: " + ", ".join(pending))
    if len(excluded) == len(records["a"]):
        raise ValueError("A formal dataset must retain at least one reviewed case")
    payload = {
        "naturalness.json": _dump(records["a"]).encode("utf-8"),
        "labels20.json": _dump(records["b20"]).encode("utf-8"),
        "labels60.json": _dump(records["b60"]).encode("utf-8"),
        "exclusions.json": _dump(excluded).encode("utf-8"),
        "protocol.md": protocol.read_bytes(),
        "methods.json": methods.read_bytes(),
    }
    if not payload["protocol.md"].strip() or not isinstance(json.loads(payload["methods.json"]), dict):
        raise ValueError("Provide the nonempty approved protocol and method manifest")
    manifest = {
        "profile": "author_blind_review", "version": VERSION, "author_confirmed": True,
        "reviewed": len(records["a"]), "retained": len(records["a"]) - len(excluded),
        "protocol_sha256": _sha(protocol), "method_manifest_sha256": _sha(methods),
        "source_sha256": index["source_sha256"], "review_receipt_sha256": receipts,
        "files_sha256": {name: hashlib.sha256(data).hexdigest() for name, data in payload.items()},
    }
    return _exclusive_dir(_home(study) / "sealed", {**payload, "sealed-review.json": _dump(manifest)})


GUIDE = r"""# TravelMemo｜100 題作者盲審

人工判斷由作者本人提供。每階段十批，每批十題。可在 ChatGPT 直接依題號回覆，由協助者逐批保存原話及轉錄 CSV，軟體會驗證結構。初版、差異和後續修訂各自保存。

## 第一階段 A

先從 [第 01 批](packets/a/01/questions.md) 開始，逐題給自然度與清楚度各 1–5 分，說明是否像刻意測試、多種可能的問題讀法、保留／修訂／排除建議及理由。此時只看問句。十批都保存後，才建立下一階段的手記包。

## 第二階段 B

以同批匿名題號先看 20 筆旅人手記，保存後再看 60 筆手記並給完整判斷，補充差異或「無變化」。每批涵蓋同樣兩位旅人的全數題目。回答可以寫地點、日期及行程描述，由協助者在 CSV 轉成手記上可辨識的 ID。

逐題記錄問題類型、線索強度、合理錨點、可確認答案、未確定候選、證據及所問事實。對照手記指出實際支持的事實、應澄清的理由或可更正前提。建議處置請填保留、修訂或排除。留到全部批次完成後再比對預核對。

## 分批保存工具

從專案根目錄執行，將 `$study` 指向正式題庫資料夾。每批題本資料夾都有獨立空白 CSV，原話另存 UTF-8 Markdown。

```powershell
$study = 'data/research-v2/next-stage/natural-recall/formal-v1'
$python = '.\.venv\Scripts\python.exe'
& $python -B -m experiments.natural_recall.recall_v3_review --study $study status
& $python -B -m experiments.natural_recall.recall_v3_review --study $study packet a 1
& $python -B -m experiments.natural_recall.recall_v3_review --study $study save a 1 --raw <原話路徑> --csv <轉錄路徑>
# A 的十批完成後，再取得 B20；保存同批 B20 後取得 B60
& $python -B -m experiments.natural_recall.recall_v3_review --study $study packet b20 1
& $python -B -m experiments.natural_recall.recall_v3_review --study $study packet b60 1
```

CSV 欄位維持空白表單原順序。日期使用 `YYYY-MM-DD`。ID 或多個事實以 `|` 分隔。如果方向與唯一錨點已經確認，程式可由手記推導 NEXT 順序。需要指定路徑時，單一路徑以 `起點>中間站>終點` 表示，多路徑以 `/` 分隔。

| 欄位 | 可用標記 |
| --- | --- |
| `recommendation` | `keep` 保留、`revise` 需修訂、`exclude` 排除 |
| `task` | `direct` 辨認事件、`adjacent` 相鄰、`exact_hop` 固定跳數、`first_matching` 首筆符合、`conditional_after` 條件且未知跳數、`temporal_range` 時間範圍、`associative` 跨旅程比對、`comparison` 比較、`undetermined` 未能確定 |
| `clue_strength` | `exact` 精確、`paraphrase` 同義改寫、`fragment` 只記得片段、`uncertain` 不確定、`false_premise` 記錯 |
| `decision` | `answer` 可回答、`clarify` 請澄清、`insufficient` 證據不足、`correct_premise` 可更正 |
| `direction` | `next` 向後、`prev` 向前、`none` 無順序 |
| `evidence`、`events_identified` | 可引用的足跡，及能定位但可能缺少所問事實的事件 |
| `requested_fact`、`supported_facts`、`corrected_fact` | 具體被詢問的事實、手記可證實的事實，以及更正後的事實 |

全部填答後，`compare --output <新報告路徑>` 會列出兩種密度的判斷差異，並就已驗證的預核對列出可比對題數與差異。缺少預核對的題目照實列為未比對。作者判斷與封存流程可獨立進行。修訂使用 `save ... --revision --reason <理由>` 並提供整批的修訂 CSV，初版原話與初版表單會保留。本研究為單一作者審核的合成題庫。

封存前請確認各階段對同一題的最終處置。需要重寫的問句留待另一版重新盲審。作者確認答案及處置後，`seal --confirm-author-final --protocol <協定路徑> --methods <方法清單路徑>` 會建立獨立封存資料夾供後續評測使用。
"""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare")
    commands.add_parser("status")
    for name in ("packet", "save"):
        command = commands.add_parser(name)
        command.add_argument("phase", choices=PHASES)
        command.add_argument("batch", type=int, choices=BATCHES)
        if name == "save":
            command.add_argument("--raw", type=Path, required=True)
            command.add_argument("--csv", type=Path, required=True)
            command.add_argument("--revision", action="store_true")
            command.add_argument("--reason", default="")
    difference = commands.add_parser("compare")
    difference.add_argument("--output", type=Path, required=True)
    finalize = commands.add_parser("seal")
    finalize.add_argument("--confirm-author-final", action="store_true")
    finalize.add_argument("--protocol", type=Path, required=True)
    finalize.add_argument("--methods", type=Path, required=True)
    args = parser.parse_args(argv)
    study = args.study.resolve()
    try:
        if args.command == "prepare":
            result = prepare(study)
        elif args.command == "status":
            result = _dump(status(study)).strip()
        elif args.command == "packet":
            result = packet(study, args.phase, args.batch)
        elif args.command == "save":
            result = save(study, args.phase, args.batch, args.raw, args.csv,
                          revision=args.revision, revision_reason=args.reason)
        elif args.command == "compare":
            contents = compare(study)
            with args.output.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(_dump(contents))
            result = args.output
        else:
            result = seal(study, args.protocol, args.methods, confirm=args.confirm_author_final)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(2, f"{exc}\n")
    print(result)


if __name__ == "__main__":
    main()
