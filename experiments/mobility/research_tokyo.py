"""Factorial replay of the public Tokyo inputs, without any remote model calls."""

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
from rank_bm25 import BM25Okapi

from backend.core.config import Settings
from backend.retrieval.embedding import EmbeddingModel, event_to_passage_text
from backend.retrieval.store import mixed_language_tokenize
from experiments.mobility.benchmark import FILES, event_records, explicit_adjacency_queries
from experiments.common.cache import PassageCache


def representation(row, event, template, with_neighbors):
    neighbors = "".join(
        f" {label}: {row[field].strip()}."
        for label, field in (("Previous place", "previous_place"), ("Next place", "next_place"))
        if row[field].strip()
    )
    if template == "upstream":
        full = row["event_text"]
        if neighbors and not full.endswith(neighbors):
            raise ValueError("Upstream rendering does not end with the expected neighbor fields")
        base = full.removesuffix(neighbors) if neighbors else full
    else:
        base = event_to_passage_text(event)
    return base + neighbors if with_neighbors else base


def rank_metrics(ranks, cutoff):
    retained = [rank if rank and (cutoff is None or rank <= cutoff) else None for rank in ranks]
    denominator = len(retained)
    return {
        "queries": denominator,
        "mrr": sum(1 / rank for rank in retained if rank) / max(denominator, 1),
        "success_at_1": sum(rank == 1 for rank in retained) / max(denominator, 1),
        "success_at_5": sum(rank is not None and rank <= 5 for rank in retained)
        / max(denominator, 1),
    }


def ordered_ids(ids, scores, *, positive_only=False):
    if not np.isfinite(scores).all():
        raise ValueError("Nonfinite retrieval scores")
    return [
        event_id
        for event_id, score in sorted(zip(ids, scores), key=lambda pair: (-pair[1], pair[0]))
        if not positive_only or score > 0
    ]


def summarize(queries, rankings):
    groups = {"all": queries}
    for query_type in sorted({query["query_type"] for query in queries}):
        groups[query_type] = [query for query in queries if query["query_type"] == query_type]
    return {
        group: {
            cutoff_label: rank_metrics(
                [rankings[query["query_id"]] for query in items], cutoff
            )
            for cutoff_label, cutoff in (("full", None), ("at_50", 50))
        }
        for group, items in groups.items()
    }


def read_inputs(directory):
    contents = []
    for filename in FILES.values():
        path = directory / Path(filename).name
        with path.open(encoding="utf-8-sig", newline="") as stream:
            contents.append(list(csv.DictReader(stream)))
    return contents


def evaluate(directory, output, *, model_dir, cache_path, configurations=None):
    events, queries = read_inputs(directory)
    app_records = {event["id"]: event for event in event_records(events)}
    by_owner = defaultdict(list)
    for index, row in enumerate(events):
        by_owner[row["user_id"]].append(index)
    index_by_id = {row["event_id"]: row for row in events}
    for query in queries:
        if index_by_id[query["target_event_id"]]["user_id"] != query["user_id"]:
            raise ValueError("Invalid benchmark owner assignment")
    adjacent_queries = explicit_adjacency_queries(queries)
    if any(
        index_by_id[query["cue_previous_event_id"]]["next_event_id"] != query["target_event_id"]
        for query in adjacent_queries
    ):
        raise ValueError("Invalid immediately-adjacent diagnostic labels")
    combined = queries + [{**q, "query_id": q["query_id"] + "-adjacent"} for q in adjacent_queries]
    settings = Settings(_env_file=None, session_secret="isolated-research-only-" * 3,
                        embedding_model_dir=str(model_dir))
    model = PassageCache(EmbeddingModel(settings), cache_path)
    vectors = np.asarray([model.encode_query(query["query_text"]) for query in combined])
    query_tokens = [mixed_language_tokenize(query["query_text"]) for query in combined]
    results = {}
    records = []
    for template in ("upstream", "travelmemo"):
        for neighbors in (False, True):
            key = f"{template}_{'neighbors' if neighbors else 'event_only'}"
            if configurations and key not in configurations:
                continue
            texts = [
                representation(row, app_records[row["event_id"]], template, neighbors)
                for row in events
            ]
            passage_vectors = np.asarray(model.encode_passages(texts))
            model.save()
            indexes = {
                owner: BM25Okapi([mixed_language_tokenize(texts[i]) for i in indexes])
                for owner, indexes in by_owner.items()
            }
            for condition in ("bm25_raw", "bm25_idf_floor", "bm25_positive", "bm25_app", "e5"):
                ranks = {}
                for i, (query, vector) in enumerate(zip(combined, vectors)):
                    owner = query["user_id"]
                    indices = by_owner[owner]
                    ids = [events[j]["event_id"] for j in indices]
                    if condition == "e5":
                        scores = passage_vectors[indices] @ vector
                    else:
                        index = indexes[owner]
                        # Score original IDF first. Apply the product's small-corpus correction
                        # by replacing just the token contribution on a temporary per-user index.
                        if condition in {"bm25_idf_floor", "bm25_app"} and index.average_idf <= 0:
                            corrected = {word: value for word, value in index.idf.items()}
                            index.idf = {word: max(value, 0.25) if value <= 0 else value
                                         for word, value in corrected.items()}
                            try:
                                scores = index.get_scores(query_tokens[i])
                            finally:
                                index.idf = corrected
                        else:
                            scores = index.get_scores(query_tokens[i])
                    ranked = ordered_ids(ids, scores, positive_only=condition in {
                        "bm25_positive", "bm25_app"
                    })
                    target = query["target_event_id"]
                    ranks[query["query_id"]] = ranked.index(target) + 1 if target in ranked else None
                results[f"{key}/{condition}"] = {
                    "original": summarize(queries, ranks),
                    "adjacency": summarize(combined[len(queries):], ranks),
                }
                records.extend(
                    {"configuration": f"{key}/{condition}", "query_id": qid, "rank": rank}
                    for qid, rank in ranks.items()
                )
            print(f"Completed {key}", flush=True)
    output.mkdir(parents=True, exist_ok=True)
    (output / "summary.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    with (output / "ranks.jsonl").open("w", encoding="utf-8") as stream:
        for row in records:
            stream.write(json.dumps(row) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, default=Path("data/benchmark/upstream"))
    parser.add_argument("--output", type=Path, default=Path("data/research-v2/tokyo"))
    parser.add_argument("--model-dir", type=Path, default=Path("data/models/multilingual-e5-small"))
    parser.add_argument("--cache", type=Path, default=Path("data/research-v2/tokyo-passages.npz"))
    parser.add_argument(
        "--configuration", action="append",
        choices=("upstream_event_only", "upstream_neighbors", "travelmemo_event_only",
                 "travelmemo_neighbors"),
    )
    args = parser.parse_args()
    evaluate(args.inputs, args.output, model_dir=args.model_dir, cache_path=args.cache,
             configurations=args.configuration)


if __name__ == "__main__":
    main()
