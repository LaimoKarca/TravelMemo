"""Score frozen synthetic recall inputs with the real local retrieval service."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import time
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from statistics import median

from backend.retrieval.directional_retrieval import RetrievalOptions
from backend.retrieval.store import MemorySearchStore
from experiments.fuzzy_recall.fuzzy_assistant import assert_isolated_output, write_json
from experiments.fuzzy_recall.fuzzy_evaluate import MODEL_DIR, _paired_difference, build_search
from experiments.fuzzy_recall.research_corpus import RELATIONAL


@dataclass(frozen=True)
class Condition:
    method: str
    options: RetrievalOptions | None = None


BASELINES = {name: Condition(name) for name in ("bm25", "e5", "rrf")}
BASELINES["next_baseline"] = Condition("next")
SEARCH_FILTERS = ("city", "category", "date_from", "date_to", "trip_id", "record_scope")


def development_conditions():
    gate = RetrievalOptions(
        intent_gate=True,
        decompose_query=False,
        anchor_limit=5,
        rerank_anchors=False,
        use_edges=True,
    )
    return {
        **BASELINES,
        "next_gate": Condition("next", gate),
        **{
            f"next_{stage}_{depth}": Condition(
                "next",
                replace(gate, decompose_query=True, anchor_limit=depth, rerank_anchors=rerank),
            )
            for stage, rerank in (("decompose", False), ("rerank", True))
            for depth in (5, 10, 20)
        },
    }


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def frozen_file(directory, name, manifest):
    path = directory / name
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest["inputs"].get(name):
        raise ValueError(f"Frozen input changed: {name}")
    return json.loads(raw)


def read_inputs(directory, split, v1, matched):
    if v1:
        if matched:
            raise ValueError("Matched exact inputs exist only for v2")
        corpus = read_json(v1)
        queries = [row for row in corpus["queries"] if row["split"] == split]
        return corpus, queries, queries
    manifest = read_json(directory / ("paired-manifest.json" if matched else "frozen.json"))
    stem = f"{split}{'-matched' if matched else ''}"
    corpus = frozen_file(directory, f"{stem}-inputs.json", manifest)
    return corpus, corpus["queries"], frozen_file(directory, f"{stem}-labels.json", manifest)


def is_relation(query):
    return query.get("query_type") == "relational" or query.get("slot") in RELATIONAL


def is_semantic_control(query):
    return query.get("slot") == "semantic_control" or query.get("query_type") == "semantic"


def validate_labels(queries, labels, events):
    if len(labels) != len(queries):
        raise ValueError("Every question requires exactly one scoring label")
    by_id = {label["query_id"]: label for label in labels}
    if len(by_id) != len(labels) or set(by_id) != {q["query_id"] for q in queries}:
        raise ValueError("Unknown, missing or duplicate question ID")
    for query in queries:
        label = by_id[query["query_id"]]
        sources = label["relevant_event_ids"]
        anchor = label.get("anchor_event_id")
        expected = label["expected"]
        if (
            expected not in {"unique", "multi", "clarify", "no_evidence"}
            or (expected == "unique" and len(sources) != 1)
            or (expected == "multi" and len(set(sources)) < 2)
            or (expected in {"clarify", "no_evidence"} and sources)
        ):
            raise ValueError("Outcome and labeled event count disagree")
        ids = [*sources, *label.get("alternative_event_ids", []), *([anchor] if anchor else [])]
        if any(
            event_id not in events or events[event_id]["owner_id"] != query["user_id"]
            for event_id in ids
        ):
            raise ValueError("Invalid or foreign labeled source")
        if label.get("direction") and label["expected"] == "unique":
            if not anchor or len(sources) != 1:
                raise ValueError("Directed labels require an anchor and one target")
            first, last = events[anchor], events[sources[0]]
            step = 1 if label["direction"] == "next" else -1
            if (first["trip_id"], first["position"] + step) != (last["trip_id"], last["position"]):
                raise ValueError("Directed label is not an adjacent visit")
    return by_id


def score_result(found, trace, label, event_owners, owner):
    """Use gold only after the actual service call, never to drive candidate filtering."""
    items = found["items"]
    ids = [item["event"]["id"] for item in items]
    if len(ids) != len(set(ids)) or any(event_owners.get(key) != owner for key in ids):
        raise RuntimeError("Duplicate, absent or cross-owner event in search results")
    expected, sources = label["expected"], label["relevant_event_ids"]
    target = sources[0] if expected == "unique" and len(sources) == 1 else None
    anchor, direction = label.get("anchor_event_id"), label.get("direction")
    rank = ids.index(target) + 1 if target in ids else None
    clarified = bool(found["clarification"])
    score = {
        "ranking": ids,
        "scores": [item["score"] for item in items],
        "raw_rank": rank,
        "decision_rank": None if clarified else rank,
        "clarified": clarified,
        "multi_recall_at_5": len(set(sources) & set(ids[:5])) / len(sources)
        if expected == "multi" and sources
        else None,
    }
    if anchor and direction and target:

        def exact_edge(row):
            return (
                row.get("anchor_id") == anchor
                and row.get("target_id") == target
                and row.get("direction") == direction
            )

        probe = trace.get("diagnostic_anchor_ids", [])
        actual = trace.get("anchor_ids", [])
        steps = trace.get("adjacency", [])
        if any(event_owners.get(key) != owner for key in (*probe, *actual)) or any(
            event_owners.get(row["anchor_id"]) != owner
            or event_owners.get(row["target_id"]) != owner
            for row in steps
        ):
            raise RuntimeError("Cross-owner graph candidate in search trace")
        relation = (items[0].get("relation") or {}) if items else {}
        score.update(
            {
                "correct_direction": trace.get("direction") == direction,
                **{f"anchor_recall_at_{depth}": anchor in probe[:depth] for depth in (5, 10, 20)},
                "anchor_attempted": anchor in actual,
                "correct_edge_seen": any(exact_edge(row) for row in steps),
                "correct_edge_eligible": any(exact_edge(row) and row["eligible"] for row in steps),
                "verified_top_1": rank == 1
                and not clarified
                and relation.get("anchor_id") == anchor
                and relation.get("direction") == direction
                and any(exact_edge(row) and row["eligible"] for row in steps),
            }
        )
    return score


def execute(service, query, condition, *, diagnostics):
    service.retrieval_options = condition.options
    trace = {}
    params = (
        {"trace": trace, "anchor_probe_depth": 20}
        if diagnostics and condition.method == "next"
        else {}
    )
    filters = {
        key: value for key, value in (query.get("filters") or {}).items() if key in SEARCH_FILTERS
    }
    found = service.search(
        query["user_id"],
        query["query_text"],
        filters=filters,
        limit=50,
        method=condition.method,
        **params,
    )
    if condition.method != "bm25" and found["vector_status"] != "ready":
        raise RuntimeError("Configured dense retriever did not complete")
    return found, trace


def collect(service, queries, labels, events, conditions):
    event_owners = {event_id: event["owner_id"] for event_id, event in events.items()}
    rows = []
    for index, query in enumerate(queries, 1):
        label = labels[query["query_id"]]
        row = {
            "query_id": query["query_id"],
            "owner": query["user_id"],
            "expected": label["expected"],
            "relation": is_relation(query),
            "semantic": is_semantic_control(query),
            "fuzzy_anchor": is_relation(query)
            and label["expected"] == "unique"
            and bool(label.get("anchor_event_id") and label.get("direction"))
            and query.get("variant", "weak") in {"no_name", "weak"},
            "variant": query.get("variant", query.get("slot", "unspecified")),
            "direction": label.get("direction"),
            "conditions": {},
        }
        for name, condition in conditions.items():
            found, trace = execute(service, query, condition, diagnostics=True)
            score = score_result(found, trace, label, event_owners, query["user_id"])
            row["conditions"][name] = {**score, "trace": trace}
        rows.append(row)
        if index % 25 == 0:
            print(f"Scored {index}/{len(queries)} questions", flush=True)
    return rows


def report_group(records, condition):
    unique = [r["conditions"][condition] for r in records if r["expected"] == "unique"]
    multi = [
        r["conditions"][condition]["multi_recall_at_5"] for r in records if r["expected"] == "multi"
    ]
    ambiguous = [
        r["conditions"][condition]["clarified"] for r in records if r["expected"] == "clarify"
    ]
    missing = [
        bool(r["conditions"][condition]["ranking"])
        for r in records
        if r["expected"] == "no_evidence"
    ]

    def ranks(kind):
        values = [row[kind] for row in unique]
        denominator = len(values)
        return {
            "denominator": denominator,
            "mrr_at_50": sum(1 / rank for rank in values if rank) / denominator
            if denominator
            else None,
            "success_at_1": sum(rank == 1 for rank in values) / denominator
            if denominator
            else None,
            "success_at_5": sum(bool(rank and rank <= 5) for rank in values) / denominator
            if denominator
            else None,
        }

    def rate(values):
        return {"denominator": len(values), "rate": sum(values) / len(values) if values else None}

    return {
        "queries": len(records),
        "rank_only": ranks("raw_rank"),
        "decision": ranks("decision_rank"),
        "clarified": sum(row["conditions"][condition]["clarified"] for row in records),
        "multi_recall_at_5": rate(multi),
        "expected_clarification": rate(ambiguous),
        "no_evidence_returned_candidates": rate(missing),
    }


ANCHOR_METRICS = (
    "correct_direction",
    "anchor_recall_at_5",
    "anchor_recall_at_10",
    "anchor_recall_at_20",
    "anchor_attempted",
    "correct_edge_seen",
    "correct_edge_eligible",
    "verified_top_1",
)


def reciprocal_rank(row, condition, mode):
    rank = row["conditions"][condition][mode]
    return 1 / rank if rank else 0


def summarize(rows, conditions):
    rel = [row for row in rows if row["relation"]]
    semantic = [row for row in rows if row["semantic"]]
    fuzzy = [row for row in rows if row["fuzzy_anchor"]]
    groups = {
        "overall": rows,
        "relational": rel,
        "semantic_controls": semantic,
        "fuzzy_anchor": fuzzy,
    }
    for direction in ("next", "prev"):
        groups[f"fuzzy_{direction}"] = [row for row in fuzzy if row["direction"] == direction]
    results = {}
    for name in conditions:
        results[name] = {key: report_group(group, name) for key, group in groups.items()}
        results[name]["semantic_rrf_identical"] = sum(
            all(
                row["conditions"][name][key] == row["conditions"]["rrf"][key]
                for key in ("ranking", "scores", "clarified")
            )
            for row in semantic
        )
        if conditions[name].method != "next":
            continue
        for group_name in ("fuzzy_anchor", "fuzzy_next", "fuzzy_prev"):
            group = groups[group_name]
            counts = {
                metric: sum(row["conditions"][name][metric] for row in group)
                for metric in ANCHOR_METRICS
            }
            results[name][group_name]["anchor_counts"] = counts
        paired = results[name]["fuzzy_anchor"]["vs_next_baseline"] = {
            metric: _paired_difference(
                (
                    row["owner"],
                    row["conditions"][name][metric],
                    row["conditions"]["next_baseline"][metric],
                )
                for row in fuzzy
            )
            for metric in ANCHOR_METRICS
        }
        results[name]["fuzzy_anchor"]["owners"] = len({row["owner"] for row in fuzzy})
        for metric, mode in (("mrr_at_50", "raw_rank"), ("decision_mrr_at_50", "decision_rank")):
            paired[metric] = _paired_difference(
                (
                    row["owner"],
                    reciprocal_rank(row, name, mode),
                    reciprocal_rank(row, "next_baseline", mode),
                )
                for row in fuzzy
            )
    return results


def select(results, conditions):
    baseline = results["next_baseline"]["fuzzy_anchor"]["anchor_counts"]
    candidates = []
    for name, condition in conditions.items():
        if condition.options is None or not condition.options.decompose_query:
            continue
        result = results[name]
        counts = result["fuzzy_anchor"]["anchor_counts"]
        valid = (
            result["semantic_rrf_identical"] == result["semantic_controls"]["queries"]
            and counts["anchor_recall_at_10"] > baseline["anchor_recall_at_10"]
            and counts["verified_top_1"] >= baseline["verified_top_1"]
        )
        quality = (
            counts["anchor_recall_at_10"],
            counts["verified_top_1"],
            counts["anchor_attempted"],
            -condition.options.anchor_limit,
        )
        candidates.append((valid, quality, name))
    eligible, _, name = max(candidates)
    return {
        "name": name,
        "eligible_for_candidate_default": eligible,
        "options": asdict(conditions[name].options),
    }


def latency_sample(service, queries, conditions, size):
    if size == 0:
        return {}
    rng = random.Random(20261129)
    by_kind = ([q for q in queries if is_relation(q)], [q for q in queries if not is_relation(q)])
    selected = [query for group in by_kind for query in rng.sample(group, min(len(group), size))]
    elapsed = defaultdict(list)
    quality_store, quality_model = service.store, service.embedder
    service.embedder = getattr(quality_model, "model", quality_model)
    service.store = MemorySearchStore(service.repository, embedder=service.embedder)
    try:
        for query in selected:
            methods = list(conditions.items())
            rng.shuffle(methods)
            for name, condition in methods:
                start = time.perf_counter()
                execute(service, query, condition, diagnostics=False)
                elapsed[name].append((time.perf_counter() - start) * 1000)
    finally:
        service.embedder, service.store = quality_model, quality_store
    report = {}
    for name, times in elapsed.items():
        ordered = sorted(times)
        report[name] = {
            "queries": len(ordered),
            "p50_ms": median(ordered),
            "p95_ms": ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))],
        }
    return report


def source_digest():
    repo = Path(__file__).resolve().parents[2]
    paths = (
        "experiments/fuzzy_recall/research_ranking.py",
        "experiments/fuzzy_recall/fuzzy_evaluate.py",
        "experiments/common/cache.py",
        "backend/retrieval/service.py",
        "backend/retrieval/directional_retrieval.py",
        "backend/retrieval/store.py",
        "backend/retrieval/embedding.py",
    )
    return hashlib.sha256(b"\0".join((repo / path).read_bytes() for path in paths)).hexdigest()


def evaluate(args):
    source = source_digest()
    selected = read_json(args.selection) if args.selection else None
    if selected and selected["source_sha256"] != source:
        raise ValueError(
            "Ranker changed after development. Freeze a matching setting before replay"
        )
    if (args.split == "test" or args.v1 or args.matched) and selected is None:
        raise ValueError("Seal a selected development configuration before opening the test split")
    if selected:
        manifest = read_json(args.inputs / "frozen.json")
        dev_inputs = {
            name: manifest["inputs"][name] for name in ("dev-inputs.json", "dev-labels.json")
        }
        if selected["development_inputs"] != dev_inputs:
            raise ValueError("Selected setting came from a different development corpus")
    corpus, queries, labels = read_inputs(args.inputs, args.split, args.v1, args.matched)
    if corpus.get("synthetic") is not True or not queries:
        raise ValueError("Only nonempty synthetic research inputs are supported")
    if {q["split"] for q in queries} != {args.split}:
        raise ValueError("Research input contains an unexpected split")
    events = {event["id"]: event for event in corpus["events"]}
    conditions = (
        {**BASELINES, "next_candidate": Condition("next", RetrievalOptions(**selected["options"]))}
        if selected
        else development_conditions()
    )
    by_id = validate_labels(queries, labels, events)
    service = build_search(
        corpus,
        model_dir=args.model_dir,
        cache_path=args.cache,
        owners={q["user_id"] for q in queries},
    )
    rows = collect(service, queries, by_id, events, conditions)
    if not selected:
        selected = select(summarize(rows, conditions), conditions)
        selected["source_sha256"] = source
        selected["split"] = args.split
        manifest = read_json(args.inputs / "frozen.json")
        selected["development_inputs"] = {
            name: manifest["inputs"][name] for name in ("dev-inputs.json", "dev-labels.json")
        }
    conditions["next_no_edges"] = Condition(
        "next", replace(RetrievalOptions(**selected["options"]), use_edges=False)
    )
    without_edges = collect(
        service, queries, by_id, events, {"next_no_edges": conditions["next_no_edges"]}
    )
    for row, ablation in zip(rows, without_edges, strict=True):
        row["conditions"].update(ablation["conditions"])
    result = {
        "split": args.split,
        "population": "v1" if args.v1 else "v2_matched_exact" if args.matched else "v2",
        "source_sha256": source,
        "selection": selected,
        "conditions": summarize(rows, conditions),
        "uncached_latency": latency_sample(service, queries, conditions, args.latency_per_kind),
    }
    args.output.mkdir(parents=True, exist_ok=True)
    write_json(args.output / "summary.json", result)
    write_json(args.output / "selection.json", selected)
    with (args.output / "rows.jsonl").open("w", encoding="utf-8") as output:
        for row in rows:
            output.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(
        json.dumps({"split": args.split, "questions": len(rows), "selection": selected}), flush=True
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, default=Path("data/research-v2/corpus"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--v1", type=Path)
    parser.add_argument("--matched", action="store_true")
    parser.add_argument("--selection", type=Path)
    parser.add_argument("--model-dir", type=Path, default=MODEL_DIR)
    parser.add_argument("--cache", type=Path, default=Path("data/research-v2/ranking-passages.npz"))
    parser.add_argument("--latency-per-kind", type=int, default=8)
    args = parser.parse_args()
    assert_isolated_output(args.output)
    assert_isolated_output(args.cache.parent)
    if args.latency_per_kind < 0:
        parser.error("--latency-per-kind must be nonnegative")
    evaluate(args)


if __name__ == "__main__":
    main()
