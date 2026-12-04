from backend.conversation.recall_session import RecallCandidate, RecallFeedback, RecallInteraction, RecallSession
from backend.recall.temporal_recall import classify_temporal_recall


def test_amendment_without_yes_or_no_stays_in_session():
    state = RecallSession.start("我記得有間很貴的火鍋店。")
    assert state.is_followup("喔對了，我記得附近還有一間廟。")
    assert state.is_followup("不是，我記得那天下雨。")
    assert not state.is_followup("另外想查去年京都的行程。")
    assert not state.is_followup("哪裡搭得到去花蓮的車？")


def test_feedback_payload_requires_a_subject_for_exclusion():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        RecallFeedback(session_id="x", action="exclude_event")


def test_activity_anchor_preserves_action_and_explicit_scope():
    intent = classify_temporal_recall("我拜完月老後，我吃了什麼？")
    assert (intent.task, intent.condition, intent.attribute) == ("temporal_match", "meal", "dish")
    assert intent.anchor_activity == "求姻緣"
    assert intent.scope == "same_trip"
    assert classify_temporal_recall("拜完月老廟後，那天還去了哪些地方？").scope == "same_day"


def test_vague_rejection_does_not_default_to_the_offered_trip(monkeypatch):
    state = RecallSession.start("那天回程後去了哪裡？")
    row = RecallCandidate(event_id="visit", version=1, trip_id="trip", trip_version=1, date="2026-04-10",
                          place_name="渡船站", trip_name="海邊散步")
    state.candidate_role = "anchor"
    state.candidates = [row]
    state.seen[row.event_id] = row
    state.offered = ("trip", "trip")
    interaction = object.__new__(RecallInteraction)
    interaction.negative_feedback = True
    monkeypatch.setattr(interaction, "current", lambda owner, candidate: {"city": "新北市"})
    changed, _ = interaction._apply("owner", state, "不是這次，我記得2026-04-10", None)
    assert changed and state.anchor_clues == ["2026-04-10"]
    assert not state.active_exclusions("trip")
    interaction._apply("owner", state, "不是「海邊散步」那趟旅程", None)
    assert state.active_exclusions("trip") == {"trip"}
    interaction._apply("owner", state, "撤回排除「海邊散步」那趟旅程", None)
    assert not state.active_exclusions("trip")


def test_identical_places_prompt_a_specific_visit_without_suggesting_one():
    state = RecallSession.start("回程之後還去哪裡？")
    row = RecallCandidate(event_id="visit-a", version=1, trip_id="trip-a", trip_version=1,
                          date="2026-04-10", place_name="車站", trip_name="海邊散步")
    state.candidates = [row, row.model_copy(update={"event_id": "visit-b", "trip_id": "trip-b", "date": "2026-04-20"})]
    interaction = object.__new__(RecallInteraction)
    dimension, prompt = interaction._question(state)
    assert dimension == "visit" and "哪一天" in prompt
    assert state.offered is None
