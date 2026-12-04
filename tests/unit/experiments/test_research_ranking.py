import hashlib
import json

import pytest

from experiments.fuzzy_recall.research_ranking import (
    BASELINES,
    development_conditions,
    execute,
    read_inputs,
    score_result,
    select,
    validate_labels,
)

OWNERS = {"anchor": "owner", "target": "owner", "other": "owner", "foreign": "another"}


def result(clarified=False):
    return {
        "items": [
            {
                "event": {"id": "target"},
                "score": 0.7,
                "relation": {"anchor_id": "anchor", "direction": "next"},
            }
        ],
        "clarification": "Which anchor?" if clarified else None,
        "vector_status": "ready",
    }


LABEL = {
    "query_id": "q1",
    "expected": "unique",
    "relevant_event_ids": ["target"],
    "anchor_event_id": "anchor",
    "direction": "next",
}


def test_anchors_are_measured_separately_from_attempts_and_verified_ranks():
    trace = {
        "direction": "next",
        "diagnostic_anchor_ids": ["other"] * 6 + ["anchor"],
        "anchor_ids": ["other"],
        "adjacency": [
            {
                "anchor_id": "anchor",
                "target_id": "target",
                "direction": "next",
                "eligible": False,
            }
        ],
    }
    score = score_result(result(clarified=True), trace, LABEL, OWNERS, "owner")
    assert score["raw_rank"] == 1
    assert score["decision_rank"] is None
    assert not score["anchor_recall_at_5"]
    assert score["anchor_recall_at_10"]
    assert score["anchor_recall_at_20"]
    assert not score["anchor_attempted"]
    assert score["correct_edge_seen"]
    assert not score["correct_edge_eligible"]
    assert not score["verified_top_1"]
    trace["anchor_ids"].append("anchor")
    trace["adjacency"][0]["eligible"] = True
    assert score_result(result(), trace, LABEL, OWNERS, "owner")["verified_top_1"]
    assert not score_result(result(clarified=True), trace, LABEL, OWNERS, "owner")["verified_top_1"]


def test_labels_and_results_reject_cross_owner_sources():
    queries = [{"query_id": "q1", "user_id": "owner"}]
    events = {
        key: {"owner_id": owner, "trip_id": "trip", "position": int(key != "anchor")}
        for key, owner in OWNERS.items()
    }
    validate_labels(queries, [LABEL], events)
    with pytest.raises(ValueError, match="foreign"):
        validate_labels(queries, [{**LABEL, "relevant_event_ids": ["foreign"]}], events)
    with pytest.raises(ValueError, match="adjacent"):
        validate_labels(queries, [{**LABEL, "direction": "prev"}], events)
    with pytest.raises(RuntimeError, match="cross-owner"):
        score_result(
            {**result(), "items": [{"event": {"id": "foreign"}}]}, {}, LABEL, OWNERS, "owner"
        )


def test_gold_fields_are_not_sent_to_search():
    class Service:
        def search(self, owner, text, **kwargs):
            assert owner == "owner"
            assert text == "Find a visit"
            assert kwargs["filters"] == {"city": "Taipei"}
            assert set(kwargs) == {"filters", "limit", "method", "trace", "anchor_probe_depth"}
            return result()

    query = {
        **LABEL,
        "user_id": "owner",
        "query_text": "Find a visit",
        "filters": {"city": "Taipei", "gold_only": "target"},
    }
    execute(Service(), query, BASELINES["next_baseline"], diagnostics=True)


def test_development_loader_verifies_only_selected_files(tmp_path):
    inputs = {"queries": [{"query_id": "q1"}]}
    data = {"dev-inputs.json": inputs, "dev-labels.json": [LABEL]}
    manifest = {"inputs": {"test-labels.json": "unused"}}
    for filename, item in data.items():
        raw = json.dumps(item).encode()
        (tmp_path / filename).write_bytes(raw)
        manifest["inputs"][filename] = hashlib.sha256(raw).hexdigest()
    (tmp_path / "frozen.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert read_inputs(tmp_path, "dev", None, False) == (inputs, inputs["queries"], [LABEL])
    (tmp_path / "dev-labels.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="changed"):
        read_inputs(tmp_path, "dev", None, False)


def test_configuration_selection_preserves_semantic_control_and_graph_support():
    conditions = development_conditions()

    def scores(anchors, supported_top1=3, semantic=8):
        return {
            "fuzzy_anchor": {
                "anchor_counts": {
                    "anchor_recall_at_10": anchors,
                    "anchor_attempted": anchors,
                    "verified_top_1": supported_top1,
                }
            },
            "semantic_rrf_identical": semantic,
            "semantic_controls": {"queries": 8},
        }

    rows = {name: scores(4) for name in conditions}
    rows["next_decompose_5"] = scores(6)
    rows["next_decompose_10"] = scores(7, supported_top1=2)
    rows["next_rerank_20"] = scores(8, semantic=7)
    chosen = select(rows, conditions)
    assert chosen["name"] == "next_decompose_5"
    assert chosen["eligible_for_candidate_default"]
