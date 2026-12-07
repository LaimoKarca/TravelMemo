"""Replay frozen synthetic cohorts locally against the structured recall variants."""

import argparse
from collections import Counter
from dataclasses import asdict, replace
import json
from pathlib import Path
from runpy import run_path
import sys
from time import perf_counter_ns

HERE = Path(__file__).resolve().parent
ARCHIVE = HERE.parent / "multi-anchor-v1"
previous = run_path(str(ARCHIVE / "replay.py"))
ROOT, read, write, digest = (previous[key] for key in ("ROOT", "read", "write", "digest"))
simulate = previous["simulate"]
PATH_TASKS = previous["PATH_TASKS"]
K_VALUES = previous["K_VALUES"]
FROZEN_RUN = previous["FROZEN"]
MODES = (
    "a-only", "b-only", "b-a", "b-a-k1", "b-a-k3", "b-a-k10",
    "luna-synonym", "luna-hypernym", "luna-full",
)
TERM_KINDS = {
    "luna-synonym": ("synonym",),
    "luna-hypernym": ("synonym", "hypernym"),
    "luna-full": ("synonym", "hypernym", "association"),
}

from backend.recall_expansion import ExpansionOutput, RecallExpansion, fuse_rankings
from backend.temporal_recall import (
    TemporalRecall, _anchor_search_text, _excluded, _record_attribute, classify_temporal_recall,
)

FIXED_STRUCTURES = {
    "Q013": "木棧道散步後，在窗邊喝熱飲的地方在哪裡？",
    "Q018": "2024年7月17日看完湖區的展覽後，那天還去了哪些地方？",
    "Q070": "2025年3月2日早上在市場吃過熱湯和米食後，第一次參觀的老建築或展覽在哪裡？",
}


class Trace(previous["Trace"]):
    def __init__(self):
        super().__init__()
        self.model = []
        self.intent = None

    def __call__(self, frame, action, value):
        super().__call__(frame, action, value)
        if action != "return":
            return
        loc = frame.f_locals
        name = frame.f_code.co_name
        module = frame.f_globals.get("__name__")
        if module == "backend.temporal_recall":
            if name == "_anchor" and loc.get("probe"):
                probe = loc["probe"]
                self.anchors[-1]["explorable"] = [event["id"] for event, _ in probe.branches()]
                self.anchors[-1]["corroborated"] = sorted(probe.corroborated)
            elif name == "_temporal_path" and loc.get("anchor") and "steps" in loc:
                self.routes[-1]["valid_position"] = "wrap" in loc
            elif name in {"_assisted_intent", "direct_recall"}:
                if intent := loc.get("intent") if name == "direct_recall" else value:
                    self.intent = asdict(intent)
            elif name == "_expanded_ranks" and "variants" in loc:
                self.model.append({"role": loc["role"], "terms": loc["terms"], "applied": value is not loc["original"]})
        if module == "backend.recall_expansion" and name == "get" and value is not None:
            self.model.append({"snapshot": True})


def capture(state, result, sent, trace):
    row = previous["capture"](state, result, sent, trace)
    row.update(intent=trace.intent, expansion=trace.model, complete=result.complete)
    if result.status == "answered" and trace.intent and trace.intent["attribute"]:
        row["attribute_source"] = all(
            _record_attribute(trace.intent["attribute"], item["event"]) for item in result.items
        )
    return row


simulate.__globals__.update(Trace=Trace, capture=capture)


def verify_baselines():
    checks = {}
    for mode, manifest in (("single", "single-checkpoint"), ("k5", "variants-checkpoint")):
        expected = read(ARCHIVE / f"paired/{manifest}.json")["backend"]
        actual = {name: digest(HERE / f"baseline/{mode}/backend/{name}.py") for name in expected}
        if expected != actual:
            raise ValueError(f"Source does not match {mode} baseline")
        checks[mode] = {
            "backend": expected,
            "files": {path.name: digest(path) for path in sorted((ARCHIVE / "paired" / mode).glob("*.json"))},
        }
    return checks


def mode_product(service, mode, snapshots):
    expansion = None
    if mode in TERM_KINDS:
        def frozen(question, clues):
            # Follow-ups with new clues have a different semantic input and no captured response.
            return snapshots.get(question) if not clues else None

        expansion = RecallExpansion(frozen, kinds=TERM_KINDS[mode])
    return TemporalRecall(
        service, anchor_limit=int(mode.rpartition("-k")[2]) if "-k" in mode else 5,
        structured=mode != "a-only", two_stage=mode != "b-only", expansion=expansion,
    )


def native_branch(result, label):
    expected = set(label["answers"])
    return not result.alternatives and bool(expected)


def diagnostics(bench, evaluation, question, label, session):
    owner, query, filters, context = evaluation.p6.input_only(question)
    recall = bench.product
    intent = recall.classify(query, filters)
    first = session["turns"][0]
    predicted = first.get("intent") or asdict(intent)
    prediction = predicted["task"]
    reference = evaluation.p6.reference_task(label)
    reference_direction = label["direction"]
    direction = predicted["direction"] if predicted["relative"] or predicted["hop"] else None
    targets, anchors = set(label["answers"]), set(label["anchors"])
    probe = next(iter(first["anchors"]), {})
    routes = first["routes"]
    candidate_ids = list(dict.fromkeys([
        *(first["items"] + first["candidates"] if first["role"] == "target" else ()),
        *(event_id for route in routes for event_id in route["eligible"]),
    ]))
    if first["status"] == "answered" and first.get("attribute_source") is False:
        session["unsupported"] = True
    if any(turn.get("attribute_source") is False for turn in session["turns"]):
        session["unsupported"] = True
    debug = {
        "predicted_task": prediction, "reference_task": reference,
        "alternatives": [item["task"] for item in predicted["alternatives"]],
        "classification_correct": (evaluation.p6.classification_family(prediction) ==
                                   evaluation.p6.classification_family(reference)) if reference != "undetermined" else None,
        "direction_correct": direction == reference_direction if reference_direction in {"next", "prev"} else None,
        "predicted_direction": direction, "anchor_text": predicted["anchor"],
        "anchor_hits": {str(k): bool(anchors.intersection(probe.get("retrieved", [])[:k])) for k in K_VALUES},
        "explorable_hit": bool(anchors.intersection(probe.get("explorable", ()))),
        "position_hit": any(route.get("valid_position") and route["start"] in anchors for route in routes),
        "valid_position_starts": list(dict.fromkeys(route["start"] for route in routes if route.get("valid_position"))),
        "role_candidates": candidate_ids,
        "target_hits": {str(k): bool(targets.intersection(candidate_ids[:k])) for k in (5, 10)},
        "target_recall": {str(k): len(targets.intersection(candidate_ids[:k])) / len(targets)
                          for k in (5, 10)} if targets else {},
        "targets_found": sorted(targets.intersection(candidate_ids)),
        "raw_model_used": any(row.get("snapshot") for turn in session["turns"] for row in turn["expansion"]),
        "expansion_applied": any(row.get("applied") for turn in session["turns"] for row in turn["expansion"]),
    }
    diagnostic_class = {"classification_correct": debug["classification_correct"],
                        "direction_correct": debug["direction_correct"]}
    effective_probe = probe.copy()
    if probe:
        probe.update(plausible=probe.get("explorable", probe["plausible"]))
    debug["failure"] = previous["failure"](session, label, diagnostic_class)
    if probe:
        probe.update(effective_probe)
    debug["oracle"] = {}
    if (reference in PATH_TASKS and native_branch(intent, label)
            and (intent.anchor or reference == "temporal_range")
            and (reference not in {"adjacent", "exact_hop"} or intent.hop is not None)
            and (reference != "first_matching" or intent.condition)):
        oracle = recall._temporal(owner, replace(intent, task=reference), filters, 10, context)
        debug["oracle"]["task_only"] = exact_answer(oracle, targets)
    if (intent.task in PATH_TASKS and direction and len(anchors) == 1 and native_branch(intent, label)
            and (anchor := recall.repository.get_event(owner, next(iter(anchors)))) and anchor.get("trip_id")):
        oracle = recall._temporal(owner, intent, filters, 10, {
            "recall_selected": True, "trip_id": anchor["trip_id"], "event_id": anchor["id"],
            "version": anchor["version"],
        })
        debug["oracle"]["anchor_only"] = exact_answer(oracle, targets)
    if question["case_id"] in FIXED_STRUCTURES and targets:
        fixed = classify_temporal_recall(FIXED_STRUCTURES[question["case_id"]], filters, structured=True)
        if fixed.task in PATH_TASKS:
            oracle = recall._temporal(owner, fixed, filters, 10, context)
            debug["oracle"]["fixed_structure"] = exact_answer(oracle, targets)
    return debug


def exact_answer(result, targets):
    return result.status == "answered" and result.complete is not False and set(previous["ids"](result.items)) == targets


def pilot_ranks(bench, evaluation, question, snapshots):
    owner, query, filters, context = evaluation.p6.input_only(question)
    if query not in snapshots:
        return {}
    recall = bench.product
    intent = recall.classify(query, filters)
    role = "anchor" if intent.anchor and intent.task in PATH_TASKS else "target"
    text = _anchor_search_text(intent) if role == "anchor" else query
    source_text = intent.anchor if role == "anchor" else query
    scope = list(recall._events(owner, filters))
    if role == "anchor":
        scope = [event for event in scope if event.get("trip_id") and not _excluded(event, filters, anchor=True)]
    ranked = recall._hybrid(owner, text, scope, filters=filters)[:3]

    def channels(mode):
        expansion = mode_product(recall.search, mode, snapshots).expansion
        terms = expansion.request(owner, query).terms(role, source_text)
        variants = [recall._hybrid(owner, phrase, scope, filters=filters)[:3] for phrase in terms]
        return {channel: [row[0]["id"] for row, _ in fuse_rankings(
            ranked[index], [variant[index] for variant in variants], key=lambda row: row[0]["id"],
            k=recall.search.rrf_k,
        )[:10]] for index, channel in enumerate(("rrf", "bm25", "e5"))} | {"terms": list(terms)}

    return {
        "role": role, "query": text, "scope_size": len(scope),
        "unexpanded": {channel: [row[0]["id"] for row in ranked[index][:10]]
                       for index, channel in enumerate(("rrf", "bm25", "e5"))},
        **{mode: channels(mode) for mode in TERM_KINDS},
    }


def run(args):
    import torch

    sealed = verify_baselines()
    evaluation = previous["load"]("structured_recall_frozen_explore", FROZEN_RUN / "source/explore.py")
    evaluation.HERE = previous["OLD"]
    torch.set_num_threads(2)
    settings, model = evaluation.p6._model()
    work = HERE / args.run
    snapshot_log = HERE / "luna-pilot/snapshots.jsonl"
    rows = [json.loads(line) for line in snapshot_log.read_text(encoding="utf-8").splitlines()] if snapshot_log.exists() else []
    snapshots = {row["question"]: ExpansionOutput.model_validate(row["output"])
                 for row in rows if row["status"] == "success"}
    modes = args.mode or MODES
    file_hash = {name: digest(ROOT / f"backend/{name}.py")
                 for name in ("retrieval", "temporal_recall", "recall_session", "recall_expansion")}
    write(work / "checkpoint.json", {
        "baseline": sealed, "backend": file_hash, "runner": digest(Path(__file__)),
        "snapshots": digest(snapshot_log) if snapshot_log.exists() else None,
    })
    for band, corpus, questions, labels in evaluation.inputs():
        if args.cohort and band not in args.cohort:
            continue
        service = evaluation.existing._build_search(corpus, settings, model)
        bench = evaluation.Benchmark(corpus, service)
        archived = read(ARCHIVE / f"paired/k5/{band}.json")
        single = read(ARCHIVE / f"paired/single/{band}.json")
        assert [q["case_id"] for q in questions] == [row["sessions"][2]["id"] for row in archived] == [
            row["sessions"][2]["id"] for row in single
        ]
        assert all(row["label"] == labels[q["case_id"]] and row["query"] == q["query_text"] for q, row in zip(questions, archived))
        assert all(left["raw"] == right["raw"] for left, right in zip(single, archived))
        for mode in modes:
            if ("-k" in mode or mode.startswith("luna")) and band != "luna-B20":
                continue
            output = work / mode / f"{band}.json"
            if output.exists():
                raise FileExistsError(output)
            bench.product = mode_product(service, mode, snapshots)
            results = []
            print(band, mode, len(questions), flush=True)
            for question in questions:
                case = question["case_id"]
                label = labels[case]
                timing = previous["runtime"](bench.product, question)
                # Main end-to-end run uses the exact archived interaction simulation.
                started = perf_counter_ns()
                session = simulate(bench, evaluation, question, label, 2)
                elapsed = (perf_counter_ns() - started) / 1_000_000
                analysis = diagnostics(bench, evaluation, question, label, session)
                record = {"label": label, "query": question["query_text"], "session": session,
                          "analysis": analysis, "session_ms": elapsed, "timing": timing}
                if band == "luna-B20" and mode == "b-a":
                    record["pilot_ranks"] = pilot_ranks(bench, evaluation, question, snapshots)
                results.append(record)
            write(output, results)
            print("saved", output.name, Counter(row["analysis"]["failure"] for row in results), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--cohort", action="append")
    parser.add_argument("--mode", action="append", choices=MODES)
    run(parser.parse_args())
