"""Offline evaluation of natural recall, using only local E5 weights and frozen fixtures."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
from collections import defaultdict
from dataclasses import asdict, dataclass
from functools import lru_cache
from itertools import pairwise
from pathlib import Path
from statistics import fmean
from time import perf_counter_ns

from backend.core.config import Settings
from backend.retrieval.directional_retrieval import explicit_date, mentions_anchor_name, normalize_hint
from backend.retrieval.embedding import E5_MODEL_NAME, E5_REVISION, EmbeddingModel
from backend.retrieval.service import SearchService, compute_rrf
from backend.recall.temporal_recall import (
    Intent,
    TemporalRecall,
    _attribute_evidence,
    _repeat_anchor_is_unambiguous,
    classify_temporal_recall,
)
from backend.travel.store import MemoryTravelRepository

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "data/research-v2/next-stage/natural-recall"
MODEL_DIRECTORY = ROOT / "data/models/multilingual-e5-small"
LEXICAL_AND_DENSE = ("bm25", "e5", "rrf")
ORDERED = ("scan", "graph", "rerank")
METHODS = (*LEXICAL_AND_DENSE, "rrf_time", "legacy_next", *ORDERED)
TIME_SHORTLISTS = {"rrf_time": 5, "rrf_time_k10": 10}
DEV_METHODS = (*METHODS, "rrf_time_k10")
PATH_TASKS = {"adjacent", "exact_hop", "first_matching", "temporal_match", "temporal_range"}
ROUTE_NAMES = {
    "temporal_match": "conditional_after",
    "attribute_query": "direct",
    "premise": "direct",
}
MAX_HOPS = 8
MAX_ANCHORS = 10
RANK_CUTOFF = 50
RRF_K = 60


@dataclass(frozen=True)
class PathResult:
    event_ids: tuple[str, ...]
    source: str
    next_verified: bool


@dataclass(frozen=True)
class WalkResult:
    status: str
    paths: tuple[PathResult, ...] = ()


def rerank_groups(groups, anchor_ids, target_ranks):
    """Use the unchanged P4.5 E score and preserve each group's itinerary order."""
    anchor_ranks = {anchor_id: rank for rank, anchor_id in enumerate(anchor_ids, 1)}

    def score(group):
        anchor_id, paths = group
        anchor_score = 0.5 / (RRF_K + anchor_ranks[anchor_id])
        target_score = max(
            (
                0.5 / (RRF_K + target_ranks[path.event_ids[-1]])
                for path in paths
                if path.event_ids[-1] in target_ranks
            ),
            default=0,
        )
        return (-(anchor_score + target_score), anchor_id)

    return sorted(groups, key=score)


class Timeline:
    """Compare position lookup and explicit NEXT on one immutable event snapshot."""

    def __init__(self, events, edges):
        self.events = {event["id"]: event for event in events}
        if len(self.events) != len(events):
            raise ValueError("Duplicate event ID")
        self.by_position = {}
        self.bounds = defaultdict(list)
        self.forward = defaultdict(list)
        self.backward = defaultdict(list)
        for event in events:
            if event["trip_id"] is not None:
                key = (event["owner_id"], event["trip_id"], event["position"])
                if key in self.by_position:
                    raise ValueError("Duplicate position in one trip")
                self.by_position[key] = event
                self.bounds[key[:2]].append(event["position"])
        for left, right in edges:
            self.forward[left].append(right)
            self.backward[right].append(left)

    def _next_position(self, event, delta):
        return self.by_position.get(
            (event["owner_id"], event["trip_id"], event["position"] + delta)
        )

    def _edge_verified(self, left, right, delta):
        start, end = (left, right) if delta == 1 else (right, left)
        return self.forward.get(start["id"], []) == [end["id"]] and self.backward.get(
            end["id"], []
        ) == [start["id"]]

    def walk(self, owner, anchor_id, intent, filters, *, graph, limit, verify_edges=True):
        anchor = self.events.get(anchor_id)
        if not anchor or anchor["owner_id"] != owner or anchor["trip_id"] is None:
            return WalkResult("unavailable_anchor")
        delta = 1 if intent.direction == "next" else -1
        scope = {**filters, "date_from": intent.date_from, "date_to": intent.date_to}
        if intent.same_day:
            scope["date_from"] = max(intent.date_from or anchor["date"], anchor["date"])
            scope["date_to"] = min(intent.date_to or anchor["date"], anchor["date"])
        end_boundary = scope["date_to"] if delta == 1 else scope["date_from"]
        exact = intent.hop if intent.task in ("adjacent", "exact_hop") else None
        first = intent.task == "first_matching"
        current = anchor
        sequence = [anchor["id"]]
        accepted = []
        unknown = False
        verified = graph or verify_edges
        neighbors = self.forward if delta == 1 else self.backward

        for hop in range(1, min(exact or limit, limit) + 1):
            links = neighbors.get(current["id"], []) if graph else []
            if links:
                event = self.events.get(links[0])
                if (
                    len(links) != 1
                    or event is None
                    or event["owner_id"] != owner
                    or event["trip_id"] != current["trip_id"]
                    or event["position"] != current["position"] + delta
                ):
                    return WalkResult("invalid_next", tuple(accepted))
            else:
                # On the graph branch, the position lookup only distinguishes
                # a missing edge from reaching the end of the requested path.
                event = self._next_position(current, delta)
            if event is None:
                positions = self.bounds[(owner, current["trip_id"])]
                if (delta == 1 and current["position"] < max(positions)) or (
                    delta == -1 and current["position"] > min(positions)
                ):
                    return WalkResult("invalid_position", tuple(accepted))
                break
            if (
                end_boundary
                and end_boundary != event["date"]
                and ((event["date"] > end_boundary) == (delta == 1))
            ):
                break
            if event["date"] != current["date"] and (
                (event["date"] > current["date"]) != (delta == 1)
            ):
                return WalkResult("invalid_position", tuple(accepted))
            verified = verified and self._edge_verified(current, event, delta)
            if graph and not verified:
                return WalkResult("invalid_next", tuple(accepted))
            sequence.append(event["id"])
            current = event
            if exact is not None and hop != exact:
                continue
            matches = TemporalRecall._matches(event, intent, scope)
            if matches is None:
                if first:
                    return WalkResult("unknown_match")
                unknown = True
            elif matches:
                accepted.append(
                    PathResult(tuple(sequence), "NEXT" if graph else "position", verified)
                )
                if exact is not None or first:
                    return WalkResult("complete", tuple(accepted))
        else:
            remaining = self._next_position(current, delta)
            in_scope = remaining and (
                not end_boundary
                or remaining["date"] == end_boundary
                or ((remaining["date"] < end_boundary) == (delta == 1))
            )
            if (exact is None or exact > limit) and in_scope:
                return WalkResult("horizon", tuple(accepted))
        return WalkResult("unknown_match" if unknown else "complete", tuple(accepted))


def _outcome(
    operator,
    *,
    ranked=(),
    selected=(),
    anchor_rank=(),
    rank_paths=(),
    paths=(),
    decision=None,
    complete=None,
    diagnostics=None,
    answer_text=None,
    fact_evidence=(),
):
    return {
        "operator": operator,
        "ranked_ids": list(ranked),
        "selected_ids": list(selected),
        "anchor_rank": list(anchor_rank),
        "rank_paths": [asdict(p) for p in rank_paths],
        "paths": [asdict(p) for p in paths],
        "decision": decision,
        "complete": complete,
        "diagnostics": diagnostics or {},
        "answer_text": answer_text,
        "fact_evidence": list(fact_evidence),
    }


def evaluate_outcome(result, label):
    """Compare outcomes only after retrieval. Preserve distinct metric denominators."""
    expected = set(label.get("answers", ()))
    entities = (
        set(label.get("identifiable_entity_ids", label.get("identifiable_entities", ())))
        or expected
    )
    anchors = set(label.get("anchors", ()))
    expected_paths = {tuple(path) for path in label.get("paths", ())}
    ranked = result["ranked_ids"]
    actual_paths = result.get("rank_paths", result["paths"])[: len(expected_paths)]
    path_ids = {tuple(path["event_ids"]) for path in actual_paths}
    selected = set(result["selected_ids"])
    first_rank = next((index for index, event in enumerate(ranked, 1) if event in expected), 0)
    decision = result["decision"]
    text = normalize_hint(result.get("answer_text") or "")
    facts = label.get("supported_facts") or (
        [label["corrected_fact"]] if label.get("corrected_fact") else []
    )
    grounded_spans = [
        normalize_hint(source["text"]) for source in result.get("fact_evidence", ())
        if source["event_id"] in expected
    ]
    return {
        "operator_correct": (
            result["operator"] == (label.get("reference_operator") or label.get("task"))
        )
        if result["operator"]
        else None,
        "anchor_recall_at_10": bool(anchors.intersection(result["anchor_rank"][:MAX_ANCHORS]))
        if anchors and result["operator"]
        else None,
        "target_hit_at_1": first_rank == 1 if expected else None,
        "target_recall_at_5": len(expected.intersection(ranked[:5])) / len(expected)
        if expected
        else None,
        "all_targets_recalled_at_5": expected.issubset(ranked[:5]) if expected else None,
        "target_set_at_size": set(ranked[: len(expected)]) == expected if expected else None,
        "mrr_at_50": (1 / first_rank if 0 < first_rank <= RANK_CUTOFF else 0) if expected else None,
        "entity_hit_at_1": bool(ranked and ranked[0] in entities) if entities else None,
        "ordered_path_set": path_ids == expected_paths if expected_paths else None,
        "next_path_set": (
            path_ids == expected_paths and all(path["next_verified"] for path in actual_paths)
        )
        if expected_paths
        else None,
        "explicit_next_path_set": (
            path_ids == expected_paths and all(path["source"] == "NEXT" for path in actual_paths)
        )
        if expected_paths
        else None,
        "complete_answer_set": (selected == expected and result["complete"] is True)
        if expected and decision is not None
        else None,
        "selected_answer_precision": (len(selected & expected) / len(selected) if selected else 0.0)
        if expected and decision is not None
        else None,
        "selected_answer_recall": len(selected & expected) / len(expected)
        if expected and decision is not None
        else None,
        "decision_correct": decision == label["decision"] if decision is not None else None,
        "required_fact_literal_match": (
            all(normalize_hint(fact) in text for fact in facts)
        )
        if facts and decision is not None
        else None,
        "cited_fact_literal_recall": fmean(
            any(normalize_hint(fact) in citation for citation in grounded_spans)
            for fact in facts
        )
        if facts and decision is not None
        else None,
    }


def with_neighbors(corpus):
    """Append only preceding/following place names without modifying the event snapshot."""
    grouped = defaultdict(list)
    for event in corpus["events"]:
        if event.get("trip_id") is not None:
            grouped[(event["owner_id"], event["trip_id"])].append(event)
    extras = defaultdict(list)
    for events in grouped.values():
        for left, right in pairwise(sorted(events, key=lambda event: event["position"])):
            extras[left["id"]].append(f"下一站: {right['place_name']}")
            extras[right["id"]].append(f"上一站: {left['place_name']}")
    return {
        **corpus,
        "events": [
            {
                **event,
                "event_text": " ".join(
                    filter(None, (event.get("event_text"), *extras[event["id"]]))
                ),
            }
            for event in corpus["events"]
        ],
    }


def _build_search(corpus, settings, model):
    repository = MemoryTravelRepository()
    repository.trips.update({row["id"]: row.copy() for row in corpus["trips"]})
    repository.events.update(
        {row["id"]: {"version": 1, "place_id": row["id"], **row} for row in corpus["events"]}
    )
    service = SearchService(settings, repository, embedder=model)
    service.initialize()
    service.rebuild()
    while service.process_pending(batch_size=64):
        pass
    status = service.index_status()
    if (
        status.get("ready") != len(corpus["events"])
        or status.get("failed")
        or status.get("pending")
    ):
        raise RuntimeError(f"Local E5 index did not fully build: {status}")
    return service


class Benchmark:
    def __init__(self, corpus, search):
        self.timeline = Timeline(
            corpus["events"], [(edge["from_id"], edge["to_id"]) for edge in corpus["edges"]]
        )
        self.search = search
        self.product = TemporalRecall(search)

    def _search(self, owner, query, filters, method, trace=None):
        result = self.search.search(
            owner,
            query,
            filters,
            limit=RANK_CUTOFF,
            method=method,
            trace=trace,
            anchor_probe_depth=MAX_ANCHORS if trace is not None else 0,
        )
        if method != "bm25" and result["vector_status"] != "ready":
            raise RuntimeError(f"Local E5 unavailable during {method}")
        return result

    def _anchor_pool(self, owner, intent, filters):
        if not intent.anchor or not intent.anchor.strip():
            return [], None
        existing = [
            event
            for event in self.timeline.events.values()
            if (
                event["owner_id"] == owner
                and event["trip_id"] is not None
                and (not filters.get("trip_id") or event["trip_id"] == filters["trip_id"])
            )
        ]
        named = [
            event for event in existing if mentions_anchor_name(intent.anchor, event["place_name"])
        ]
        if named:
            length = max(len(normalize_hint(event["place_name"])) for event in named)
            named = [event for event in named if len(normalize_hint(event["place_name"])) == length]
        day = explicit_date(intent.anchor)
        known = [event for event in named if not day or event["date"] == day]
        named_cities = [
            event
            for event in (known or existing)
            if event.get("city") and mentions_anchor_name(intent.anchor, event["city"])
        ]
        if known and named_cities:
            known = named_cities
        if named:
            ids = sorted(event["id"] for event in known)
            return ids[:MAX_ANCHORS], ids[0] if len(ids) == 1 else None
        # Only anchor-side date, city, and trip constraints apply here. Target filters
        # must not remove the referenced visit before its path can be traversed.
        anchor_filters = {"record_scope": "trip"}
        if filters.get("trip_id"):
            anchor_filters["trip_id"] = filters["trip_id"]
        if day:
            anchor_filters.update(date_from=day, date_to=day)
        if named_cities and len({event["city"] for event in named_cities}) == 1:
            anchor_filters["city"] = named_cities[0]["city"]
        eligible = [
            event
            for event in existing
            if (not day or event["date"] == day)
            and (not anchor_filters.get("city") or event["city"] == anchor_filters["city"])
        ]
        lexical = self.search.store.query_bm25(owner, intent.anchor, filters=anchor_filters)
        vector = self.search.embedder.encode_query(intent.anchor)
        dense = self.search.store.query_vector(owner, vector, filters=anchor_filters)
        fused = compute_rrf(lexical, dense, k=RRF_K)
        ids = [event["id"] for event, _, _ in fused[:MAX_ANCHORS]]
        if not ids:
            return [], None
        first = ids[0]
        lexical_clear = (
            lexical
            and lexical[0][0]["id"] == first
            and lexical[0][1] > 0
            and (len(lexical) == 1 or lexical[0][1] > 1.4 * max(0, lexical[1][1]))
        )
        dense_clear = (
            dense
            and dense[0][0]["id"] == first
            and dense[0][1] >= 0.86
            and (len(dense) == 1 or dense[0][1] - dense[1][1] >= 0.05)
        )
        if (lexical_clear or dense_clear) and _repeat_anchor_is_unambiguous(
            intent.anchor, self.timeline.events[first], eligible
        ):
            return ids, first
        return ids, None

    def _from_product(self, owner, query, filters, operator, intent):
        result = self.product.resolve(owner, query, filters=filters, limit=RANK_CUTOFF)
        if result is None:
            search = self._search(owner, query, filters, "rrf")
            return _outcome(operator, ranked=(item["event"]["id"] for item in search["items"]))
        ids = [item["event"]["id"] for item in result.items]
        paths = tuple(
            PathResult(
                tuple(step["event_id"] for step in proof["steps"]),
                proof["source"],
                proof["source"] == "NEXT",
            )
            for item in result.items
            if (proof := item.get("temporal_evidence"))
        )
        anchors = list(dict.fromkeys(path.event_ids[0] for path in paths))
        decision = _product_decision(result)
        selected = ids if decision in ("answer", "correct_premise") else ()
        fact_evidence = []
        if intent.attribute and selected:
            for event_id in selected:
                notes = self.timeline.events[event_id].get("notes", "")
                excerpt = _attribute_evidence(intent.attribute, notes)
                if excerpt:
                    fact_evidence.append({"event_id": event_id, "text": excerpt})
        return _outcome(
            operator,
            ranked=ids,
            selected=selected,
            anchor_rank=anchors,
            rank_paths=paths,
            paths=paths if selected else (),
            decision=decision,
            complete=result.complete,
            answer_text=result.message if selected else None,
            fact_evidence=fact_evidence,
        )

    def execute(self, owner, query, filters, method, *, limit=MAX_HOPS):
        if method in LEXICAL_AND_DENSE:
            response = self._search(owner, query, filters, method)
            return _outcome(None, ranked=(item["event"]["id"] for item in response["items"]))
        if method == "legacy_next":
            trace = {}
            response = self._search(owner, query, filters, "next", trace)
            return self._legacy_outcome(response, trace)

        intent = classify_temporal_recall(query, filters)
        operator = ROUTE_NAMES.get(intent.task, intent.task)
        if intent.task == "temporal_range" and intent.relative and intent.condition:
            # A plural conditional question uses a range implementation, but its
            # reference operator is still a condition applied after/before an anchor.
            operator = "conditional_after"
        if (
            method == "product_full"
            or intent.task not in PATH_TASKS
            or (intent.task == "temporal_range" and not intent.anchor)
        ):
            return self._from_product(owner, query, filters, operator, intent)
        if filters.get("record_scope") == "standalone":
            return _outcome(operator, decision="clarify")
        shortlist = None
        if method in TIME_SHORTLISTS:
            response = self._search(owner, query, filters, "rrf")
            shortlist = [
                item["event"]["id"] for item in response["items"][:TIME_SHORTLISTS[method]]
            ]
        return self._ordered_outcome(owner, intent, filters, method, limit, operator, shortlist=shortlist)

    def _legacy_outcome(self, response, trace):
        ids = [item["event"]["id"] for item in response["items"]]
        paths = []
        for item in response["items"]:
            relation = item.get("relation") or {}
            anchor = relation.get("anchor_id")
            direction = relation.get("direction")
            if anchor and direction in {"next", "prev"}:
                target = item["event"]["id"]
                verified = self.timeline._edge_verified(
                    self.timeline.events[anchor],
                    self.timeline.events[target],
                    1 if direction == "next" else -1,
                )
                paths.append(PathResult((anchor, target), "legacy_memory_adjacency", verified))
        selected = ids[:1] if ids and not response["clarification"] else []
        decision = "clarify" if response["clarification"] else ("answer" if ids else "insufficient")
        operator = {
            "explicit_relation": "adjacent",
            "broad_relation": "clarify",
            "semantic": "direct",
        }.get(trace.get("intent"))
        return _outcome(
            operator,
            ranked=ids,
            selected=selected,
            anchor_rank=trace.get("diagnostic_anchor_ids", ()),
            rank_paths=paths,
            paths=[path for path in paths if path.event_ids[-1] in selected],
            decision=decision,
            complete=bool(selected),
            diagnostics=trace,
        )

    def _ordered_outcome(self, owner, intent, filters, method, limit, operator, *, shortlist=None):
        anchor_ids, confident = self._anchor_pool(owner, intent, filters)
        walks = {
            anchor_id: self.timeline.walk(
                owner, anchor_id, intent, filters, graph=method in {"graph", "rerank"},
                verify_edges=shortlist is None, limit=limit,
            )
            for anchor_id in anchor_ids
        }
        groups = [(anchor_id, walked.paths) for anchor_id, walked in walks.items() if walked.paths]
        if method == "rerank" and groups:
            ranks = {}
            if intent.target:
                response = self._search(
                    owner, intent.target, {**filters, "record_scope": "trip"}, "rrf"
                )
                ranks = {
                    item["event"]["id"]: rank for rank, item in enumerate(response["items"], 1)
                }
            groups = rerank_groups(groups, anchor_ids, ranks)
        guessed_anchor = groups[0][0] if groups else None
        confident_walk = walks.get(confident, WalkResult("unavailable_anchor"))
        paths = confident_walk.paths
        decision = "answer"
        complete = confident_walk.status == "complete"
        ranked_paths = tuple(path for _, paths in groups for path in paths)
        matching_targets = len(paths)
        diagnostics = {
            "anchor_status": {key: attempt.status for key, attempt in walks.items()},
            "confidence_anchor": confident,
        }
        if shortlist is not None:
            candidate_rank = {event_id: rank for rank, event_id in enumerate(shortlist)}
            paths = tuple(path for path in paths if path.event_ids[-1] in candidate_rank)
            ranked_paths = tuple(sorted(
                (path for path in ranked_paths if path.event_ids[-1] in candidate_rank),
                key=lambda path: candidate_rank[path.event_ids[-1]],
            ))
            complete = complete and len(paths) == matching_targets
            diagnostics.update(
                rrf_shortlist=shortlist,
                matching_targets_omitted=matching_targets - len(paths),
            )
        ranked_ids = list(dict.fromkeys(path.event_ids[-1] for path in ranked_paths))
        excerpts = (
            [
                _attribute_evidence(
                    intent.attribute, self.timeline.events[path.event_ids[-1]].get("notes", "")
                )
                for path in paths
            ]
            if intent.attribute
            else []
        )
        if (
            not confident
            or (guessed_anchor is not None and guessed_anchor != confident)
            or (intent.task == "temporal_match" and matching_targets > 1)
        ):
            decision = "clarify"
        elif (
            not paths
            or (not complete and intent.task != "temporal_range")
            or (intent.attribute and not all(excerpts))
        ):
            decision = "insufficient"
        selected = paths if decision == "answer" else ()
        fact_evidence = [
            {"event_id": path.event_ids[-1], "text": excerpt}
            for path, excerpt in zip(selected, excerpts)
        ]
        return _outcome(
            operator,
            ranked=ranked_ids,
            selected=(path.event_ids[-1] for path in selected),
            anchor_rank=anchor_ids,
            rank_paths=ranked_paths,
            paths=selected,
            decision=decision,
            complete=complete,
            answer_text="\n".join(excerpts) if selected else None,
            diagnostics=diagnostics,
            fact_evidence=fact_evidence,
        )


def _product_decision(result):
    if result.status == "needs_clarification":
        return "clarify"
    if result.status == "insufficient_evidence":
        return "insufficient"
    if result.status == "answered":
        if result.corrected_premise:
            return "correct_premise"
        return "answer"
    return None


def _measure(index, bench, questions, repeats, *, seed):
    rows, product_rows = [], []
    for serial, question in enumerate(questions):
        query = question["query_text"]
        owner = question["owner_id"]
        filters = question.get("filters") or {}
        rng = random.Random(seed + serial)
        order = list(DEV_METHODS)
        rng.shuffle(order)
        outcomes = {method: bench.execute(owner, query, filters, method) for method in order}
        timings = defaultdict(list)
        for _ in range(repeats):
            rng.shuffle(order)
            for method in order:
                started = perf_counter_ns()
                value = bench.execute(owner, query, filters, method)
                timings[method].append((perf_counter_ns() - started) / 1e6)
                if value != outcomes[method]:
                    raise RuntimeError(f"Nonrepeatable outcome for {method}")
        common = {
            "question_id": question["case_id"],
            "owner_id": owner,
            "index": index,
            "stratum": question["stratum"],
            "scenario_id": question["scenario_id"],
            "paired": question["paired"],
        }
        for method in DEV_METHODS:
            result = outcomes[method]
            _verify_owner(bench.timeline, owner, result)
            rows.append({**common, "method": method, "result": result, "warm_ms": timings[method]})
        if index == "event_only":
            result = bench.execute(owner, query, filters, "product_full")
            _verify_owner(bench.timeline, owner, result)
            product_rows.append({**common, "method": "product_full", "result": result})
    return rows, product_rows


def _verify_owner(timeline, owner, result):
    visible = set(result["ranked_ids"] + result["selected_ids"] + result["anchor_rank"])
    for path in result["rank_paths"]:
        visible.update(path["event_ids"])
    visible.update(source["event_id"] for source in result.get("fact_evidence", ()))
    if any(timeline.events[event]["owner_id"] != owner for event in visible):
        raise RuntimeError("Retrieval returned another traveler's record")


def _group_metrics(rows):
    agg = defaultdict(list)
    decisions = defaultdict(lambda: defaultdict(int))
    for row in rows:
        for metric, value in row["scores"].items():
            if value is not None:
                agg[metric].append(value)
        prediction = row["result"]["decision"]
        if prediction is not None:
            decisions[row["expected_decision"]][prediction] += 1
    times = sorted(time for row in rows for time in row.get("warm_ms", ()))
    return {
        "query_count": len(rows),
        "traveler_count": len({row["owner_id"] for row in rows}),
        "scenario_count": len({row["scenario_id"] for row in rows}),
        "decision_available": sum(row["result"]["decision"] is not None for row in rows),
        "decision_without_output": sum(row["result"]["decision"] is None for row in rows),
        "metrics": {
            name: {"n": len(values), "mean": fmean(values)} for name, values in agg.items()
        },
        "decision_confusion": decisions,
        "warm_latency_ms": {
            "n": len(times),
            "p50": times[math.ceil(0.50 * len(times)) - 1],
            "p95": times[math.ceil(0.95 * len(times)) - 1],
        }
        if times
        else None,
    }


def _paired_change(rows, method, comparator, *, seed):
    """Paired target-set difference with whole travelers as bootstrap clusters."""
    matches = defaultdict(dict)
    groups = defaultdict(list)
    for row in rows:
        value = row["scores"]["target_set_at_size"]
        if row["method"] in (method, comparator) and value is not None:
            matches[(row["owner_id"], row["question_id"])][row["method"]] = value
    for (owner, _case), pair in matches.items():
        if method in pair and comparator in pair:
            groups[owner].append(int(pair[method]) - int(pair[comparator]))
    values = [value for group in groups.values() for value in group]
    if not values:
        return None
    draws = []
    if len(groups) > 1:
        rng = random.Random(seed)
        clusters = list(groups.values())
        for _ in range(2000):
            sample = rng.choices(clusters, k=len(clusters))
            draws.append(fmean(value for group in sample for value in group))
        draws.sort()
    return {
        "method": method,
        "comparator": comparator,
        "n": len(values),
        "clusters": len(groups),
        "mean_difference": fmean(values),
        "wins": values.count(1),
        "ties": values.count(0),
        "losses": values.count(-1),
        "cluster_bootstrap_95": [draws[49], draws[1949]] if draws else None,
        "interpretation": "Exploratory development sample",
    }


def _summarize(rows, product_rows, build_ms, encode_ms, seed):
    indexes = {}
    core = []
    core_strata = set()
    for row in rows:
        index, method = row["index"], row["method"]
        indexes.setdefault(index, {}).setdefault(method, defaultdict(list))
        groups = indexes[index][method]
        groups["all"].append(row)
        groups["paired" if row["paired"] else "independent"].append(row)
        groups[f"stratum/{row['stratum']}"].append(row)
        if row["core_nonadjacent"] and index == "event_only":
            core.append(row)
            core_strata.add(row["stratum"])
    return {
        "status": "exploratory_development",
        "method_index": {
            index: {
                method: {key: _group_metrics(group) for key, group in groups.items()}
                for method, groups in methods.items()
            }
            for index, methods in indexes.items()
        },
        "product_full_range_separate": _group_metrics(product_rows),
        "primary_core_strata": sorted(core_strata),
        "primary_c_vs_rrf": _paired_change(core, "scan", "rrf", seed=seed),
        "core_time_filter_vs_rrf": _paired_change(core, "rrf_time", "rrf", seed=seed),
        "core_c_vs_time_filter": _paired_change(core, "scan", "rrf_time", seed=seed),
        "core_time_k10_vs_k5": _paired_change(core, "rrf_time_k10", "rrf_time", seed=seed),
        "core_d_vs_c": _paired_change(core, "graph", "scan", seed=seed),
        "core_e_vs_d": _paired_change(core, "rerank", "graph", seed=seed),
        "model": E5_MODEL_NAME,
        "model_revision": E5_REVISION,
        "build_index_ms": build_ms,
        "cold_query_encoding_ms": {
            "n": len(encode_ms),
            "mean": fmean(encode_ms) if encode_ms else None,
        },
        "latency_scope": "Local in-memory search, warmed E5 query embeddings and no Neo4j",
        "rank_cutoff": RANK_CUTOFF,
        "anchor_cutoff": MAX_ANCHORS,
        "shared_hop_limit": MAX_HOPS,
        "rrf_time_shortlists": TIME_SHORTLISTS,
        "rrf_k": RRF_K,
        "seed": seed,
    }


def _structural_faults():
    events = [
        {
            "id": event_id,
            "owner_id": owner,
            "trip_id": owner,
            "position": position,
            "date": "2026-01-01",
            "time": None,
            "category": category,
            "notes": "",
        }
        for event_id, owner, position, category in (
            ("a", "reader", 0, "文化"),
            ("b", "reader", 1, "交通"),
            ("c", "reader", 2, "餐飲"),
            ("x", "other", 0, "餐飲"),
        )
    ]
    checks = {}
    for fault, edges in {
        "healthy": [("a", "b"), ("b", "c")],
        "missing": [("b", "c")],
        "wrong_same_owner": [("a", "c"), ("b", "c")],
        "foreign": [("a", "x"), ("b", "c")],
        "foreign_incoming": [("a", "b"), ("b", "c"), ("x", "b")],
    }.items():
        store = Timeline(events, edges)
        request = Intent("temporal_match", condition="meal")
        checks[fault] = {
            method: asdict(store.walk("reader", "a", request, {}, graph=graph, limit=MAX_HOPS))
            for method, graph in (("scan", False), ("graph", True))
        }
    return checks


def _core_case(question):
    value = question.get("core_nonadjacent")
    if value is not None:
        return bool(value)
    group = question["stratum"].casefold()
    return any(marker in group for marker in ("nonadjacent", "non_adjacent", "非相鄰"))


def _load_development(source):
    from experiments.natural_recall.recall_v3_corpus import verify

    verify(source, "quality")
    data = {
        name: json.loads((source / f"{name}.json").read_text(encoding="utf-8"))
        for name in ("corpus", "questions", "labels")
    }
    questions = data["questions"]
    if isinstance(questions, dict):
        questions = questions["questions"]
    ids = [question["case_id"] for question in questions]
    if len(ids) != len(set(ids)) or set(ids) != set(data["labels"]):
        raise ValueError("Questions and label IDs do not match")
    return data["corpus"], questions, data["labels"]


def _write_json(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=WORK / "dev")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, default=MODEL_DIRECTORY)
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--seed", type=int, default=92017)
    args = parser.parse_args(argv)
    out = args.output.resolve()
    if args.repeats < 1:
        parser.error("--repeats must be at least one")
    if not out.is_relative_to((WORK / "results").resolve()) or out.exists():
        parser.error("--output must be a new directory under the private natural-recall results")
    if out == (WORK / "results").resolve():
        parser.error("--output must be a run directory inside results")
    if args.source.resolve() != (WORK / "dev").resolve():
        parser.error("This version only accepts the local development corpus")
    corpus, questions, labels = _load_development(args.source.resolve())
    input_names = ("corpus", "questions", "labels")
    implementation_paths = (
        "experiments/natural_recall/recall_v3_eval.py",
        "backend/recall/temporal_recall.py",
        "backend/retrieval/service.py",
        "backend/retrieval/embedding.py",
        "backend/retrieval/store.py",
    )
    inputs = {name: _digest(args.source / f"{name}.json") for name in input_names}
    implementation = {relative: _digest(ROOT / relative) for relative in implementation_paths}
    settings = Settings.model_construct(
        embedding_model_dir=str(args.model_dir.resolve()),
        embedding_model=E5_MODEL_NAME,
        embedding_revision=E5_REVISION,
        retrieval_top_k=RANK_CUTOFF,
        rrf_k=RRF_K,
    )
    embedder = EmbeddingModel(settings)
    original_encode = embedder.encode_query
    encode_ms = []

    @lru_cache(maxsize=4096)
    def timed_encode(text):
        started = perf_counter_ns()
        vector = original_encode(text)
        encode_ms.append((perf_counter_ns() - started) / 1e6)
        return vector

    embedder.encode_query = timed_encode
    rows, product, builds = [], [], {}
    for index, payload in (("event_only", corpus), ("neighbor_names", with_neighbors(corpus))):
        started = perf_counter_ns()
        bench = Benchmark(payload, _build_search(payload, settings, embedder))
        builds[index] = (perf_counter_ns() - started) / 1e6
        measured, diagnostic = _measure(index, bench, questions, args.repeats, seed=args.seed)
        rows.extend(measured)
        product.extend(diagnostic)
    by_id = {question["case_id"]: question for question in questions}
    for row in rows + product:
        label = labels[row["question_id"]]
        row.update(
            scores=evaluate_outcome(row["result"], label),
            expected_decision=label["decision"],
            core_nonadjacent=_core_case(by_id[row["question_id"]]),
        )
    summary = _summarize(rows, product, builds, encode_ms, args.seed)
    summary["inputs"] = inputs
    summary["implementation"] = implementation
    summary["controlled_edge_faults"] = _structural_faults()
    if any(inputs[name] != _digest(args.source / f"{name}.json") for name in input_names) or any(
        implementation[relative] != _digest(ROOT / relative) for relative in implementation_paths
    ):
        raise RuntimeError("Evaluation inputs or implementation changed during this run")
    out.mkdir(parents=True, exist_ok=False)
    _write_json(out / "queries.json", rows)
    _write_json(out / "product-full-range.json", product)
    _write_json(out / "summary.json", summary)
    print(f"{len(rows)} method/index outcomes and {len(product)} full product outcomes")


if __name__ == "__main__":
    main()
