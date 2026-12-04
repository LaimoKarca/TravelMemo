import pytest

from backend.retrieval.directional_retrieval import RetrievalOptions, classify_recall_intent
from backend.retrieval.service import SearchService
from backend.travel.store import MemoryTravelRepository


class OfflineEmbedder:
    def encode_query(self, _query):
        raise RuntimeError("Vector index unavailable")


@pytest.fixture
def journeys():
    repo = MemoryTravelRepository()
    owner = "traveler"

    def trip(name):
        return repo.create_trip(owner, {
            "name": name, "start_date": "2026-05-01", "end_date": "2026-05-10", "timezone": "Asia/Taipei",
        })["id"]

    def event(trip_id, name, date, city, notes="", category="其他"):
        return repo.create_event(owner, trip_id, {
            "place_name": name, "date": date, "city": city, "notes": notes, "category": category,
        })["id"]

    trip_one = trip("第一趟")
    first = event(trip_one, "木門小廟", "2026-05-01", "臺中", "求姻緣時拿了紅線", "宗教")
    second = event(trip_one, "海邊咖啡店", "2026-05-02", "彰化", "拿鐵很濃", "咖啡")
    trip_two = trip("第二趟")
    duplicate = event(trip_two, "木門小廟", "2026-05-08", "彰化", "爬了幾層階梯", "宗教")
    other = event(trip_two, "青草書店", "2026-05-09", "彰化", "挑了兩本書", "書店")
    return repo, owner, first, second, duplicate, other


def test_narrative_word_does_not_change_rrf(journeys):
    repo, owner, *_ = journeys
    service = SearchService(None, repo, embedder=OfflineEmbedder(), retrieval_options=RetrievalOptions())
    query = "去木門小廟拿了紅線然後走樓梯，那間廟叫什麼？"
    assert service.search(owner, query) == service.search(owner, query, method="rrf")


def test_contextual_broad_after_requires_clarification(journeys):
    repo, owner, first, *_ = journeys
    service = SearchService(None, repo, embedder=OfflineEmbedder(), retrieval_options=RetrievalOptions())
    assert service.search(owner, "What came after?", anchor_id=first)["clarification"]


@pytest.mark.parametrize(("text", "kind", "direction"), [
    ("坐在木椅上聽見風聲。接下來去了哪裡？", "explicit_relation", "next"),
    ("有長凳的地方。離開那裡後，我馬上去了哪裡？", "explicit_relation", "next"),
    ("我在屋簷下等雨停。到那裡之前，我剛從哪一站過來？", "explicit_relation", "prev"),
    ("我記得雨聲，那之前緊接著去過哪一站？", "explicit_relation", "prev"),
    ("我記得騎車。那之後去了哪裡？", "broad_relation", "next"),
])
def test_requested_direction_is_scoped_to_the_question(text, kind, direction):
    intent = classify_recall_intent(text)
    assert (intent.kind, intent.direction) == (kind, direction)


def test_v2_batch_and_scoped_trace(journeys, monkeypatch):
    repo, owner, first, second, duplicate, other = journeys
    service = SearchService(None, repo, embedder=OfflineEmbedder(), retrieval_options=RetrievalOptions())
    original = service.store.get_adjacent_events_batch
    batch_calls = []

    def observe(*args):
        batch_calls.append(args)
        return original(*args)

    monkeypatch.setattr(service.store, "get_adjacent_events_batch", observe)
    trace = {}
    results = service.search(
        owner, "2026-05-01在台中木門小廟。下一站去哪裡？", filters={"city": "彰化", "category": "咖啡"},
        trace=trace, anchor_probe_depth=20,
    )
    assert len(batch_calls) == 1
    assert trace["anchor_ids"] == [first]
    assert trace["diagnostic_anchor_ids"] == [first]
    assert trace["adjacency"] == [
        {"anchor_id": first, "target_id": second, "direction": "next", "eligible": True},
    ]
    assert results["items"][0]["relation"]["anchor_id"] == first
    assert {item["event"]["id"] for item in results["items"]} == {second}
    assert not any(duplicate in str(args) or other in str(args) for args in batch_calls)


def test_v2_repeated_exact_anchor_without_disambiguation(journeys):
    repo, owner, *_ = journeys
    service = SearchService(None, repo, embedder=OfflineEmbedder(), retrieval_options=RetrievalOptions())
    result = service.search(owner, "木門小廟下一站去哪裡？")
    assert "2026-05-01" in result["clarification"]
    assert "2026-05-08" in result["clarification"]
    assert all(item["relation"] is None for item in result["items"])
