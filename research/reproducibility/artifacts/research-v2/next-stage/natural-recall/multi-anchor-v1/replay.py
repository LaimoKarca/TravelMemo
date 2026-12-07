"""Paired offline evaluation of the archived and experimental recall flows."""

import argparse
from collections import Counter
from dataclasses import replace
from pathlib import Path
from statistics import fmean
import sys
from time import perf_counter_ns

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
OLD = HERE.parent / "recovery-and-retrieval-v1"
PRIOR = HERE.parent / "recall-loss-v1"
FROZEN = OLD / "results/v5"
CONFIGS = ("single", "k1", "k3", "k5", "k10")
K_VALUES = (1, 3, 5, 10)
BASE_MODULES = ("retrieval", "temporal_recall", "recall_session")
PATH_TASKS = {"adjacent", "exact_hop", "first_matching", "temporal_match", "temporal_range"}
sys.path[:0] = [str(ROOT), str(OLD), str(HERE.parent / "p6-v1")]

from p6_common import digest, read, write

prior = __import__("runpy").run_path(str(PRIOR / "replay.py"))
load = prior["load"]


def ids(items):
    return [item["event"]["id"] for item in items]


def candidates(state):
    return [row.event_id for row in state.candidates]


class Trace:
    def __init__(self):
        self.anchors = []
        self.routes = []
        self.predicates = []
        self.target_evidence = set()
        self.scanned = 0
        self.snapshot_reads = 0

    def __call__(self, frame, action, value):
        if action != "return" or frame.f_globals.get("__name__") != "backend.temporal_recall":
            return
        loc = frame.f_locals
        name = frame.f_code.co_name
        if name == "_anchor":
            probe = loc.get("probe")
            if probe is None:
                selected = value[0]["id"] if isinstance(value, tuple) else None
                plausible = [selected] if selected else ids(value.candidates) if value else []
                ranked = [row[0]["id"] for row in loc.get("ranked", ())]
            else:
                selected, plausible, ranked = (
                    probe.confirmed, [event["id"] for event, _ in probe.plausible], probe.retrieved,
                )
            self.anchors.append({"retrieved": ranked or plausible, "plausible": plausible, "confirmed": selected,
                                 "basis": probe.source if probe else "legacy",
                                 "query": loc.get("lexical_query", loc["intent"].anchor)})
        if name in {"_temporal", "_temporal_path"} and loc.get("anchor") and "steps" in loc:
            self.routes.append({
                "start": loc["anchor"]["id"], "end": loc["end"]["id"] if loc.get("end") else None,
                "scope": [event["id"] for event in loc["steps"]],
                "eligible": [item["event"]["id"] for item in (*value.items, *value.candidates)] if value else [],
                "status": value.status if value else None,
                "reason": value.message if value else None,
            })
        if name == "_matches":
            self.scanned += 1
            if value is True:
                self.predicates.append(loc["event"]["id"])
        if name == "_path_detail":
            self.snapshot_reads += 1
        if value is not None and name in {"_single_temporal_match", "_range_result", "_attribute_result", "resolve"}:
            if value.status == "answered":
                self.target_evidence.update(ids(value.items))


def capture(state, result, sent, trace):
    return {
        "input": sent, "status": result.status, "state": state.status, "role": state.candidate_role,
        "anchor_side": state.anchor_side, "candidates": candidates(state),
        "visible": [row["event_id"] for row in state.public()["candidates"]],
        "items": ids(result.items), "message": result.message, "asked": list(state.asked),
        "anchors": trace.anchors, "routes": trace.routes, "predicates": list(dict.fromkeys(trace.predicates)),
        "supported": sorted(trace.target_evidence),
        "branch_evidence": getattr(result, "branch_evidence", {}),
        "selected_target": state.selected_target.event_id if state.selected_target else None,
        "target_exclusions": sorted(state.active_exclusions("event", "target")),
        "anchor_exclusions": sorted(state.active_exclusions("event", "anchor")),
        "trip_exclusions": sorted(state.active_exclusions("trip")),
    }


def simulate(bench, explore, question, label, budget):
    from backend.recall_session import RecallInteraction
    from backend.temporal_recall import classify_temporal_recall

    owner = question["owner_id"]
    target, anchors = set(label["answers"]), set(label["anchors"])
    intent = classify_temporal_recall(question["query_text"])
    interaction = RecallInteraction(bench.product, budget=min(2, budget), negative_feedback=True)
    sent = question["query_text"]
    used = set()
    state = None
    turns = []
    confirmed_at = None
    negative = wrong = unsupported = proposed = shown = False
    negative_effective = recovered = False
    answered = invalid_ask = no_new_information = unnecessary = 0
    third = False
    for _ in range(budget + 3):
        trace = Trace()
        before = state
        sys.setprofile(trace)
        try:
            state, result = interaction.step(owner, sent, state, force_direct=True, allow_third=budget == 3)
        finally:
            sys.setprofile(None)
        if before and state.id != before.id:
            raise RuntimeError(f"Simulator unexpectedly reset {question['case_id']}")
        turn = capture(state, result, sent, trace)
        turns.append(turn)
        asked = len(state.asked)
        new_ask = asked > (len(before.asked) if before else 0)
        third |= asked == 3
        if new_ask:
            invalid_ask += int(len(set(state.asked)) != asked or (before is not None and state.no_information >= 2))
            unnecessary += int(label["decision"] == "answer" and len(target) == 1
                               and turn["role"] == "target" and set(turn["candidates"]) == target
                               and target <= set(turn["supported"]))
        if before and before.asked and before.status == "active":
            no_new_information += int(
                state.no_information > 0 or (
                    turn["candidates"] == turns[-2]["candidates"]
                    and turn["role"] == turns[-2]["role"]
                    and turn["target_exclusions"] == turns[-2]["target_exclusions"]
                    and turn["anchor_exclusions"] == turns[-2]["anchor_exclusions"]
                    and turn["trip_exclusions"] == turns[-2]["trip_exclusions"]
                    and result.status != "answered"
                )
            )
        shown |= turn["role"] == "target" and bool(target.intersection(turn["visible"]))
        if result.status == "answered":
            answered += 1
            exact = bool(target and set(turn["items"]) == target)
            proposed |= exact
            unsupported |= label["decision"] in {"clarify", "insufficient"} or bool(set(turn["items"]) - target)
            if intent.attribute:
                from backend.temporal_recall import _attribute_evidence
                unsupported |= any(not _attribute_evidence(intent.attribute, item["event"]["notes"]) for item in result.items)
            unsupported |= any(
                not bench.product.verify_evidence(owner, proof)
                for item in result.items if (proof := item.get("temporal_evidence"))
            )
            if state.status == "confirmed" and exact:
                confirmed_at = asked
                recovered = negative_effective
                break
        trip_ids = {bench.timeline.events[key]["trip_id"] for key in anchors | target}
        wrong |= bool(anchors.intersection(turn["anchor_exclusions"]) or target.intersection(turn["target_exclusions"])
                      or trip_ids.intersection(turn["trip_exclusions"]))
        negative_effective |= bool(turn["anchor_exclusions"] or turn["target_exclusions"] or turn["trip_exclusions"])
        if state.status == "unresolved" or (state.status == "proposed" and (
            len(state.candidates) != 1 or not target or set(turn["items"]) != target
        )):
            break
        role = state.anchor_side if state.candidate_role == "anchor" else "target"
        explicit_end = {label["range_end"]} if label.get("range_end") in bench.timeline.events else set()
        expected = {"start": anchors, "end": explicit_end, "target": target}[role]
        # A fixed date cue is issued at most once per role when the references agree.
        dates = {bench.timeline.events[key]["date"] for key in expected}
        cue = next(iter(dates)) if len(dates) == 1 else ""
        sent, used_cue, denied = explore.human_reply(state, expected, cue, role in used)
        if used_cue:
            used.add(role)
        negative |= denied
    first = turns[0]
    return {
        "id": question["case_id"], "owner": owner, "budget": budget,
        "target": bool(target), "single": len(target) == 1 and label["decision"] == "answer",
        "first_complete": bool(target and first["status"] == "answered" and set(first["items"]) == target),
        "ever_visible": shown, "proposed_complete": proposed, "confirmed_at": confirmed_at,
        "asked": len(state.asked), "asked_third": third, "negative": negative, "wrong_exclusion": wrong,
        "negative_recovered": recovered, "answered": answered, "unsupported": unsupported,
        "invalid_asks": invalid_ask, "ineffective_asks": no_new_information, "unnecessary_asks": unnecessary,
        "appropriate_stop": confirmed_at is not None or (label["decision"] in {"clarify", "insufficient"}
                                                        and not unsupported and state.status == "unresolved"),
        "turns": turns,
    }


def scored_anchor(recall, owner, query, label, intent, filters, context, extra_clue):
    from backend.temporal_recall import AnchorProbe, _anchor_search_text

    if intent.task not in PATH_TASKS or not intent.anchor:
        return {}
    variants = {
        "whole_question": (query, []),
        "current_anchor": (f"{intent.anchor} {intent.anchor_activity or ''}".strip(), []),
        "decomposed": (_anchor_search_text(intent), []),
        "supplemented": (_anchor_search_text(intent), [extra_clue] if extra_clue else []),
    }
    rows = {}
    for name, (text, clues) in variants.items():
        probe = AnchorProbe()
        recall._anchor(owner, intent, {**filters, "soft_anchor_clues": clues}, context, probe=probe, query_override=text)
        rows[name] = {"query": probe.query or text, "rrf_ran": bool(probe.query), "retrieved": probe.retrieved,
                      "plausible": [event["id"] for event, _ in probe.plausible], "confirmed": probe.confirmed,
                      "recall": {str(k): bool(set(label["anchors"]).intersection(probe.retrieved[:k])) for k in K_VALUES}}
    return rows


def experiments(bench, question, label, explore):
    from backend.temporal_recall import classify_temporal_recall
    owner, query, filters, context = explore.p6.input_only(question)
    intent = classify_temporal_recall(query, filters)
    operator = explore.p6.reference_task(label)
    direction = explore.p6.claimed_direction(query, intent)
    row = {"predicted_task": intent.task, "reference_task": operator, "predicted_direction": direction,
           "reference_direction": label["direction"], "scope": intent.scope,
           "classification_correct": (explore.p6.classification_family(intent.task) ==
                                      explore.p6.classification_family(operator)) if operator != "undetermined" else None,
           "direction_correct": direction == label["direction"] if label["direction"] in {"next", "prev"} else None}
    anchor_dates = {bench.timeline.events[key]["date"] for key in label["anchors"]}
    cue = next(iter(anchor_dates)) if len(anchor_dates) == 1 else ""
    row["variants"] = scored_anchor(bench.product, owner, query, label, intent, filters, context, cue)
    target = set(label["answers"])
    row["oracle"] = {}
    if operator in PATH_TASKS:
        # Override only the requested diagnostic variable. Leave parsed direction, condition and scope untouched.
        task = replace(intent, task=operator)
        if ((task.anchor or task.task == "temporal_range") and
                (task.task not in {"adjacent", "exact_hop"} or task.hop is not None) and
                (task.task != "first_matching" or task.condition)):
            res = bench.product._temporal(owner, task, filters, 10, context)
            row["oracle"]["task_only"] = {"status": res.status, "ids": ids(res.items),
                                           "complete_match": res.status == "answered" and bool(target) and set(ids(res.items)) == target}
    if intent.task in PATH_TASKS and direction and len(label["anchors"]) == 1:
        anchor = bench.product.repository.get_event(owner, label["anchors"][0])
        if anchor and anchor["trip_id"]:
            ctx = {"recall_selected": True, "trip_id": anchor["trip_id"], "event_id": anchor["id"],
                   "version": anchor["version"]}
            res = bench.product.resolve(owner, query, filters=filters, context=ctx)
            row["oracle"]["anchor_only"] = {"status": res.status, "ids": ids(res.items),
                                             "complete_match": res.status == "answered" and bool(target) and set(ids(res.items)) == target}
    return row


def failure(row, label, debug):
    turn = row["turns"][0]
    anchors, targets = set(label["anchors"]), set(label["answers"])
    first_anchor = next(iter(turn["anchors"]), {})
    path = [route for route in turn["routes"] if route["start"] in anchors]
    if row["first_complete"]:
        return "complete"
    if label["decision"] in {"clarify", "insufficient"} and turn["status"] == {
        "clarify": "needs_clarification", "insufficient": "insufficient_evidence",
    }[label["decision"]]:
        return "reference_nonanswer"
    if debug["classification_correct"] is False:
        return "task"
    if debug["direction_correct"] is False:
        return "direction"
    if anchors:
        if not anchors.intersection(first_anchor.get("retrieved", ())) and not anchors.intersection(first_anchor.get("plausible", ())):
            return "anchor_retrieval"
        if not anchors.intersection(first_anchor.get("plausible", ())):
            return "anchor_plausibility"
        if not path:
            return "anchor_not_explored"
        if not any(targets.intersection(route["scope"]) for route in path):
            return "target_outside_path"
        if not targets.intersection(turn["predicates"]):
            return "target_condition"
    if targets.intersection(turn["supported"]):
        return "answer_gate"
    return "not_enough_target_evidence"


def runtime(product, question):
    from backend.recall_session import RecallInteraction

    repository = product.repository
    calls = Counter()
    originals = {}
    for name in ("get_trips", "get_trip_detail", "get_event", "get_trip", "list_standalone_events"):
        original = getattr(repository, name)
        originals[name] = original

        def counted(*args, _method=name, _original=original, **kwargs):
            calls[_method] += 1
            return _original(*args, **kwargs)

        setattr(repository, name, counted)
    try:
        interaction = RecallInteraction(product, budget=2)
        begin = perf_counter_ns()
        interaction.step(question["owner_id"], question["query_text"], force_direct=True, allow_third=False)
        elapsed = (perf_counter_ns() - begin) / 1e6
    finally:
        for name, original in originals.items():
            setattr(repository, name, original)
    return {"ms": elapsed, "repository_calls": dict(calls)}


def run(args):
    if args.mode == "single":
        expected = read(PRIOR / "paired-release/after/checkpoint.json")["code"]
        for name in BASE_MODULES:
            relative = f"backend/{name}.py"
            source = HERE / "baseline" / relative
            if digest(source) != expected[relative]:
                raise ValueError(f"Baseline mismatch for {relative}")
            load(f"backend.{name}", source)
    from backend.temporal_recall import TemporalRecall
    import torch

    explore = load("multi_anchor_frozen_explore", FROZEN / "source/explore.py")
    explore.HERE = OLD  # The archived runner references the original cohort locations.
    torch.set_num_threads(2)
    settings, model = explore.p6._model()
    modes = CONFIGS[1:] if args.mode == "variants" else (args.mode,)
    output_root = HERE / args.run
    source = HERE / "baseline" if args.mode == "single" else ROOT
    checkpoint = {
        "backend": {name: digest(source / "backend" / f"{name}.py") for name in BASE_MODULES},
        "replay": digest(Path(__file__)), "archived_runner": digest(FROZEN / "source/explore.py"),
        "cohorts": args.cohort,
    }
    write(output_root / f"{args.mode}-checkpoint.json", checkpoint)
    for band, corpus, questions, labels in explore.inputs():
        if args.cohort and band not in args.cohort:
            continue
        service = explore.existing._build_search(corpus, settings, model)
        bench = explore.Benchmark(corpus, service)
        frozen = {
            (row["id"], row["method"]): row["result"]["ranked_ids"]
            for row in read(PRIOR / "paired-release/after" / band / "ranking.json")
            if row["mode"] == "B" and row["method"] in {"bm25", "e5", "rrf"}
        }
        reference = {row["id"]: row for row in read(PRIOR / "paired-release/after" / band / "classifier.json")}
        raw_ranks = {}
        for question in questions:
            key = question["case_id"]
            owner, query, filters, _ = explore.p6.input_only(question)
            raw = {method: ids(bench._search(owner, query, filters, method)["items"]) for method in ("bm25", "e5", "rrf")}
            if any(result != frozen[key, method] for method, result in raw.items()):
                raise ValueError(f"Raw ranking differs from archive: {band} {key}")
            raw_ranks[key] = raw
        for mode in modes:
            output = output_root / mode / f"{band}.json"
            if output.exists():
                raise FileExistsError(output)
            if mode != "single":
                bench.product = TemporalRecall(service, anchor_limit=int(mode[1:]))
            rows = []
            print(mode, band, len(questions), flush=True)
            for question in questions:
                key = question["case_id"]
                _, query, _, _ = explore.p6.input_only(question)
                label = labels[key]
                timings = runtime(bench.product, question)
                sessions = [simulate(bench, explore, question, label, budget) for budget in range(4)]
                debug = experiments(bench, question, label, explore) if mode == "k5" else {
                    "classification_correct": reference[key]["correct"], "direction_correct": reference[key]["direction_correct"],
                }
                failure_stage = failure(sessions[2], label, debug)
                rows.append({"label": label, "query": query, "raw": raw_ranks[key], "sessions": sessions,
                             "analysis": debug, "failure": failure_stage, "timing": timings})
            write(output, rows)
            print("saved", mode, output.name, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=(*CONFIGS, "variants"))
    parser.add_argument("--cohort", action="append")
    parser.add_argument("--run", default="runs")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
