from collections import Counter, defaultdict
from dataclasses import replace
from functools import lru_cache
import importlib.util
from importlib.metadata import version
import os
import platform
import random
import re
from statistics import fmean, median
from time import perf_counter_ns
import unicodedata

from p6_common import HERE, MODEL_DIR, ROOT, StopStudy, read, seal, verify, write
from p6_data import BANDS, P5, SOURCE, TASK_MAP, TEMPORAL, corpus_index, fail, validate_label
from experiments import recall_v3_eval as existing
from backend.config import Settings
from backend.embedding import EmbeddingModel, E5_MODEL_NAME, E5_REVISION
from backend.temporal_recall import classify_temporal_recall


SEED = 92017
METHODS = existing.METHODS
METHOD_CONFIG = {
    "methods": list(METHODS), "sensitivity": "rrf_time_k10", "paths": "same-owner, same-trip",
    "rank": existing.RANK_CUTOFF, "anchors": existing.MAX_ANCHORS, "hops": existing.MAX_HOPS,
    "rrf_k": existing.RRF_K, "index": "event_only", "seed": SEED, "bootstrap": 2000,
    "primary": "independent / B / low-overlap answerable nonadjacent / scan minus rrf / target_set_at_size",
    "diagnostic_task_mapping": TASK_MAP, "references": "P5 preflight score, P6 stage attribution",
    "low_overlap_anchor_first_max": 0.065535,
    "selection": "same semantic and structural gate frozen before generation; quota is a target",
    "query_inputs": ["query_text", "owner_id", "filters", "context"],
    "direction_denominator": "gold next/prev only; unresolved parse is not correct",
}
PARSED_DIRECTION = re.compile(
    r"之[前後]|以前|以後|後來|接下來|接著|下一站|上一站|前一站|隨後|之後|之?前.*哪|[完離開]後|後.*(?:去|吃|做)|\b(?:before|after|previous|next)\b",
    re.IGNORECASE,
)
REFERENCE = re.compile(r"那(?:天|一站|家|間|裡|邊|個|次)|接著|然後|\b(?:there|then)\b", re.IGNORECASE)
DIRECT_SUBTYPES = {"direct", "premise", "attribute_query"}
_preflight_spec = importlib.util.spec_from_file_location("p5_scoring", P5.parent / "preflight/preflight.py")
_preflight = importlib.util.module_from_spec(_preflight_spec)
_preflight_spec.loader.exec_module(_preflight)


def input_only(query):
    return query["owner_id"], query["query_text"], query.get("filters") or {}, query.get("context")


def reference_task(label):
    value = label.get("reference_operator") or label.get("task")
    return TASK_MAP.get(value, value)


def classification_family(task):
    return "direct" if task in DIRECT_SUBTYPES else task


def claimed_direction(text, intent):
    if intent.task not in TEMPORAL and not intent.relative:
        return None
    raw = unicodedata.normalize("NFKC", text)
    # Adjacent/hop operators require a resolved parsed hop, not just the Intent default.
    return intent.direction if intent.relative or intent.hop or PARSED_DIRECTION.search(raw) else None


class ResearchBenchmark(existing.Benchmark):
    def _product_result(self, owner, query, filters, intent, context, *, diagnostic):
        if not diagnostic:
            return self.product.resolve(owner, query, filters=filters, limit=existing.RANK_CUTOFF,
                                        context=context)
        match intent.task:
            case "direct":
                return None
            case "clarify":
                return self.product._clarify(intent, intent.reason)
            case "associative":
                return self.product._association(owner, intent, filters, existing.RANK_CUTOFF, context, None)
            case "comparison":
                return self.product._comparison(owner, intent, filters, existing.RANK_CUTOFF, context)
            case "attribute_query":
                return self.product._attribute(owner, intent, filters, context)
            case "premise":
                return self.product._premise(owner, intent, filters)
            case _:
                return self.product._temporal(owner, intent, filters, existing.RANK_CUTOFF, context)

    def _normal_result(self, owner, query, filters, intent, context, *, diagnostic):
        result = self._product_result(owner, query, filters, intent, context, diagnostic=diagnostic)
        if result is None:
            search = self._search(owner, query, filters, "rrf")
            return existing._outcome(intent.task, ranked=(item["event"]["id"] for item in search["items"]))
        ids = [item["event"]["id"] for item in result.items]
        paths = [
            existing.PathResult(tuple(step["event_id"] for step in proof["steps"]), proof["source"],
                                proof["source"] == "NEXT")
            for item in result.items if (proof := item.get("temporal_evidence"))
        ]
        decision = existing._product_decision(result)
        selected = ids if decision in ("answer", "correct_premise") else ()
        excerpts = []
        if intent.attribute:
            for event_id in selected:
                excerpt = existing._attribute_evidence(intent.attribute, self.timeline.events[event_id]["notes"])
                if excerpt:
                    excerpts.append({"event_id": event_id, "text": excerpt})
        return existing._outcome(intent.task, ranked=ids, selected=selected,
                                 anchor_rank=dict.fromkeys(path.event_ids[0] for path in paths),
                                 rank_paths=paths, paths=paths if selected else (), decision=decision,
                                 complete=result.complete, answer_text=result.message, fact_evidence=excerpts)

    def execute_p6(self, owner, query, filters, context, method, *, diagnostic_task=None):
        if method in existing.LEXICAL_AND_DENSE or method == "legacy_next" or diagnostic_task == "undetermined":
            return self.execute(owner, query, filters, method)
        current = classify_temporal_recall(query, filters)
        if diagnostic_task == "direct" and current.task in DIRECT_SUBTYPES:
            diagnostic_task = current.task
        intent = replace(current, task=diagnostic_task) if diagnostic_task else current
        resolved = self.product._context(owner, context)
        context = context if resolved else None
        original_direction = claimed_direction(query, intent)
        if intent.task in TEMPORAL and resolved and not intent.anchor and REFERENCE.search(query):
            event, _ = resolved
            intent = replace(intent, anchor=event["place_name"])
            filters = {**filters, "trip_id": filters.get("trip_id") or event["trip_id"]}
        if diagnostic_task and diagnostic_task != current.task and (
            (intent.task in TEMPORAL and not (
                intent.anchor and original_direction or
                intent.task == "temporal_range" and not intent.relative and (intent.date_from or intent.date_to)
            ))
            or (intent.task == "exact_hop" and not intent.hop)
            or (intent.task in {"first_matching", "temporal_match"} and not (intent.condition or intent.attribute))
            or (intent.task == "attribute_query" and not intent.attribute)
        ):
            return existing._outcome(intent.task, decision="clarify", diagnostics={"parse_failure": True})
        if intent.task not in TEMPORAL or (intent.task == "temporal_range" and not intent.anchor):
            return self._normal_result(owner, query, filters, intent, context, diagnostic=bool(diagnostic_task))
        if filters.get("record_scope") == "standalone":
            return existing._outcome(intent.task, decision="clarify")
        shortlist = None
        if method in existing.TIME_SHORTLISTS:
            response = self._search(owner, query, filters, "rrf")
            shortlist = [item["event"]["id"] for item in response["items"][:existing.TIME_SHORTLISTS[method]]]
        return self._ordered_outcome(owner, intent, filters, method, existing.MAX_HOPS, intent.task,
                                     shortlist=shortlist)


def model_files():
    files = sorted(path for path in MODEL_DIR.rglob("*") if path.is_file() and ".cache" not in path.parts)
    fail(any(path.name == "model.safetensors" for path in files), "本機 E5 權重不完整")
    return {f"e5/{file.relative_to(MODEL_DIR).as_posix()}": file for file in files}


def method_files(root):
    files = [HERE / name for name in ("p6_common.py", "p6_data.py", "p6_eval.py", "p6_new.py", "run.py")]
    files.extend(ROOT / path for path in (
        "experiments/recall_v3_eval.py", "experiments/recall_v3_corpus.py", "backend/temporal_recall.py",
        "backend/directional_retrieval.py", "backend/retrieval.py", "backend/search_store.py",
        "backend/embedding.py", "backend/search.py", "backend/travel_store.py", "backend/config.py",
        "requirements.lock.txt",
    ))
    return {**{file.relative_to(ROOT).as_posix(): file for file in files},
            "p5_score": P5.parent / "preflight/preflight.py",
            "method_config": root / "method-config.json", "runtime": root / "runtime.json",
            **model_files()}


def freeze_methods(root, exploration_path):
    if not exploration_path.is_file():
        raise StopStudy("Luna 探索性評測尚未完成")
    write(root / "method-config.json", METHOD_CONFIG)
    write(root / "runtime.json", _runtime())
    seal(root / "methods-seal.json", {**method_files(root), "luna_exploration": exploration_path})


def verify_methods(root):
    verify(root / "methods-seal.json", {**method_files(root),
                                       "luna_exploration": root / "results/luna/summary.json"})
    if read(root / "runtime.json") != _runtime():
        raise StopStudy("本機評測套件版本與封存不同")


def _runtime():
    return {"python": platform.python_version(),
            "packages": {package: version(package) for package in (
                "numpy", "rank-bm25", "torch", "transformers", "pydantic"
            )}}


def _model():
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    settings = Settings.model_construct(embedding_model_dir=str(MODEL_DIR), embedding_model=E5_MODEL_NAME,
                                        embedding_revision=E5_REVISION, retrieval_top_k=existing.RANK_CUTOFF,
                                        rrf_k=existing.RRF_K)
    embedder = EmbeddingModel(settings)
    embedder.encode_query = lru_cache(maxsize=4096)(embedder.encode_query)
    return settings, embedder


def retrieval_rows(bench, questions, diagnostic_tasks=None):
    mode = "A" if diagnostic_tasks is not None else "B"
    rows, classifier = [], []
    for index, question in enumerate(questions):
        owner, query, filters, context = input_only(question)
        key = question["case_id"]
        intent = classify_temporal_recall(query, filters)
        direction = claimed_direction(query, intent)
        classifier.append({"id": key, "owner": owner, "predicted": intent.task, "direction": direction,
                           "default_direction_only": direction is None and intent.direction == "next"})
        order = list((*METHODS, "rrf_time_k10"))
        random.Random(SEED + index).shuffle(order)
        task = diagnostic_tasks[key] if diagnostic_tasks is not None else None
        for method in order:
            start = perf_counter_ns()
            applicable_task = task if method not in (*existing.LEXICAL_AND_DENSE, "legacy_next") else None
            result = bench.execute_p6(owner, query, filters, context, method, diagnostic_task=applicable_task)
            elapsed = (perf_counter_ns() - start) / 1e6
            existing._verify_owner(bench.timeline, owner, result)
            rows.append({"id": key, "owner": owner, "mode": mode, "method": method, "result": result,
                         "elapsed_ms": elapsed})
    return rows, classifier


def _status(row, label, prediction):
    score = row["scores"]
    if score["target_set_at_size"] is True and score["decision_correct"] is not False:
        return "correct"
    if row["mode"] == "B" and prediction["correct"] is False and row["method"] not in existing.LEXICAL_AND_DENSE:
        return "classification"
    if row["result"]["diagnostics"].get("parse_failure") or (
        label["direction"] in {"next", "prev"} and prediction["direction"] != label["direction"]
        and row["method"] not in existing.LEXICAL_AND_DENSE
    ):
        return "query_parse_or_direction"
    if score["anchor_recall_at_10"] is False:
        return "anchor"
    if score["position_or_next_path_recall_at_50"] == 0 and score["decision_correct"] is not True:
        return "path_or_cutoff"
    if score["target_set_at_size"] is False:
        return "target_ranking"
    if score["decision_correct"] is False:
        return "evidence_or_decision"
    return "not_applicable_or_no_scored_failure"


def _evidence(row, label, index):
    result = row["result"]
    text = result.get("answer_text")
    if not text:
        return None
    events = index[0]
    refs = result.get("fact_evidence", ())
    bad = [source for source in refs
           if source["event_id"] not in events or events[source["event_id"]]["owner_id"] != row["owner"]
           or source["text"] not in events[source["event_id"]]["notes"]]
    return {"has_answer_text": True, "fact_citations": len(refs), "invalid_fact_citations": len(bad),
            "verbatim_support": row["scores"]["cited_fact_literal_recall"],
            "known_unsupported_decision": result["decision"] in ("answer", "correct_premise") and
            label["decision"] in ("clarify", "insufficient"),
            "semantic_support_reviewed": False}


def evaluate_band(corpus, questions, labels, model, *, strict):
    fail({row["case_id"] for row in questions} == set(labels) and len(questions) == len(labels), "題目與標記不一致")
    index = corpus_index(corpus, strict=strict)
    for row in questions:
        validate_label(labels[row["case_id"]], row["owner_id"], index)
    settings, embedder = model
    bench = ResearchBenchmark(corpus, existing._build_search(corpus, settings, embedder))
    end_to_end, classifier = retrieval_rows(bench, questions)
    diagnostic, _ = retrieval_rows(bench, questions, {key: reference_task(label) for key, label in labels.items()})
    predictions = {row["id"]: row for row in classifier}
    for row in classifier:
        label = labels[row["id"]]
        reference = reference_task(label)
        row.update(reference=reference, predicted_family=classification_family(row["predicted"]),
                   reference_family=classification_family(reference),
                   correct=classification_family(row["predicted"]) == classification_family(reference)
                   if reference != "undetermined" else None,
                   reference_direction=label["direction"],
                   direction_correct=row["direction"] == label["direction"] if label["direction"] in {"next", "prev"} else None)
    for row in end_to_end + diagnostic:
        label = labels[row["id"]]
        row.update(scores=_preflight.score(row["result"], label), core=label.get("core", False),
                   facets=label.get("facets", {}), gold_decision=label["decision"])
        row["failure"] = _status(row, label, predictions[row["id"]])
        row["source_support"] = _evidence(row, label, index)
    return end_to_end + diagnostic, classifier


def metrics(rows):
    names = (
        "target_recall_at_5", "target_recall_at_10", "mrr_at_50", "target_set_at_size",
        "ranked_set_precision_at_size", "ranked_set_recall_at_size", "ranked_set_f1_at_size",
        "selected_set_precision", "selected_set_recall", "selected_set_f1",
        "anchor_recall_at_10", "position_or_next_path_recall_at_50",
        "verified_next_path_recall_at_50", "traversed_next_path_recall_at_50", "decision_correct",
        "cited_fact_literal_recall",
    )
    scores = {}
    for name in names:
        values = [row["scores"][name] for row in rows if row["scores"].get(name) is not None]
        scores[name] = {"n": len(values), "mean": fmean(values) if values else None}
    return {
        "questions": len(rows), "travelers": len({row["owner"] for row in rows}), "scores": scores,
        "median_ms": median(row["elapsed_ms"] for row in rows) if rows else None,
        "decision_emitted": sum(row["result"]["decision"] is not None for row in rows),
        "failure": dict(Counter(row["failure"] for row in rows)),
        "known_unsupported_decisions": sum(bool((row["source_support"] or {}).get("known_unsupported_decision")) for row in rows),
        "answer_text_count": sum(row["source_support"] is not None for row in rows),
        "invalid_fact_citations": sum((row["source_support"] or {}).get("invalid_fact_citations", 0) for row in rows),
    }


def summarize(rows, classification):
    reports = {}
    for mode in ("A", "B"):
        reports[mode] = {}
        for method in (*METHODS, "rrf_time_k10"):
            subset = [row for row in rows if row["mode"] == mode and row["method"] == method]
            groups = defaultdict(list)
            for row in subset:
                for key, value in row["facets"].items():
                    groups[f"{key}={value}"].append(row)
                if row["core"]:
                    groups["core"].append(row)
            reports[mode][method] = {"all": metrics(subset),
                                     "strata": {key: metrics(value) for key, value in sorted(groups.items())}}
    comparisons = {}
    for mode in ("A", "B"):
        core = [{**x, "owner_id": x["owner"], "question_id": x["id"]} for x in rows if x["core"] and x["mode"] == mode]
        comparisons[mode] = {
            f"{left}-{right}": existing._paired_change(core, left, right, seed=SEED)
            for left, right in (("scan", "rrf"), ("rrf_time", "rrf"), ("scan", "rrf_time"),
                                ("graph", "scan"), ("rerank", "graph"))
        }
    correct = [row["correct"] for row in classification if row["correct"] is not None]
    directions = [row["direction_correct"] for row in classification if row["direction_correct"] is not None]
    return {
        "modes": reports, "core_comparisons": comparisons,
        "classifier": {"n": len(correct), "correct": sum(correct), "accuracy": fmean(correct) if correct else None,
                       "direction_n": len(directions), "direction_correct": sum(directions),
                       "direction_accuracy": fmean(directions) if directions else None,
                       "unresolved_direction": sum(row["reference_direction"] in {"next", "prev"} and not row["direction"]
                                                   for row in classification),
                       "predicted_clarify": sum(row["predicted"] == "clarify" for row in classification),
                       "classification_confusion": dict(Counter(f'{row["reference_family"]} → {row["predicted_family"]}'
                                                                 for row in classification))},
    }


def _run_evaluation(root, cohort, inputs, *, strict):
    output = root / "results" / cohort
    if (output / "summary.json").is_file():
        return read(output / "summary.json")
    if (output / "started.json").is_file():
        raise StopStudy(f"{cohort} 評測已啟動但未完成；保留紀錄，禁止自動重跑")
    write(output / "started.json", {"cohort": cohort, "protocol": METHOD_CONFIG})
    model = _model()
    all_reports = {}
    for band, (corpus, questions, labels) in inputs.items():
        rows, classification = evaluate_band(corpus, questions, labels, model, strict=strict)
        write(output / f"outcomes{band}.json", rows)
        write(output / f"classifier{band}.json", classification)
        all_reports[band] = summarize(rows, classification)
    write(output / "summary.json", {"cohort": cohort, "reports": all_reports,
                                   "edge_fault_diagnostics": existing._structural_faults()})
    return read(output / "summary.json")


def explore_luna(root, *, provisional=False):
    source = root / "luna" / ("provisional" if provisional else "revision")
    inputs = {band: (read(SOURCE / f"corpus{band}.json"), read(source / f"questions{band}.json"),
                     read(source / f"labels{band}.json")) for band in BANDS}
    return _run_evaluation(root, "luna-provisional" if provisional else "luna", inputs, strict=False)


def holdout_files(root):
    independent = root / "independent"
    return {key: independent / f"{key}.json" for key in ("corpus", "questions", "labels", "quality")}


def evaluate_independent(root):
    verify_methods(root)
    files = holdout_files(root)
    verify(root / "independent/seal.json", {**files, "method_seal": root / "methods-seal.json"})
    payloads = {key: read(path) for key, path in files.items()}
    if not payloads["questions"]:
        return {}
    return _run_evaluation(root, "independent", {
        "20": (payloads["corpus"], payloads["questions"], payloads["labels"]),
    }, strict=True)
