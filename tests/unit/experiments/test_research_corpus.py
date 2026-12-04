import pytest

from experiments.fuzzy_recall import research_corpus
from experiments.fuzzy_recall.research_corpus import review_questions, verify_label


def test_ordered_gold_requires_the_actual_owner_trip_and_adjacent_position():
    events = {
        "a01": {"position": 0, "trip_id": "a"},
        "a02": {"position": 1, "trip_id": "a"},
        "a03": {"position": 2, "trip_id": "a"},
        "b02": {"position": 1, "trip_id": "b"},
    }
    label = {
        "expected": "unique",
        "event_ids": ["a02"],
        "alternative_ids": [],
        "anchor_id": "a01",
        "direction": "next",
        "distinguishing_question": None,
    }
    verify_label(label, events)
    for target in ("a03", "b02", "outside-this-owner"):
        with pytest.raises(ValueError):
            verify_label({**label, "event_ids": [target]}, events)


def test_ambiguous_question_keeps_candidates_without_assigning_an_answer():
    events = {"a01": {}, "b01": {}}
    label = {
        "expected": "clarify",
        "event_ids": [],
        "alternative_ids": ["a01", "b01"],
        "anchor_id": None,
        "direction": None,
        "distinguishing_question": "是哪一次下雨的時候？",
    }
    verify_label(label, events)
    with pytest.raises(ValueError):
        verify_label({**label, "event_ids": ["a01"]}, events)


def test_review_receives_opaque_ids_and_puts_labels_back_on_the_correct_cases(monkeypatch):
    def respond(client, model, instructions, schema, payload, tokens):
        cases = payload["questions"]
        assert all(item["slot"].startswith("q") and len(item["slot"]) == 3 for item in cases)
        assert all(set(item) == {"slot", "text"} for item in cases)
        return {"labels": [{"slot": item["slot"], "explanation": item["text"]} for item in cases]}

    monkeypatch.setattr(research_corpus, "request", respond)
    result = review_questions(None, "fixture", [], [
        {"slot": "clarify", "text": "one"},
        {"slot": "no_evidence", "text": "two"},
    ], "", 100)
    assert result["clarify"]["explanation"] == "one"
    assert result["no_evidence"]["explanation"] == "two"
