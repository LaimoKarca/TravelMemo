from fastapi.testclient import TestClient

from backend.app import create_app
from backend.auth.service import AuthService
from backend.core.config import Settings
from backend.llm.client import MockLLM
from backend.auth.store import MemoryStore
from backend.travel.store import MemoryTravelRepository
from tests.fixtures.conversation import login_user
from tests.fixtures.embedders import DummyEmbedder


def setup_app(tmp_path, *, enabled, stop_limit=None, multi=False, **feature_settings):
    auth_store = MemoryStore()
    settings = Settings(
        _env_file=None, session_secret='test-session-' * 4,
        allowed_emails='alice@example.com,bob@example.com', media_root=str(tmp_path),
        public_url='http://testserver', temporal_recall_enabled=enabled,
        temporal_recall_multi_anchor_enabled=multi,
        **feature_settings,
    )
    repo = MemoryTravelRepository()
    trip = repo.create_trip('alice-id', {
        'name': '中部週末', 'start_date': '2026-05-09', 'end_date': '2026-05-10', 'timezone': 'Asia/Taipei',
    })
    names = ['青松廟', '舊街', '紙藝館', '和風餐館', '茶室', '書店', '河岸', '廣場', '夜市', '旅店', '戲院', '車站']
    events = [repo.create_event('alice-id', trip['id'], {
        'date': '2026-05-09' if index < 11 else '2026-05-10',
        'time': None if index == 8 else f'{8 + index:02}:00', 'place_name': name,
        'city': '台中', 'notes': '', 'category': '美食' if index == 3 else '景點',
    }) for index, name in enumerate(names[:stop_limit])]
    app = create_app(
        settings, store=auth_store, sender=lambda *_: None, travel_repository=repo,
        embedder=DummyEmbedder(), llm=MockLLM(),
    )
    app.state.chat_jobs.initialize()
    auth = AuthService(settings, auth_store, lambda *_: None)
    client = TestClient(app)
    csrf = login_user(client, auth, 'alice@example.com', 'alice-id')
    return app, auth, client, {'X-CSRF-Token': csrf}, trip, events
