"""Run paired, isolated assistant configurations and checkpoint private observations."""

import argparse
import hashlib
import json
import random
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from backend.conversation.service import ConversationService
from backend.llm.client import OpenAILLM
from experiments.fuzzy_recall.fuzzy_assistant import (
    EvidenceRecorder,
    assert_isolated_output,
    load_llm_options,
    score_response,
    select_rounds,
    summarize,
    write_json,
)
from experiments.fuzzy_recall.fuzzy_evaluate import _paired_difference, build_search
from experiments.common.research_budget import ResearchBudget, ResearchBudgetExceeded

VARIANTS = {
    "legacy": (False, False),
    "retrieval_only": (True, False),
    "evidence_only": (False, True),
    "candidate": (True, True),
}
SEED = 912713
OUTPUT = Path("data/research-v2")
V1_CORPUS = Path("examples/demo/fuzzy-recall.json")
V1_BASELINE = Path("data/closeout/assistant/assistant-attempts.jsonl")


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_lines(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def verify_frozen(root):
    contents = load_json(root / "frozen.json")
    for name, expected in contents["inputs"].items():
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Invalid frozen input integrity: {name}")
    return contents


def v2_queries(root, split):
    verify_frozen(root)
    corpus = load_json(root / f"{split}-inputs.json")
    labels = {label["query_id"]: label for label in load_json(root / f"{split}-labels.json")}
    joined = []
    for query in corpus["queries"]:
        label = labels[query["query_id"]]
        slot = query["slot"]
        kind = (
            "relational" if label["direction"]
            else {"clarify": "clarify", "no_evidence": "missing", "multi": "multi"}.get(
                label["expected"], "semantic"
            )
        )
        variant = "boundary" if kind in {"clarify", "missing", "multi"} else slot
        joined.append({**query, **label, "query_type": kind, "variant": variant})
    return corpus, joined


def worklist(queries, split, dataset):
    if dataset == "v1":
        return [(query, attempt, "candidate") for query, attempt in select_rounds(queries)]
    configs = VARIANTS if split == "test" else ("legacy", "candidate")
    work = [(query, 1, variant) for query in queries for variant in configs]
    if split == "test":
        rng = random.Random(SEED)
        groups = defaultdict(list)
        for query in sorted(queries, key=lambda row: row["query_id"]):
            groups[query["expected"]].append(query)
        for values in groups.values():
            rng.shuffle(values)
        repeated = []
        while len(repeated) < min(30, len(queries)):
            for values in groups.values():
                if values and len(repeated) < 30:
                    repeated.append(values.pop())
        work.extend(
            (query, attempt, variant) for query in repeated
            for attempt in (2, 3) for variant in ("legacy", "candidate")
        )
    random.Random(SEED + (split == "test")).shuffle(work)
    return work


def trial(query, attempt, variant, search, options, events, *, adapter_factory=OpenAILLM):
    started = time.perf_counter()
    recorder = EvidenceRecorder(adapter_factory(**options))
    service = ConversationService(
        search.settings, search, llm=recorder, evidence_gate=VARIANTS[variant][1],
    )
    owner = query["user_id"]
    conversation = service.create_conversation(owner, title="Fictional research trial")
    details = {}
    http_status = None
    try:
        response = service.post_message(
            owner, conversation["id"], query["query_text"], evidence_trace=details,
        )
    except HTTPException as exc:
        http_status = exc.status_code
        response = {
            "status": "blocked" if http_status == 400 else "unavailable",
            "content": "",
        }
    finally:
        service.delete_conversation(owner, conversation["id"])
    citations = response.get("citations", [])
    row = {
        "query_id": query["query_id"], "user_id": owner, "query_type": query["query_type"],
        "variant": query["variant"], "configuration": variant, "attempt": attempt,
        "expected": query["expected"], "status": response["status"], "http_status": http_status,
        "content": response["content"], "evidence_event_ids": list(recorder.evidence_ids),
        "citation_event_ids": [citation["event_id"] for citation in citations],
        "citation_relations": [
            {"event_id": citation["event_id"], **citation["relation"]}
            for citation in citations if citation.get("relation")
        ],
        "evidence_trace": details, "model_called": recorder.model_called,
        "model_answer_tokens": recorder.model_tokens,
        "latency_ms": (time.perf_counter() - started) * 1000,
    }
    row["scores"] = score_response(query, row, events)
    return row


def compare(rows, queries):
    by_config = defaultdict(list)
    by_id = {query["query_id"]: query for query in queries}
    for row in rows:
        by_config[row["configuration"]].append(row)
    summaries = {config: summarize(entries) for config, entries in by_config.items()}
    pairs = {}
    legacy = {r["query_id"]: r for r in by_config.get("legacy", []) if r["attempt"] == 1}
    for config, entries in by_config.items():
        if config == "legacy":
            continue
        known = [(r, legacy[r["query_id"]]) for r in entries
                 if r["attempt"] == 1 and r["query_id"] in legacy]
        pairs[config] = {
            key: _paired_difference(
                (by_id[r["query_id"]]["user_id"], r["scores"][key], baseline["scores"][key])
                for r, baseline in known
                if r["scores"].get(key) is not None and baseline["scores"].get(key) is not None
            )
            for key in ("grounding_precheck_pass", "correct_clarification",
                        "correct_abstention", "unsupported_answer")
        }
    return {"by_configuration": summaries, "paired_against_legacy": pairs}


def run(dataset, split, output, selection, workers, limit=None):
    from backend.retrieval.directional_retrieval import RetrievalOptions

    assert_isolated_output(output)
    options = load_llm_options(Path(".env"))
    if options["model"] != "gpt-6-luna":
        raise ValueError("Assistant research requires the authorized GPT-6 Luna model")
    if dataset == "v1":
        corpus = load_json(V1_CORPUS)
        queries = corpus["queries"]
        relevant_ids = {query["query_id"] for query, _ in select_rounds(queries)}
        by_id = {query["query_id"]: query for query in queries if query["query_id"] in relevant_ids}
    else:
        corpus, queries = v2_queries(OUTPUT / "corpus", split)
        by_id = {query["query_id"]: query for query in queries}
    rounds = worklist(queries, split, dataset)
    if limit is not None:
        rounds = rounds[:limit]
    output.mkdir(parents=True, exist_ok=True)
    cache_file = OUTPUT / ("historical-passages.npz" if dataset == "v1" else "v2-passages.npz")
    configuration = load_json(selection)["options"]
    filters = {k: configuration[k] for k in (
        "intent_gate", "decompose_query", "anchor_limit", "rerank_anchors", "use_edges",
    )}
    identity = {
        "dataset": dataset, "split": split, "rounds": len(rounds), "model": options["model"],
        "options": {k: v for k, v in options.items() if k != "api_key"},
        "retrieval": filters,
        "corpus": hashlib.sha256(json.dumps(corpus, sort_keys=True).encode()).hexdigest(),
        "implementation": {
            name: hashlib.sha256(Path(name).read_bytes()).hexdigest()
            for name in ("backend/retrieval/service.py", "backend/retrieval/directional_retrieval.py",
                         "backend/conversation/service.py", "backend/conversation/context_memory.py",
                         "experiments/fuzzy_recall/research_assistant.py")
        },
    }
    path = output / "manifest.json"
    if path.is_file() and load_json(path) != identity:
        raise ValueError("Cannot mix assistant trials from different runs")
    if not path.is_file():
        write_json(path, identity)
    journal = output / "attempts.jsonl"
    rows = load_lines(journal)
    complete = {(r["query_id"], r["attempt"], r["configuration"]) for r in rows}
    pending = [
        (query, attempt, variant) for query, attempt, variant in rounds
        if (query["query_id"], attempt, variant) not in complete
    ]
    if pending:
        active = {q["user_id"] for q, _, _ in rounds}
        baseline = build_search(corpus, cache_path=cache_file, owners=active)
        candidate = copy(baseline)
        candidate.retrieval_options = RetrievalOptions(**filters)
        events = {event["id"]: event for event in corpus["events"]}
        ledger = ResearchBudget(OUTPUT / "provider-usage.jsonl")

        def perform(work):
            if ledger.halted:
                raise ResearchBudgetExceeded("The authorized ceiling has been reached")
            query, attempt, variant = work
            service = candidate if VARIANTS[variant][0] else baseline
            return trial(query, attempt, variant, service, options, events)

        # Production OpenAILLM imports the SDK at call time. Meter its answer, tool, and safety
        # requests with the same no-retry transport as corpus generation, only in this process.
        with (
            patch("openai.OpenAI", ledger.openai_client),
            journal.open("a", encoding="utf-8") as stream,
            ThreadPoolExecutor(max_workers=workers) as pool,
        ):
            for index, result in enumerate(pool.map(perform, pending), 1):
                stream.write(json.dumps(result, ensure_ascii=False) + "\n")
                stream.flush()
                rows.append(result)
                if index % 50 == 0 or index == len(pending):
                    print(f"Saved {index}/{len(pending)} assistant turns", flush=True)
        write_json(output / "budget.json", ledger.summary())
    if dataset == "v1":
        # The historical snapshot was independently audited against this exact query schedule.
        observed = load_lines(V1_BASELINE)
        ids = {(q["query_id"], attempt) for q, attempt, _ in rounds}
        rows += [
            {**row, "configuration": "legacy"} for row in observed
            if (row["query_id"], row["attempt"]) in ids
        ]
    write_json(output / "summary.json", compare(rows, list(by_id.values())))
    print(f"{dataset}/{split}: {len(rows)} total archived observations", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", choices=("v1", "v2"), default="v2")
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--run-llm", action="store_true")
    args = parser.parse_args()
    if not args.run_llm:
        parser.error("Pass --run-llm only after the experimental budget is authorized")
    if args.dataset == "v1" and args.split != "test":
        parser.error("The preserved v1 assistant reference is the test sample")
    run(args.dataset, args.split, args.output, args.selection, args.workers, args.limit)


if __name__ == "__main__":
    main()
