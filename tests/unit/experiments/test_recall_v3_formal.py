from collections import Counter
from types import SimpleNamespace

import pytest

from experiments.natural_recall.recall_v3_corpus import FORMAL_QUOTAS
from experiments.natural_recall.recall_v3_formal import (
    OWNERS,
    PLACEHOLDER,
    Card,
    Question,
    Runner,
    Visit,
    _checked_question,
    _corpora,
    _layout,
    _normalize_card,
    _stable_diary_days,
    _writer_input,
)


def test_formal_plan_has_exact_five_questions_and_intended_a_b_coverage():
    planned = _layout()
    assert planned == _layout()
    assert all(len(items) == 5 for items in planned.values())
    assert all({slot["intended_trip"] for slot in items} == {"A", "B"} for items in planned.values())
    slots = [slot for items in planned.values() for slot in items]
    assert Counter(slot["stratum"] for slot in slots) == FORMAL_QUOTAS
    assert len({slot["scenario_id"] for slot in slots}) == 80
    assert sum(slot["paired"] for slot in slots) == 30
    modes = Counter(slot["mode"] for slot in slots if slot["stratum"] == "no_name_low_nonadjacent")
    assert set(modes.values()) == {5, 8, 12}


def test_corpus20_is_an_unchanged_prefix_of_each_frozen_trip():
    def sample_trip(title):
        return {"title": title, "city": "臺中市", "visits": [
            {"time": f"{8 + i % 5:02d}:00", "place": f"{title}店{i}",
             "category": "餐飲", "notes": "入口風大，裡頭座位靠窗。"}
            for i in range(30)
        ]}

    diaries = {owner: {"journal_a": sample_trip("舊城"), "journal_b": sample_trip("石街")}
               for owner in OWNERS}
    nested = _corpora(diaries)
    low, high = nested[20], nested[60]
    by_id = {event["id"]: event for event in high["events"]}
    assert len(low["events"]) == 400 and len(high["events"]) == 1200
    assert all(event == by_id[event["id"]] for event in low["events"])
    assert {tuple(edge.values()) for edge in low["edges"]} < {
        tuple(edge.values()) for edge in high["edges"]
    }


def test_extra_generated_stops_are_selected_with_clock_and_order_provenance():
    raw = [Visit(time=f"{8 + i % 6:02d}:00", place=f"地點{i}", category="景點", notes="景色開闊。")
           for i in range(36)]
    selected = _stable_diary_days(raw)
    assert [[position for position, _, _ in day] for day in selected] == [
        list(range(start, start + 5)) for start in range(1, 37, 6)
    ]
    assert all(event.time == clock for day in selected for _, event, clock in day)


def test_writer_boundary_hides_the_reference_and_rejects_full_names_and_notes():
    ref = [{"id": "FR01-A09", "place_name": "桂影堂", "notes": "我看完房裡的老相片才離開。"}]
    exact = {"exposure": "exact", "stratum": "exact"}
    vague = {"exposure": "low", "stratum": "no_name_low_nonadjacent"}
    card = Card(slot="FR01-1", clues=[f"到{PLACEHOLDER}以後的第三站"], name_ref="FR01-A09")
    assert _writer_input(exact, card, ref) == {"clues": [f"到{PLACEHOLDER}以後的第三站"]}
    assert _checked_question(exact, card, Question(text=f"{PLACEHOLDER}之後第三站是哪裡？"), ref) == (
        "桂影堂之後第三站是哪裡？"
    )
    for leaked in ("桂影堂", "FR01-A09", "我看完房裡的老相片才離開。"):
        invalid = Card(slot="FR01-1", clues=[leaked], name_ref=None)
        with pytest.raises(ValueError):
            _writer_input(vague, invalid, ref)
    with pytest.raises(ValueError, match="ordinal"):
        _checked_question(vague, Card(slot="FR01-2", clues=["逛完後去吃飯"], name_ref=None),
                          Question(text="逛完後第三站是哪裡？"), ref)


def test_unusable_card_references_are_normalized_without_admitting_exact_names():
    ref = [{"id": "FR01-A09", "date": "2025-10-03", "place_name": "桂影堂",
            "notes": "我看完房裡的老相片才離開。"}]
    exact, vague = {"exposure": "exact"}, {"exposure": "low"}
    orphan = Card(slot="FR01-1", clues=["從進去看老建築的地方出來之後"], name_ref="FR01-A09")
    normalized = _normalize_card(exact, orphan, ref)
    assert _writer_input(exact, normalized, ref) == {"clues": [
        "記得是 2025-10-03 那天的紀錄", "從進去看老建築的地方出來之後",
    ]}
    opaque = Card(slot="FR01-2", clues=[f"從{PLACEHOLDER}離開後"], name_ref="FR01-A09")
    assert _writer_input(vague, _normalize_card(vague, opaque, ref), ref) == {"clues": ["從那個地方離開後"]}
    leak = Card(slot="FR01-3", clues=["去桂影堂之後"], name_ref="FR01-A09")
    with pytest.raises(ValueError, match="Exact place"):
        _writer_input(exact, _normalize_card(exact, leak, ref), ref)


def test_known_checkpoint_is_reused_and_unresolved_attempt_cannot_send(tmp_path):
    received = Question(text="下雨後還有哪些去處？")
    calls = []

    def parse(**params):
        calls.append(params)
        return SimpleNamespace(
            output_parsed=received,
            model_dump=lambda **_: {"usage": {"input_tokens": 20, "output_tokens": 14},
                                    "status": "completed"},
        )

    client = SimpleNamespace(responses=SimpleNamespace(parse=parse))
    ledger = SimpleNamespace(halted=False)
    runner = Runner(tmp_path, client, ledger, 1)
    args = ("question", "FR01-1", "Prompt", {"clues": ["Rain"]}, Question, lambda item: item.text)
    assert runner.request(*args) == received.text
    assert runner.request(*args) == received.text
    assert len(calls) == 1
    assert calls[0]["store"] is False
    assert calls[0]["service_tier"] == "default"
    assert set(calls[0]) == {
        "model", "input", "instructions", "text_format", "max_output_tokens", "reasoning",
        "store", "service_tier",
    }
    (tmp_path / "restricted/requests/question/FR01-1/1/output.json").unlink()
    with pytest.raises(RuntimeError, match="Unresolved paid request"):
        runner.request(*args)
    assert len(calls) == 1
