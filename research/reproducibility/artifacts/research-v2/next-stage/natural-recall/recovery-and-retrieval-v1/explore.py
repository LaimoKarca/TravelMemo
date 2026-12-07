"""Local E5 and existing labels only. Reports are post-hoc exploratory results."""

from collections import Counter
from pathlib import Path
from statistics import fmean
from time import perf_counter_ns
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "p6-v1"))
import p6_eval as p6
from p6_common import read, write, seal, ROOT
from p6_data import corpus_index, validate_label
from backend.recall_session import RecallInteraction
from backend.temporal_recall import RecallResult, classify_temporal_recall
from experiments import recall_v3_eval as existing


class Benchmark(p6.ResearchBenchmark):
    oracle_anchor = None

    def _anchor_pool(self, owner, intent, filters):
        if self.oracle_anchor:
            event = self.timeline.events.get(self.oracle_anchor)
            if event and event["owner_id"] == owner and (
                not filters.get("trip_id") or filters["trip_id"] == event["trip_id"]
            ):
                return [event["id"]], event["id"]
        parsed = self.product._anchor(owner, intent, filters, None)
        if isinstance(parsed, RecallResult):
            return [row["event"]["id"] for row in parsed.candidates[:existing.MAX_ANCHORS]], None
        return [parsed[0]["id"]], parsed[0]["id"]


def inputs():
    source = HERE.parent / "formal-v1"
    revision = HERE.parent / "p6-v1/luna/revision"
    recovery = HERE / "recovery/v2"
    for band in ("20", "60"):
        yield f"luna-B{band}", read(source / f"corpus{band}.json"), read(revision / f"questions{band}.json"), read(revision / f"labels{band}.json")
    for name, corpus in (
        ("independent", HERE.parent / "p6-v1/independent/corpus.json"),
        ("sol20", HERE.parent / "sol-core-v1/runs/dev/diary-export/F20.json"),
        ("sol60", HERE.parent / "sol-core-v1/runs/dev/diary-export/F60.json"),
    ):
        records = [row for row in read(recovery / f"{name}.json") if row["candidate_label"] is not None]
        questions = [{"case_id": row["question_id"], "query_text": row["query_text"], "owner_id": row["owner_id"],
                      "context": None, "filters": {}} for row in records]
        yield name, read(corpus), questions, {row["question_id"]: row["candidate_label"] for row in records}


def classify_and_score(bench, questions, labels, index):
    end, classifier = p6.retrieval_rows(bench, questions)
    diagnostic, _ = p6.retrieval_rows(bench, questions, {key: p6.reference_task(label) for key, label in labels.items()})
    predicted = {row["id"]: row for row in classifier}
    for row in classifier:
        label = labels[row["id"]]
        reference = p6.reference_task(label)
        row.update(reference=reference, predicted_family=p6.classification_family(row["predicted"]),
                   reference_family=p6.classification_family(reference),
                   correct=p6.classification_family(row["predicted"]) == p6.classification_family(reference)
                   if reference != "undetermined" else None,
                   reference_direction=label["direction"],
                   direction_correct=row["direction"] == label["direction"] if label["direction"] in {"next", "prev"} else None)
    for row in end + diagnostic:
        label = labels[row["id"]]
        row.update(scores=p6._preflight.score(row["result"], label), core=bool(label.get("core")),
                   facets=label.get("facets", {}), gold_decision=label["decision"])
        row["failure"] = p6._status(row, label, predicted[row["id"]])
        row["source_support"] = p6._evidence(row, label, index)
    return end + diagnostic, classifier


def anchor_oracle(bench, questions, labels):
    rows = []
    for question in questions:
        key = question["case_id"]
        label = labels[key]
        parsed = classify_temporal_recall(question["query_text"], question["filters"])
        if (p6.reference_task(label) not in p6.TEMPORAL or len(label["anchors"]) != 1 or
                parsed.task not in p6.TEMPORAL or not p6.claimed_direction(question["query_text"], parsed)):
            continue
        bench.oracle_anchor = label["anchors"][0]
        try:
            for method in ("scan", "graph", "rerank", "rrf_time"):
                result = bench.execute_p6(question["owner_id"], question["query_text"], question["filters"], None, method)
                existing._verify_owner(bench.timeline, question["owner_id"], result)
                rows.append({"id": key, "method": method, "result": result, "scores": p6._preflight.score(result, label)})
        finally:
            bench.oracle_anchor = None
    return rows


def human_reply(state, expected_ids, clue, used):
    """Fixed actor policy. Ground truth is used by this simulator and scorer only."""
    if state.status == "proposed" and len(state.candidates) == 1 and state.candidates[0].event_id in expected_ids:
        return "對", used, False
    if not state.offered:
        return (f"我記得{clue}", True, False) if clue and not used else ("不知道", used, False)
    scope, offered = state.offered
    positive = any((row.event_id if scope == "event" else row.trip_id) == offered and row.event_id in expected_ids
                   for row in state.candidates)
    if positive:
        return "對", used, False
    if not expected_ids:
        return "不知道", used, False
    if clue and not used:
        return f"不是，我記得{clue}", True, True
    return "不是", used, True


def simulate(bench, question, label, budget, negative):
    owner = question["owner_id"]
    target = set(label["answers"])
    anchors = set(label["anchors"])
    interaction = RecallInteraction(bench.product, budget=budget, negative_feedback=negative)
    scene = [bench.timeline.events[key] for key in sorted(target)]
    dates = {row["date"] for row in scene}
    # A fixed low-information hint. Event identities stay in the simulator.
    clue = next(iter(dates)) if len(dates) == 1 else ""
    state, result = interaction.step(owner, question["query_text"], allow_third=False)
    if state is None:
        # Direct queries without the UI recall marker still have ranking output.
        state, result = interaction.step(owner, question["query_text"],
                                        feedback=None, allow_third=False, force_direct=True)
    if state is None:
        raise RuntimeError(f"Cannot simulate initial request {question['case_id']}")
    first = bool(target and state.candidate_role == "target" and state.candidates and
                 state.candidates[0].event_id in target)
    turns, used = [], False
    confirmed_at = None
    hit = bool(target.intersection(row.event_id for row in state.candidates))
    wrong_exclusion = False
    negative_turn = False
    proposed = False
    unsupported = False
    sent = question["query_text"]
    for _ in range(budget + 2):
        items = {item["event"]["id"] for item in result.items}
        if result.status == "answered":
            proposed |= bool(target and items == target)
            unsupported |= label["decision"] in {"insufficient", "clarify"} or bool(items - target)
        event_targets = state.active_exclusions("event", "target")
        event_anchors = state.active_exclusions("event", "anchor")
        events = event_targets | event_anchors
        trips = state.active_exclusions("trip")
        protected = target | anchors
        wrong_exclusion |= bool(target.intersection(event_targets) or anchors.intersection(event_anchors) or {
            bench.timeline.events[key]["trip_id"] for key in protected
        }.intersection(trips))
        turns.append({"user": sent, "status": result.status, "response": result.message,
                      "candidate_ids": [row.event_id for row in state.candidates],
                      "proposed_ids": sorted(items) if result.status == "answered" else [],
                      "excluded_event_ids": sorted(events), "excluded_trip_ids": sorted(trips),
                      "excluded_anchor_ids": sorted(event_anchors), "excluded_target_ids": sorted(event_targets),
                      "asked": state.asked.copy(), "state": state.status})
        if state.status == "confirmed":
            if target and items == target:
                confirmed_at = len(state.asked)
            break
        if state.status == "unresolved":
            break
        if state.status == "proposed" and (len(state.candidates) != 1 or not items == target):
            break
        expected_ids = anchors if state.candidate_role == "anchor" else target
        sent, used, negated = human_reply(state, expected_ids, clue, used)
        negative_turn |= negated
        session = state.id
        following, response = interaction.step(owner, sent, state, allow_third=False)
        if not following or following.id != session:
            turns.append({"user": sent, "unexpected_task_reset": True, "status": "unavailable"})
            break
        state, result = following, response
        hit |= bool(target.intersection(row.event_id for row in state.candidates))
    return {"id": question["case_id"], "owner": owner, "budget": budget, "negative_feedback": negative,
            "decision": label["decision"], "has_target": bool(target), "single_target": len(target) == 1,
            "first_candidate_hit": first, "ever_candidate_hit": hit,
            "proposed_correct": proposed, "confirmed_at": confirmed_at, "wrong_exclusion": wrong_exclusion,
            "negative_feedback_seen": negative_turn, "unsupported": unsupported, "clarification_turns": len(state.asked),
            "unnecessary_clarification": (turns[0]["status"] == "needs_clarification" and len(target) == 1
                                          and label["decision"] == "answer" and first
                                          and turns[0]["candidate_ids"] == sorted(target)),
            "appropriate_stop": (label["decision"] in {"insufficient", "clarify"} and not unsupported and
                                 state.status == "unresolved") or confirmed_at is not None,
            "turns": turns}


def ratio(rows, predicate):
    return {"n": len(rows), "hits": sum(predicate(row) for row in rows),
            "rate": fmean(bool(predicate(row)) for row in rows) if rows else None}


def interaction_metrics(rows):
    target = [row for row in rows if row["has_target"]]
    single = [row for row in target if row["single_target"]]
    negative = [row for row in rows if row["negative_feedback_seen"]]
    proposed = [row for row in rows if any(t["status"] == "answered" for t in row["turns"])]
    return {"n": len(rows), "first_turn_retrieval_at_1": ratio(target, lambda row: row["first_candidate_hit"]),
            "ever_candidate_hit": ratio(target, lambda row: row["ever_candidate_hit"]),
            "system_proposed": ratio(target, lambda row: row["proposed_correct"]),
            **{f"simulated_confirmation_at_{i}": ratio(single, lambda row, i=i: row["confirmed_at"] is not None and row["confirmed_at"] <= i)
               for i in (1, 2, 3)},
            "average_clarifications": fmean(row["clarification_turns"] for row in rows) if rows else None,
            "wrong_exclusion_rate": ratio(negative, lambda row: row["wrong_exclusion"]),
            "negative_recovery_rate": ratio([row for row in negative if row["has_target"]], lambda row: row["confirmed_at"] is not None),
            "unsupported_answer_rate": ratio(proposed, lambda row: row["unsupported"]),
            "unnecessary_clarification_rate": ratio([row for row in single if row["decision"] == "answer"],
                                                     lambda row: row["unnecessary_clarification"]),
            "appropriate_stop_rate": ratio(rows, lambda row: row["appropriate_stop"])}


def main():
    import argparse
    import torch

    parser = argparse.ArgumentParser()
    parser.add_argument("--run", default="v5")
    parser.add_argument("--cohort", action="append")
    args = parser.parse_args()
    torch.set_num_threads(4)
    root = HERE / "results" / args.run
    seal(root / "method-checkpoint.json", {
        name: ROOT / name for name in ("backend/temporal_recall.py", "backend/recall_session.py",
                                       "backend/retrieval.py", "experiments/recall_v3_eval.py")
    } | {"runner": Path(__file__), "p6_metrics": Path(p6.__file__)})
    settings, embedder = p6._model()
    for name, corpus, questions, labels in inputs():
        if args.cohort and name not in args.cohort:
            continue
        location = root / name
        if (location / "summary.json").exists():
            continue
        print(f"{name}: {len(questions)} questions", flush=True)
        index = corpus_index(corpus, strict=False)
        for row in questions:
            validate_label(labels[row["case_id"]], row["owner_id"], index)
        start = perf_counter_ns()
        bench = Benchmark(corpus, existing._build_search(corpus, settings, embedder))
        build_ms = (perf_counter_ns() - start) / 1e6
        if (location / "classifier.json").exists():
            rank = read(location / "outcomes.json")
            classifier = read(location / "classifier.json")
        else:
            rank, classifier = classify_and_score(bench, questions, labels, index)
            write(location / "outcomes.json", rank)
            write(location / "classifier.json", classifier)
        if (location / "oracle-anchor.json").exists():
            oracle = read(location / "oracle-anchor.json")
        else:
            oracle = anchor_oracle(bench, questions, labels)
            write(location / "oracle-anchor.json", oracle)
        scripts = [simulate(bench, row, labels[row["case_id"]], budget, negative)
                   for row in questions for budget, negative in ((0, False), (1, True), (2, False), (2, True), (3, True))]
        write(location / "interaction.json", scripts)
        summary = p6.summarize(rank, classifier)
        e2e = [row for row in rank if row["mode"] == "B"]
        summary["first_turn_rank_only"] = {
            method: ratio([row for row in e2e if row["method"] == method and
                           row["scores"]["target_recall_at_5"] is not None],
                          lambda row: bool(row["scores"]["mrr_at_50"] == 1))
            for method in ("bm25", "e5", "rrf", "scan")
        }
        summary["interaction"] = {f"{budget}:{int(negative)}": interaction_metrics([
            row for row in scripts if row["budget"] == budget and row["negative_feedback"] == negative])
            for budget, negative in ((0, False), (1, True), (2, False), (2, True), (3, True))}
        summary["oracle_anchor"] = {
            method: ratio([row for row in oracle if row["method"] == method and row["scores"]["target_set_at_size"] is not None],
                          lambda row: row["scores"]["target_set_at_size"]) for method in ("scan", "graph", "rerank", "rrf_time")
        }
        summary["build_ms"] = build_ms
        summary["graph_faults"] = existing._structural_faults()
        summary["disposition"] = dict(Counter(label["decision"] for label in labels.values()))
        write(location / "summary.json", summary)
        print(f"{name}: saved {len(rank)} ranking and {len(scripts)} dialogue rows", flush=True)


if __name__ == "__main__":
    main()
