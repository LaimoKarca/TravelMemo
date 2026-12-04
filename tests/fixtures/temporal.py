from backend.retrieval.service import SearchService
from backend.recall.temporal_recall import TemporalRecall
from backend.travel.store import MemoryTravelRepository


class OfflineEmbedder:
    def encode_query(self, _text):
        return [1, 0]


def fixture(names):
    repo = MemoryTravelRepository()
    trip = repo.create_trip('owner', {'name': '淡水一日遊', 'start_date': '2026-04-10', 'end_date': '2026-04-10'})
    events = [repo.create_event('owner', trip['id'], {
        'place_name': name, 'city': '新北市', 'category': category,
        'date': '2026-04-10', 'time': time, 'notes': '',
    }) for name, category, time in names]
    return TemporalRecall(SearchService(None, repo, OfflineEmbedder())), trip, events
