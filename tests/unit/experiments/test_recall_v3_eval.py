from types import SimpleNamespace

import pytest

from backend.recall.temporal_recall import Intent
from experiments.natural_recall import recall_v3_eval
from experiments.natural_recall.recall_v3_eval import (
    Benchmark,
    PathResult,
    Timeline,
    evaluate_outcome,
    rerank_groups,
)


def fixture_rows():
    return [
        {
            "id": event_id,
            "owner_id": owner,
            "trip_id": owner,
            "position": pos,
            "date": "2026-01-01",
            "time": None,
            "category": category,
            "place_name": event_id,
            "notes": "",
        }
        for event_id, owner, pos, category in (
            ("a", "reader", 0, "文化"),
            ("b", "reader", 1, "交通"),
            ("c", "reader", 2, "餐飲"),
            ("x", "other", 0, "餐飲"),
        )
    ]


def test_positions_remain_searchable_while_faulty_next_edges_never_become_proof():
    intent = Intent("temporal_match", condition="meal")
    for fault_edges in ([], [("a", "c")], [("a", "x")]):
        timeline = Timeline(fixture_rows(), [*fault_edges, ("b", "c")])
        position = timeline.walk("reader", "a", intent, {}, graph=False, limit=8)
        graph = timeline.walk("reader", "a", intent, {}, graph=True, limit=8)
        assert [path.event_ids for path in position.paths] == [("a", "b", "c")]
        assert position.paths[0].source == "position"
        assert not position.paths[0].next_verified
        assert graph.status == "invalid_next"
        assert graph.paths == ()

    timeline = Timeline(fixture_rows(), [("a", "b"), ("b", "c")])
    graph = timeline.walk("reader", "a", intent, {}, graph=True, limit=8)
    assert graph.paths[0].event_ids == ("a", "b", "c")
    assert graph.paths[0].source == "NEXT"
    assert graph.paths[0].next_verified
    assert timeline.walk("other", "a", intent, {}, graph=True, limit=8).paths == ()


def test_explicit_path_rejects_extra_incoming_foreign_edge():
    timeline = Timeline(fixture_rows(), [("a", "b"), ("b", "c"), ("x", "b")])
    intent = Intent("temporal_match", condition="meal")
    scan = timeline.walk("reader", "a", intent, {}, graph=False, limit=8)
    graph = timeline.walk("reader", "a", intent, {}, graph=True, limit=8)
    assert scan.paths[0].event_ids == ("a", "b", "c")
    assert not scan.paths[0].next_verified
    assert graph.status == "invalid_next"
    assert graph.paths == ()


def test_graph_can_reach_a_fixed_stop_from_explicit_edges_alone():
    timeline = Timeline(fixture_rows(), [("a", "b"), ("b", "c")])
    timeline.by_position.clear()
    forward = timeline.walk("reader", "a", Intent("exact_hop", hop=2), {}, graph=True, limit=8)
    backward = timeline.walk("reader", "c", Intent("exact_hop", hop=2, direction="prev"), {}, graph=True, limit=8)

    assert forward.paths[0].event_ids == ("a", "b", "c")
    assert backward.paths[0].event_ids == ("c", "b", "a")


def test_metrics_distinguish_locating_an_event_and_answering_an_unknown_attribute():
    result = {
        "ranked_ids": ["c"],
        "selected_ids": [],
        "paths": [],
        "anchor_rank": ["a"],
        "decision": "insufficient",
        "complete": False,
        "operator": "conditional_after",
    }
    label = {
        "anchors": ["a"],
        "answers": [],
        "evidence": ["c"],
        "identifiable_entity_ids": ["c"],
        "reference_operator": "conditional_after",
        "decision": "insufficient",
        "paths": [],
    }
    scores = evaluate_outcome(result, label)
    assert scores["target_set_at_size"] is None
    assert scores["entity_hit_at_1"] is True
    assert scores["decision_correct"] is True
    assert scores["anchor_recall_at_10"] is True
    assert scores["next_path_set"] is None


def test_e_uses_existing_weights_without_reordering_stops_inside_an_anchor_group():
    first = ("a", (PathResult(("a", "u"), "NEXT", True),))
    second = (
        "b",
        (PathResult(("b", "v"), "NEXT", True), PathResult(("b", "v", "w"), "NEXT", True)),
    )
    groups = [first, second]
    assert rerank_groups(groups, ["a", "b"], {"w": 1, "u": 40}) == [second, first]
    assert rerank_groups(groups, ["a", "b"], {}) == groups


def test_time_filter_validates_only_rrf_targets_and_downgrades_an_incomplete_range(monkeypatch):
    events = fixture_rows()
    events.append({**events[2], "id": "d", "position": 3})
    benchmark = Benchmark(
        {"events": events, "edges": [{"from_id": "a", "to_id": "b"}]},
        SimpleNamespace(repository=object()),
    )
    monkeypatch.setattr(benchmark, "_anchor_pool", lambda *args: (["a"], "a"))

    def fail_if_graph_accessed(*args):
        raise AssertionError("The time-only baseline used an explicit graph edge")

    monkeypatch.setattr(benchmark.timeline, "_edge_verified", fail_if_graph_accessed)
    intent = Intent("temporal_range", anchor="a", condition="meal")
    answer = benchmark._ordered_outcome(
        "reader", intent, {}, "rrf_time", 8, "conditional_after", shortlist=["x", "d", "b"],
    )

    assert answer["ranked_ids"] == ["d"]
    assert answer["selected_ids"] == ["d"]
    assert answer["complete"] is False
    assert answer["paths"] == [{"event_ids": ("a", "b", "c", "d"), "source": "position", "next_verified": False}]


def test_time_filter_does_not_mistake_later_shortlist_candidate_for_first(monkeypatch):
    events = fixture_rows()
    events.append({**events[2], "id": "d", "position": 3})
    benchmark = Benchmark({"events": events, "edges": []}, SimpleNamespace(repository=object()))
    monkeypatch.setattr(benchmark, "_anchor_pool", lambda *args: (["a"], "a"))

    intent = Intent("first_matching", anchor="a", condition="meal")
    answer = benchmark._ordered_outcome(
        "reader", intent, {}, "rrf_time", 8, "first_matching", shortlist=["d"],
    )

    assert answer["ranked_ids"] == []
    assert answer["selected_ids"] == []
    assert answer["decision"] == "insufficient"
    assert answer["complete"] is False


def test_fact_literals_source_coverage_and_answer_decision_are_distinct():
    label = {"decision": "correct_premise", "answers": ["c"], "supported_facts": ["soupa", "soupb"]}
    result = {
        "ranked_ids": ["c"], "selected_ids": ["c"], "anchor_rank": ["a"], "paths": [],
        "operator": "conditional_after", "decision": "answer", "complete": True,
        "answer_text": "soupa and soupb", "fact_evidence": [
            {"event_id": "c", "text": "soupa"}, {"event_id": "x", "text": "soupb"},
        ],
    }

    scores = evaluate_outcome(result, label)

    assert scores["complete_answer_set"] is True
    assert scores["decision_correct"] is False
    assert scores["required_fact_literal_match"] is True
    assert scores["cited_fact_literal_recall"] == 0.5


def test_formal_source_is_rejected_before_loading_or_writing(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(recall_v3_eval, "WORK", tmp_path)
    destination = tmp_path / "results" / "unapproved"

    with pytest.raises(SystemExit) as error:
        recall_v3_eval.main(["--source", str(tmp_path / "formal"), "--output", str(destination)])

    assert error.value.code == 2
    assert "only accepts the local development corpus" in capsys.readouterr().err
    assert not destination.exists()
