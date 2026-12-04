from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.auth import AuthService
from backend.config import Settings
from backend.llm import MockLLM
from backend.store import MemoryStore
from backend.travel_store import MemoryTravelRepository
from tests.test_conversation_api import login_user
from tests.test_search import DummyEmbedder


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


def test_feature_flag_preserves_old_search_and_chat_shapes(tmp_path):
    app, _, client, headers, _, _ = setup_app(tmp_path, enabled=False, multi=True)
    response = client.post('/api/v1/search', json={'query': '青松廟'}, headers=headers)
    assert response.status_code == 200
    assert set(response.json()) == {'items', 'clarification', 'photo_items', 'vector_status'}
    assert all('temporal_evidence' not in item for item in response.json()['items'])
    assert app.state.conversations.temporal_recall is None


def test_luna_only_is_shared_by_direct_search_and_chat(tmp_path, monkeypatch):
    from tests.test_recall_expansion import reply

    monkeypatch.setattr("backend.recall_expansion.OpenAIRecallExpansion", lambda *_a, **_kw: reply)
    app, _, client, headers, trip, _ = setup_app(
        tmp_path, enabled=False, temporal_recall_luna_expansion_enabled=True,
    )
    owner = "alice-id"
    event = app.state.travel.create_event(owner, trip["id"], {
        "date": "2026-05-10", "place_name": "小憩", "category": "景點",
    })
    question = "我記得找過一處歇腳的地方，是哪裡？"
    result = client.post("/api/v1/search", json={"query": question}, headers=headers)
    assert result.status_code == 200 and result.json()["items"][0]["event"]["id"] == event["id"]
    cid = app.state.conversations.create_conversation(owner)["id"]
    request_id = str(uuid4())
    route = f"/api/v1/conversations/{cid}/requests"
    response = client.post(route, json={"content": question, "request_id": request_id}, headers=headers)
    assert response.status_code == 202
    app.state.chat_jobs.process_pending()
    message = client.get(f"{route}/{request_id}").json()["message"]
    assert message["status"] == "needs_clarification"
    assert message["recall_session"]["candidates"][0]["event_id"] == event["id"]
    assert not message["citations"]
    assert app.state.conversations.temporal_recall.anchor_limit is None


def test_a_enabled_without_legacy_multi_anchor_flag(tmp_path):
    app, _, _, _, _, _ = setup_app(tmp_path, enabled=True, temporal_recall_anchor_exploration_enabled=True)
    assert app.state.conversations.temporal_recall.anchor_limit == 5
    assert app.state.conversations.temporal_recall.two_stage
    assert not app.state.conversations.temporal_recall.structured


@pytest.mark.parametrize("multi", [False, True])
def test_search_and_queued_chat_share_target_and_ordered_proof(tmp_path, multi):
    app, auth, client, headers, trip, events = setup_app(tmp_path, enabled=True, multi=multi)
    question = '青松廟之後第三站去了哪裡？'
    found = client.post('/api/v1/search', json={'query': question}, headers=headers)
    assert found.status_code == 200, found.text
    result = found.json()
    assert result['recall_status'] == 'answered', result
    item = result['items'][0]
    assert item['event']['id'] == events[3]['id']
    evidence = item['temporal_evidence']
    assert evidence['source'] == 'position'
    assert [step['event_id'] for step in evidence['steps']] == [event['id'] for event in events[:4]]

    cid = app.state.conversations.create_conversation('alice-id')['id']
    request_id = str(uuid4())
    route = f'/api/v1/conversations/{cid}/requests'
    assert client.post(route, json={'content': question, 'request_id': request_id}, headers=headers).status_code == 202
    app.state.chat_jobs.process_pending()
    queued = client.get(f'{route}/{request_id}').json()
    assert queued['message']['status'] == 'answered', queued
    assert queued['message']['citations'][0]['temporal_evidence'] == evidence

    history = client.get(f'/api/v1/conversations/{cid}/messages').json()
    assert history['items'][-1]['citations'][0]['state'] == 'current'
    repo = app.state.travel
    current_trip = repo.get_trip('alice-id', trip['id'])
    reordered = [events[0], events[2], events[1], *events[3:]]
    repo.reorder_events('alice-id', trip['id'], current_trip['version'], [event['id'] for event in reordered])
    app.state.conversations.temporal_recall = None  # Previously stored evidence still needs verification after rollback.
    stale = client.get(f'/api/v1/conversations/{cid}/messages').json()['items'][-1]['citations'][0]
    assert stale['state'] == 'changed'
    assert 'temporal_evidence' not in stale

    bob_csrf = login_user(client, auth, 'bob@example.com', 'bob-id')
    other = client.post('/api/v1/search', json={'query': question}, headers={'X-CSRF-Token': bob_csrf}).json()
    assert other['items'] == []
    assert client.get(f'{route}/{request_id}').status_code == 404


def test_range_search_reads_past_eight_hops_and_discloses_display_limit(tmp_path):
    _, _, client, headers, _, events = setup_app(tmp_path, enabled=True)
    response = client.post('/api/v1/search', json={
        'query': '青松廟之後，那天去了哪些地方？', 'limit': 9,
    }, headers=headers)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['recall_status'] == 'answered', result
    assert result['range_complete'] is False and result['total_matches'] == 10
    assert result['items'][-1]['event']['id'] == events[9]['id']
    assert result['items'][-1]['temporal_evidence']['hops'] == 9


def test_bounded_search_and_chat_share_end_evidence_and_revalidate_it(tmp_path):
    app, _, client, headers, trip, events = setup_app(tmp_path, enabled=True, stop_limit=5)
    question = '青松廟之後、到和風餐館之前，去了哪些地方？'
    search = client.post('/api/v1/search', json={'query': question}, headers=headers).json()
    assert [item['event']['id'] for item in search['items']] == [event['id'] for event in events[1:3]]
    proof = search['items'][0]['temporal_evidence']
    assert proof['end_steps'][-1]['event_id'] == events[3]['id']
    cid = app.state.conversations.create_conversation('alice-id')['id']
    route = f'/api/v1/conversations/{cid}/messages'
    message = client.post(route, json={'content': question}, headers=headers).json()
    assert message['citations'][0]['temporal_evidence'] == proof

    repo = app.state.travel
    current = repo.get_trip('alice-id', trip['id'])
    repo.reorder_events('alice-id', trip['id'], current['version'],
                        [events[i]['id'] for i in (0, 1, 2, 4, 3)])
    citation = client.get(route).json()['items'][-1]['citations'][0]
    assert citation['state'] == 'changed' and 'temporal_evidence' not in citation


def test_recall_continues_combined_feedback_and_clears_on_new_question(tmp_path):
    app, _, client, headers, trip, events = setup_app(tmp_path, enabled=True, stop_limit=4)
    repo = app.state.travel
    repo.events[events[3]['id']]['notes'] = '這家火鍋偏高，味道平平。'
    other = repo.create_trip('alice-id', {
        'name': '海邊週末', 'start_date': '2026-06-10', 'end_date': '2026-06-10',
    })
    rainy = repo.create_event('alice-id', other['id'], {
        'date': '2026-06-10', 'place_name': '海邊餐館', 'category': '美食',
        'notes': '下雨後吃了火鍋。價格很貴，味道普通。',
    })
    cid = app.state.conversations.create_conversation('alice-id')['id']
    route = f'/api/v1/conversations/{cid}/messages'

    def ask(**body):
        response = client.post(route, json=body, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    original = ask(content='我記得有間很貴的火鍋店，吃起來很普通。')
    task = original['recall_session']
    assert original['status'] == 'needs_clarification'
    assert {candidate['event_id'] for candidate in task['candidates']} == {events[3]['id'], rainy['id']}
    turn = ask(content='不是中部週末那趟，我記得那天下雨。')
    assert turn['recall_session']['id'] == task['id']
    assert turn['citations'][0]['event_id'] == rainy['id']
    assert turn['recall_session']['reversible'][0]['trip_id'] == trip['id']
    restored = ask(recall_feedback={
        'session_id': task['id'], 'action': 'restore_trip', 'subject_id': trip['id'],
    })
    assert restored['recall_session']['id'] == task['id']
    assert not restored['recall_session']['reversible']
    new = ask(content='另外，青松廟之後第三站去了哪裡？')
    assert new['recall_session']['id'] != task['id']
    assert new['citations'][0]['event_id'] == events[3]['id']
    assert not new['recall_session']['reversible']


def test_activity_anchor_can_find_later_meal_without_guessed_dish(tmp_path):
    app, _, client, headers, _, events = setup_app(tmp_path, enabled=True, stop_limit=4)
    app.state.travel.events[events[0]['id']]['notes'] = '進廟求紅線。'
    response = client.post('/api/v1/search', json={'query': '我拜完月老後吃了什麼？'}, headers=headers)
    result = response.json()
    assert response.status_code == 200, result
    assert result['recall_status'] == 'insufficient_evidence'
    assert result['items'][0]['event']['id'] == events[3]['id']
    assert result['items'][0]['temporal_evidence']['hops'] == 3


def test_unknown_replies_stop_and_event_exclusion_is_reversible(tmp_path):
    app, _, client, headers, trip, events = setup_app(tmp_path, enabled=True, stop_limit=4)
    repo = app.state.travel
    repo.events[events[3]['id']]['notes'] = '點了火鍋。價格很貴，普通。'
    other = repo.create_event('alice-id', trip['id'], {
        'place_name': '另外一間餐廳', 'city': '台中', 'category': '美食',
        'date': '2026-05-10', 'notes': '火鍋價格偏高，普通。',
    })
    cid = app.state.conversations.create_conversation('alice-id')['id']
    route = f'/api/v1/conversations/{cid}/messages'

    def ask(body):
        response = client.post(route, json=body, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    initial = ask({'content': '我記得有間很貴的火鍋店，吃起來很普通。'})
    sid = initial['recall_session']['id']
    ignored = ask({'recall_feedback': {'session_id': sid, 'action': 'exclude_event', 'subject_id': other['id']}})
    assert ignored['citations'][0]['event_id'] == events[3]['id']
    assert ignored['recall_session']['reversible'][0]['exclusion_scope'] == 'event'
    restored = ask({'content': '剛剛說錯，重新納入另外一間餐廳。'})
    assert {c['event_id'] for c in restored['recall_session']['candidates']} == {events[3]['id'], other['id']}
    assert restored['recall_session']['id'] == sid
    assert not restored['recall_session']['reversible']
    one = ask({'content': '不知道'})
    two = ask({'content': '不知道'})
    assert two['status'] == 'insufficient_evidence'
    assert two['recall_session']['clarification_turns'] == one['recall_session']['clarification_turns']
    assert two['recall_session']['status'] == 'unresolved'


def test_excluding_an_anchor_does_not_remove_it_from_later_places(tmp_path):
    app, _, client, headers, trip, events = setup_app(tmp_path, enabled=True, stop_limit=3)
    revisit = app.state.travel.create_event('alice-id', trip['id'], {
        'date': '2026-05-09', 'time': '12:00', 'place_name': '青松廟', 'category': '景點',
    })
    cid = app.state.conversations.create_conversation('alice-id')['id']
    route = f'/api/v1/conversations/{cid}/messages'
    initial = client.post(route, json={'content': '青松廟之後，那天還去了哪些地方？'}, headers=headers).json()
    assert initial['status'] == 'needs_clarification'
    current = client.post(route, json={'recall_feedback': {
        'session_id': initial['recall_session']['id'], 'action': 'exclude_event', 'subject_id': revisit['id'],
    }}, headers=headers).json()
    assert current['status'] == 'answered'
    assert current['recall_session']['confirmable'] is False
    assert {row['event_id'] for row in current['citations']} == {events[1]['id'], events[2]['id'], revisit['id']}
    assert current['citations'][-1]['temporal_evidence']['anchor_id'] == events[0]['id']


def test_search_and_chat_agree_when_the_meal_is_found_but_dish_is_missing(tmp_path):
    app, _, client, headers, _, events = setup_app(tmp_path, enabled=True, stop_limit=4)
    question = '我記得青松廟後有去吃東西，我吃了什麼？'
    search = client.post('/api/v1/search', json={'query': question}, headers=headers)
    assert search.status_code == 200, search.text
    result = search.json()
    assert result['recall_status'] == 'insufficient_evidence'
    item = result['items'][0]
    assert item['event']['id'] == events[3]['id']
    assert item['temporal_evidence']['hops'] == 3

    conversation = app.state.conversations.create_conversation('alice-id')['id']
    request = str(uuid4())
    path = f'/api/v1/conversations/{conversation}/requests'
    assert client.post(path, json={'content': question, 'request_id': request}, headers=headers).status_code == 202
    app.state.chat_jobs.process_pending()
    message = client.get(f'{path}/{request}').json()['message']
    assert message['status'] == 'insufficient_evidence'
    assert message['citations'][0]['event_id'] == events[3]['id']
    assert message['citations'][0]['temporal_evidence'] == item['temporal_evidence']
