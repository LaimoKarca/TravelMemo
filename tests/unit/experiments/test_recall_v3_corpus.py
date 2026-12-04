import json

import pytest

from experiments.natural_recall.recall_v3_corpus import formal_dry_run, stage, verify


def _write(tmp_path, name, value):
    (tmp_path / name).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def frozen_diaries(tmp_path):
    _write(tmp_path, "diaries.json", {"travelers": [
        {"owner_id": "u", "voice": "一筆虛構手記", "trips": [
            {"suffix": "A", "city": "臺中", "name": "港邊", "days": [
                {"date": "2025-04-04", "stops": [["09:00", "東門廟", "文化", "拜拜。"]]},
            ]},
        ]},
    ]})
    stage(tmp_path, "diaries")
    verify(tmp_path, "diaries")
    return tmp_path


def _card(clues):
    return {"case_id": "Q1", "owner_id": "u", "stratum": "no_name_low", "scenario_id": "u-1",
            "paired": False, "exposure": "low", "writer": {"clues": clues}}


def test_changed_diaries_cannot_start_card_stage(frozen_diaries):
    with (frozen_diaries / "diaries.json").open("a", encoding="utf-8") as handle:
        handle.write("\n")
    with pytest.raises(ValueError, match="diaries.json"):
        stage(frozen_diaries, "cards")
    assert not (frozen_diaries / "writer-inputs").exists()


@pytest.mark.parametrize("leak", ["東門廟", "u-A01"])
def test_writer_boundary_rejects_place_names_and_event_ids(frozen_diaries, leak):
    _write(frozen_diaries, "memory-cards.json", [_card([leak])])
    with pytest.raises(ValueError, match="writer input"):
        stage(frozen_diaries, "cards")
    assert not (frozen_diaries / "writer-inputs").exists()


def test_writer_and_evidence_reviewer_get_different_inputs(frozen_diaries):
    _write(frozen_diaries, "memory-cards.json", [_card(["去拜拜", "問在哪裡"])])
    stage(frozen_diaries, "cards")
    writer_input = json.loads((frozen_diaries / "writer-inputs/Q1.json").read_text(encoding="utf-8"))
    assert set(writer_input) == {"instruction", "clues"}
    _write(frozen_diaries, "question-draft.json", {"Q1": "我去拜拜的地方叫什麼？"})
    stage(frozen_diaries, "questions")
    evidence_input = json.loads((frozen_diaries / "evidence-input.json").read_text(encoding="utf-8"))
    assert set(evidence_input[0]) == {"owner_id", "case_id", "query_text"}
    with pytest.raises(FileExistsError):
        stage(frozen_diaries, "questions")


def test_evidence_cannot_reference_a_foreign_or_missing_event(frozen_diaries):
    _write(frozen_diaries, "memory-cards.json", [_card(["去拜拜", "問在哪裡"])])
    stage(frozen_diaries, "cards")
    _write(frozen_diaries, "question-draft.json", {"Q1": "我去拜拜的地方叫什麼？"})
    stage(frozen_diaries, "questions")
    _write(frozen_diaries, "evidence-draft.json", {"Q1": {"anchors": [], "answers": ["v-B01"],
                                                       "alternatives": [], "evidence": ["v-B01"]}})
    with pytest.raises(ValueError, match="Foreign or missing evidence"):
        stage(frozen_diaries, "evidence")
    assert not (frozen_diaries / "labels.json").exists()


def test_formal_plan_does_not_run_paid_generation():
    plan = formal_dry_run()
    assert plan["paid_api_calls"] == 0
    assert plan["approval_required"]
    assert sum(plan["quotas"].values()) == plan["questions"] == 100
    assert sum(plan["nonadjacent_quotas"].values()) == plan["quotas"]["no_name_low_nonadjacent"]
