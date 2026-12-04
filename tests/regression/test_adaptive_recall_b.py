import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from neo4j import GraphDatabase

from backend.recall.adaptive_recall import AdaptiveRecallB, CandidatePacket, Response
from backend.core.config import Settings
from backend.llm.client import OpenAILLM
from backend.retrieval.service import SearchService
from backend.recall.temporal_recall import TemporalRecall
from backend.travel.store import Neo4jTravelRepository
from tests.fixtures.embedders import RealTestEmbedder
from tests.fixtures.recall_api import setup_app


def output(package, event, *, checks=(), context=(), answer="已找到足跡。", scope="none", value=""):
    def source(eid):
        return next(row["sources"][0][0] for row in package["events"] if row["event_id"] == eid)

    return Response(
        status="supported_proposal", collection_scope=scope, scope_value=value, clarification="",
        parts=[{"answer": answer, "target_source_ids": [source(event["id"])],
                "context_source_ids": [source(eid) for eid in context], "checks": list(checks)}],
    )


def condition(kind, event, span, *, ref="", value=""):
    return {"kind": kind, "event_id": event["id"], "reference_id": ref, "value": value, "query_span": span}


@pytest.fixture
def recovery_fixture(tmp_path, monkeypatch):
    app, _, _, _, trip, rows = setup_app(tmp_path, enabled=False, adaptive_recall_b_enabled=True, stop_limit=4)
    adaptive = app.state.conversations.adaptive_recall
    repo = app.state.travel
    owner = 'alice-id'

    def graph_detail(account, trip_id):
        detail = repo.get_trip_detail(account, trip_id)
        if detail:
            edges = detail['next_edges']
            detail['next_degrees'] = {event['id']: {
                'outgoing': sum(e['from_id'] == event['id'] for e in edges),
                'incoming': sum(e['to_id'] == event['id'] for e in edges),
            } for event in detail['events']}
        return detail

    monkeypatch.setattr(adaptive.retrieval, 'graph_available', True)
    monkeypatch.setattr(adaptive.retrieval, '_path_detail', graph_detail)
    return adaptive, repo, owner, trip, rows, graph_detail


@pytest.mark.parametrize('variant', ['correct', 'excluded_middle', 'wrong_anchor', 'wrong_context', 'fork',
                                     'missing_edge', 'missing_candidate', 'condition', 'repeat_anchor', 'stale'])
def test_b_recovers_only_a_proved_stop(recovery_fixture, monkeypatch, variant):
    b, repo, owner, trip, rows, graph_detail = recovery_fixture
    anchor, wrong, correct, other = rows
    question = '從青松廟離開後，第二站是哪裡？'
    filters, context, trace = {}, None, {}
    if variant == 'wrong_context':
        context = {**other, 'event_id': other['id'], 'recall_selected': True}
    if variant in {'missing_candidate', 'excluded_middle'}:
        filters['excluded_event_ids'] = {(correct if variant == 'missing_candidate' else wrong)['id']}
    if variant == 'condition':
        question = '從青松廟離開後，第二站是哪裡？門票多少錢？'
    if variant == 'repeat_anchor':
        repo.create_event(owner, trip['id'], {**anchor, 'time': '13:00'})
    if variant in {'fork', 'missing_edge'}:
        def damaged_detail(account, trip_id):
            detail = graph_detail(account, trip_id)
            if variant == 'fork':
                detail['next_degrees'][wrong['id']]['outgoing'] = 2
            else:
                detail['next_edges'] = [edge for edge in detail['next_edges'] if edge['to_id'] != correct['id']]
            return detail
        monkeypatch.setattr(b.retrieval, '_path_detail', damaged_detail)

    def generate(packet):
        draft = output(packet, other if variant == 'excluded_middle' else wrong,
                       context=[(other if variant == 'wrong_anchor' else anchor)['id']], answer='舊街是第二站。')
        if variant == 'stale':
            repo.update_event(owner, correct['id'], {**correct, 'notes': '修改了原文。'})
        return draft

    monkeypatch.setattr(b, 'generate', generate)
    result = b.answer(owner, question, filters, context, trace)
    assert trace['b_generation_calls'] == 1
    if variant in {'correct', 'excluded_middle'}:
        assert result.status == 'answered' and '紙藝館' in result.message and '舊街' not in result.message
        proof = result.candidates[0]['temporal_evidence']
        assert proof.source == 'NEXT' and [step.event_id for step in proof.steps] == [e['id'] for e in rows[:3]]
        assert trace['b_research_outcome'] == 'verified'
        assert trace['b_prior_product_outcome'] == 'ordinal_unverified'
    else:
        assert result.status in {'needs_clarification', 'insufficient_evidence'} and not result.items


@pytest.mark.parametrize('variant', [
    'recover', 'user_date', 'hint_fragment', 'different_date', 'wrong_hint_event', 'wrong_check_kind',
    'other_invalid_check', 'duplicate_check', 'foreign_source', 'wrong_context', 'wrong_anchor', 'stale_context',
    'stale_target', 'missing_edge', 'missing_candidate', 'ambiguous_anchor', 'extra_condition', 'broad_query',
])
def test_b_recovers_after_reference_hint_date_rejection(recovery_fixture, monkeypatch, variant):
    b, repo, owner, trip, rows, graph_detail = recovery_fixture
    anchor, first, second, other = rows
    question = '從青松廟離開後，第二站是哪裡？'
    if variant == 'extra_condition':
        question = '從青松廟離開後，第二站是哪裡？門票多少錢？'
    elif variant == 'user_date':
        question = '5月10日從青松廟離開後，第二站是哪裡？'
    elif variant == 'broad_query':
        question = '從青松廟離開後，去了哪裡？'
    reference = other if variant == 'wrong_context' else anchor
    context = {**reference, 'event_id': reference['id'], 'recall_selected': True}
    if variant == 'stale_context':
        context['version'] -= 1
    if variant == 'ambiguous_anchor':
        repo.create_event(owner, trip['id'], {**anchor, 'time': '13:00'})
    if variant == 'missing_edge':
        def missing_next(account, trip_id):
            detail = graph_detail(account, trip_id)
            detail['next_edges'] = [edge for edge in detail['next_edges'] if edge['to_id'] != second['id']]
            return detail
        monkeypatch.setattr(b.retrieval, '_path_detail', missing_next)
    filters = {'excluded_event_ids': {second['id']}} if variant == 'missing_candidate' else {}
    drafts, trace = [], {}

    def generate(packet):
        hint = f"追問參照的足跡：{reference['place_name']}（{reference['date']}）"
        if variant != 'stale_context':
            assert packet['question'] == f'{question}\n{hint}'
        span = hint
        if variant == 'hint_fragment':
            span = hint[8:]
        if variant == 'user_date':
            span = '5月10日'
        date_check = condition('city' if variant == 'wrong_check_kind' else 'date',
                               first if variant == 'wrong_hint_event' else reference, span,
                               value='2026-05-10' if variant in {'different_date', 'user_date'} else reference['date'])
        draft_anchor = other if variant == 'wrong_anchor' else anchor
        checks = [condition('after', first, question, ref=draft_anchor['id']), date_check]
        if variant == 'other_invalid_check':
            checks.append(condition('city', first, '不在原句的條件', value='臺中'))
        if variant == 'duplicate_check':
            checks.append(date_check)
        context_ids = list(dict.fromkeys([draft_anchor['id'], reference['id']]))
        draft = output(packet, first, context=context_ids, checks=checks, answer='舊街是第二站。')
        if variant == 'foreign_source':
            draft.parts[0].context_source_ids.append('S999')
        if variant == 'stale_target':
            repo.update_event(owner, second['id'], {**second, 'notes': '重新編輯。'})
        drafts.append((draft, draft.model_dump()))
        return draft

    monkeypatch.setattr(b, 'generate', generate)
    result = b.answer(owner, question, filters, context, trace)
    assert len(drafts) == trace['b_generation_calls'] == 1
    assert drafts[0][0].model_dump() == drafts[0][1]
    if variant == 'recover':
        assert trace['b_research_outcome'] == trace['b_prior_product_outcome'] == 'invalid_check'
        assert trace['b_outcome'] == 'recovered_ordinal'
        assert result.status == 'answered' and '紙藝館' in result.message and '舊街' not in result.message
        assert [item['event']['id'] for item in result.items] == [anchor['id'], second['id']]
        path = result.candidates[0]['temporal_evidence']
        assert path.source == 'NEXT' and [step.event_id for step in path.steps] == [e['id'] for e in rows[:3]]
    else:
        assert result.status == 'insufficient_evidence' and not result.items and 'b_recovery' not in trace


@pytest.mark.parametrize('variant', ['complete', 'same_name', 'missing_packet', 'missing_answer', 'extra_answer',
                                     'foreign_source', 'cross_trip', 'changed', 'fork', 'missing_edge'])
def test_b_recovers_only_a_proved_complete_day(recovery_fixture, monkeypatch, variant):
    b, repo, owner, trip, rows, graph_detail = recovery_fixture
    anchor, *expected = rows
    if variant == 'same_name':
        expected[-1] = repo.update_event(owner, expected[-1]['id'], {**expected[-1], 'place_id': expected[0]['place_id']})
    if variant == 'extra_answer':
        expected.append(repo.create_event(owner, trip['id'], {**rows[-1], 'date': '2026-05-10'}))
    if variant == 'cross_trip':
        other_trip = repo.create_trip(owner, {**trip, 'name': '其他手記'})
        expected.append(repo.create_event(owner, other_trip['id'], {**rows[-1], 'place_name': '另一趟的店'}))
    if variant in {'fork', 'missing_edge'}:
        def damaged_detail(account, trip_id):
            detail = graph_detail(account, trip_id)
            if variant == 'fork':
                detail['next_degrees'][expected[0]['id']]['outgoing'] = 2
            else:
                detail['next_edges'] = [edge for edge in detail['next_edges'] if edge['to_id'] != expected[-1]['id']]
            return detail
        monkeypatch.setattr(b.retrieval, '_path_detail', damaged_detail)

    def generate(packet):
        events = expected[:-1] if variant in {'missing_packet', 'missing_answer'} else expected
        draft = output(packet, events[0], context=[anchor['id']], scope='candidate_only')
        part = draft.parts[0]
        part.target_source_ids = [next(row['sources'][0][0] for row in packet['events'] if row['event_id'] == e['id'])
                                  for e in reversed(events)]
        if variant == 'foreign_source':
            part.target_source_ids.append('S999')
        if variant == 'changed':
            repo.create_event(owner, trip['id'], {**rows[-1], 'place_name': '新增停留'})
        return draft

    monkeypatch.setattr(b, 'generate', generate)
    filters = {'excluded_event_ids': {expected[-1]['id']}} if variant == 'missing_packet' else {}
    trace = {}
    result = b.answer(owner, '離開青松廟後，當天還去了哪些地方？', filters, None, trace)
    if variant in {'complete', 'same_name'}:
        assert result.status == 'answered' and result.complete
        assert [item['event']['id'] for item in result.candidates] == [event['id'] for event in expected]
        assert all(item['temporal_evidence'].source == 'NEXT' for item in result.candidates)
        assert trace['b_research_outcome'] == trace['b_prior_product_outcome'] == 'incomplete_scope'
        if variant == 'same_name':
            assert result.message.count('舊街') == 2
    else:
        assert result.status != 'answered' and not result.items


@pytest.mark.parametrize(('phrase', 'index', 'status'), [
    ('第二站', 1, 'insufficient_evidence'),
    ('第二站', 2, 'answered'),
    ('下一站', 2, 'insufficient_evidence'),
    ('下一站', 1, 'answered'),
    ('去了哪裡', 2, 'answered'),
])
def test_b_checks_explicit_stop_count_even_with_broad_model_check(tmp_path, monkeypatch, phrase, index, status):
    app, _, _, _, _, rows = setup_app(tmp_path, enabled=False, adaptive_recall_b_enabled=True, stop_limit=3)
    conv = app.state.conversations
    anchor, target = rows[0], rows[index]
    span = '從青松廟離開後'
    monkeypatch.setattr(conv.llm, 'generate_adaptive_recall', lambda packet: output(
        packet, target, context=[anchor['id']], answer=f'{phrase}是{target["place_name"]}。',
        checks=[condition('after', target, span, ref=anchor['id'])],
    ), raising=False)
    owner = 'alice-id'
    message = conv.post_message(owner, conv.create_conversation(owner)['id'], f'{span}，{phrase}？')
    assert message['status'] == status
    if status == 'insufficient_evidence':
        assert not message['citations'] and target['place_name'] not in message['content']


def test_b_continues_proposed_recall_and_confirms_without_generation(tmp_path, monkeypatch):
    app, _, client, headers, _, rows = setup_app(tmp_path, enabled=False, adaptive_recall_b_enabled=True, stop_limit=3)
    conv = app.state.conversations
    owner = 'alice-id'
    cid = conv.create_conversation(owner)['id']
    packets = []

    def generate(packet):
        packets.append(packet)
        assert len(packets) <= 3
        return output(packet, rows[0 if len(packets) == 1 else 1])

    monkeypatch.setattr(conv.llm, 'generate_adaptive_recall', generate, raising=False)
    first = conv.post_message(owner, cid, '我記得有一家很安靜的店，在哪裡？')
    sid = first['recall_session']['id']
    second = conv.post_message(owner, cid, '我印象中是在臺中，那天有下雨。')
    assert second['recall_session']['id'] == sid
    third = conv.post_message(owner, cid, '不是青松廟，我記得附近有騎樓。')
    assert third['recall_session']['id'] == sid
    assert rows[0]['id'] not in {event['event_id'] for event in packets[2]['events']}
    assert packets[2]['question'].startswith(packets[0]['question'])
    assert '我印象中是在臺中' in packets[2]['question']
    assert '那天有下雨' in packets[2]['question'] and '騎樓' in packets[2]['question']

    route = f'/api/v1/conversations/{cid}/requests'
    request_id = str(uuid4())
    feedback = {'session_id': sid, 'action': 'confirm_event', 'subject_id': rows[1]['id']}
    assert client.post(route, json={'request_id': request_id, 'recall_feedback': feedback},
                       headers=headers).status_code == 202
    app.state.chat_jobs.process_pending()
    confirmed = client.get(f'{route}/{request_id}').json()['message']
    assert confirmed['status'] == 'answered'
    assert confirmed['recall_session']['status'] == 'confirmed'
    assert confirmed['citations'][0]['event_id'] == rows[1]['id']
    assert len(packets) == 3
    assert client.get(f'/api/v1/conversations/{cid}/messages').json()['items'][-1]['recall_session'] == confirmed[
        'recall_session'
    ]
    assert conv.post_message(owner, cid, '對。')['recall_session']['status'] == 'confirmed'
    assert len(packets) == 3


def test_b_named_attribute_is_not_mistaken_for_an_ambiguous_pronoun(tmp_path, monkeypatch):
    app, _, _, _, _, rows = setup_app(tmp_path, enabled=False, adaptive_recall_b_enabled=True, stop_limit=3)
    conv = app.state.conversations
    owner = 'alice-id'
    cid = conv.create_conversation(owner)['id']
    packets = []

    def generate(packet):
        packets.append(packet)
        if len(packets) == 1:
            return output(packet, rows[1], context=[rows[0]['id']])
        return Response(status='missing_fact', parts=[], clarification='', collection_scope='none', scope_value='')

    monkeypatch.setattr(conv.llm, 'generate_adaptive_recall', generate, raising=False)
    conv.post_message(owner, cid, '那趟有到哪裡？')
    trace = {}
    result = conv.post_message(owner, cid, '紙藝館那次的門票是多少？', evidence_trace=trace)
    assert result['status'] == 'insufficient_evidence'
    assert trace['b_outcome'] == 'missing_fact'
    assert len(packets) == 2


@pytest.mark.parametrize('stale', [False, True])
def test_b_confirm_fails_closed_for_unoffered_or_stale_candidate(tmp_path, monkeypatch, stale):
    app, _, _, _, _, rows = setup_app(tmp_path, enabled=False, adaptive_recall_b_enabled=True, stop_limit=3)
    conv = app.state.conversations
    owner = 'alice-id'
    cid = conv.create_conversation(owner)['id']
    calls = []

    def generate(packet):
        calls.append(packet)
        return output(packet, rows[0])

    monkeypatch.setattr(conv.llm, 'generate_adaptive_recall', generate, raising=False)
    message = conv.post_message(owner, cid, '以前去過哪間廟？')
    if stale:
        app.state.travel.update_event(owner, rows[0]['id'], {**rows[0], 'notes': '後來補寫。'})
    feedback = {'session_id': message['recall_session']['id'], 'action': 'confirm_event',
                'subject_id': rows[0 if stale else 1]['id']}
    result = conv.post_message(owner, cid, recall_feedback=feedback)
    assert result['status'] == 'needs_clarification' and not result['citations']
    assert result['recall_session']['status'] != 'confirmed'
    assert len(calls) == 1


def test_reserves_explicit_date_before_rrf_and_discloses_truncation(tmp_path):
    _, _, _, _, trip, rows = setup_app(tmp_path, enabled=False)
    events = {e["id"]: e for e in rows}
    ranked = [rows[-1]["id"], *(e["id"] for e in rows[:-1])]
    question = "5 月 9 日去了哪些地方？"
    packet = CandidatePacket(question, events, ranked, {trip["id"]: trip})
    assert rows[-1]["id"] not in packet.selected
    assert packet.payload["date_coverage"] == [
        {"literal": "5 月 9 日", "date": "05-09", "records": 11, "provided": 10},
    ]
    assert all(list(row) == ["event_id", "trip_id", "position", "sources"] for row in packet.payload["events"])


def test_b_queued_answer_preserves_citations_and_uses_one_generation(tmp_path, monkeypatch):
    app, _, client, headers, trip, events = setup_app(
        tmp_path, enabled=False, adaptive_recall_b_enabled=True, stop_limit=3,
    )
    conv = app.state.conversations
    packets = []

    def generate(packet):
        packets.append(packet)
        event = next(row for row in packet['events'] if row['event_id'] == events[0]['id'])
        source = next(row[0] for row in event['sources'] if row[1] == 'place_name')
        return {
            'status': 'supported_proposal', 'collection_scope': 'none', 'scope_value': '',
            'clarification': '', 'parts': [{'answer': '青松廟。', 'target_source_ids': [source],
                                          'context_source_ids': [], 'checks': []}],
        }

    monkeypatch.setattr(conv.llm, 'generate_adaptive_recall', generate, raising=False)
    cid = conv.create_conversation('alice-id')['id']
    request_id = str(uuid4())
    route = f'/api/v1/conversations/{cid}/requests'
    question = '我那次去的是哪一間廟？'
    assert client.post(route, json={'content': question, 'request_id': request_id},
                       headers=headers).status_code == 202
    app.state.chat_jobs.process_pending()
    message = client.get(f'{route}/{request_id}').json()['message']
    assert message['status'] == 'answered'
    assert message['citations'][0]['event_id'] == events[0]['id']
    assert message['citations'][0]['trip_id'] == trip['id']
    assert len(packets) == 1 and packets[0]['question'] == question
    assert client.get(f'/api/v1/conversations/{cid}/messages').json()['items'][-1]['recall_session'] == message[
        'recall_session'
    ]


@pytest.mark.parametrize("variant, status, outcome", [
    ("valid", "answered", "verified"),
    ("wrong_day", "insufficient_evidence", "invalid_check"),
    ("scope_overflow", "needs_clarification", "incomplete_scope"),
    ("wrong_price", "insufficient_evidence", "invalid_check"),
    ("modified", "insufficient_evidence", "stale_source"),
    ("foreign_source", "insufficient_evidence", "invalid_source"),
    ("provider_error", "unavailable", "generation_failed"),
    ("missing_drink", "insufficient_evidence", "missing_fact"),
])
def test_guards_publish_against_wrong_record_and_missing_evidence(tmp_path, monkeypatch, variant, status, outcome):
    app, _, _, _, _, rows = setup_app(tmp_path, enabled=False, adaptive_recall_b_enabled=True,
                                     stop_limit=None if variant == "scope_overflow" else 3)
    c, repo = app.state.conversations, app.state.travel
    owner = 'alice-id'
    foreign = repo.create_event("bob-id", repo.create_trip("bob-id", {
        "name": "另一人的手記", "start_date": "2026-05-09", "end_date": "2026-05-09",
    })["id"], {"date": "2026-05-09", "place_name": "青松廟", "category": "景點"})
    event = rows[0]
    if variant == "wrong_price":
        event = repo.update_event(owner, event["id"], {**event, "notes": "買了一份點心，花了八十元。"})
    text = "5 月 9 日我拜訪的廟在哪裡？"
    if variant == "wrong_price":
        text = "在青松廟花了九十元，那次在哪裡？"

    def generate(packet):
        assert foreign["id"] not in {r["event_id"] for r in packet["events"]}
        if variant == "provider_error":
            raise RuntimeError("offline failure")
        if variant == "missing_drink":
            return Response(status="missing_fact", parts=[], collection_scope="none", scope_value="",
                            clarification="當天喝了手沖咖啡。")
        if variant == "modified":
            repo.update_event(owner, event["id"], {**event, "notes": "來源已被編輯。"})
        selected = rows[0] if variant != "scope_overflow" else next(
            row for row in rows if row["id"] == packet["events"][0]["event_id"]
        )
        if variant == "wrong_price":
            checks = [condition("price", event, "花了九十元", value="90")]
        else:
            checks = [condition("date", selected, "5 月 9 日", value="05-10" if variant == "wrong_day" else "05-09")]
        result = output(packet, selected, checks=checks, scope="day" if variant == "scope_overflow" else "none",
                        value="05-09", answer="PRIVATE_DRAFT")
        if variant == "foreign_source":
            result.parts[0].context_source_ids.append(foreign["id"])
        return result

    monkeypatch.setattr(c.llm, 'generate_adaptive_recall', generate, raising=False)
    trace = {}
    result = c.post_message(owner, c.create_conversation(owner)["id"], text, evidence_trace=trace)
    assert result["status"] == status and trace["b_outcome"] == outcome
    assert trace["b_generation_calls"] == 1 and trace["product_model_calls"] == 3
    if status != "answered":
        assert result["citations"] == [] and "PRIVATE_DRAFT" not in result["content"]
        assert "手沖咖啡" not in result["content"]


def test_followup_keeps_scope_and_can_restore_a_rejected_candidate(tmp_path, monkeypatch):
    app, _, _, _, _, rows = setup_app(tmp_path, enabled=False, adaptive_recall_b_enabled=True, stop_limit=3)
    conv = app.state.conversations
    owner = 'alice-id'
    cid = conv.create_conversation(owner)["id"]
    packets = []

    def generate(packet):
        packets.append(packet)
        if len(packets) == 1:
            return Response(status="needs_clarification", parts=[], collection_scope="none", scope_value="",
                            clarification="選哪個？")
        if len(packets) == 2:
            return output(packet, rows[1])
        return output(packet, rows[0])

    monkeypatch.setattr(conv.llm, 'generate_adaptive_recall', generate, raising=False)
    initial = conv.post_message(owner, cid, "哪裡有買點心？")
    sid = initial["recall_session"]["id"]
    assert initial["status"] == "needs_clarification"
    reject = {"session_id": sid, "action": "exclude_event", "subject_id": rows[0]["id"]}
    second = conv.post_message(owner, cid, recall_feedback=reject)
    assert second["citations"][0]["event_id"] == rows[1]["id"]
    assert rows[0]["id"] not in {e["event_id"] for e in packets[1]["events"]}
    restored = conv.post_message(owner, cid, recall_feedback={**reject, "action": "restore_event"})
    assert restored["citations"][0]["event_id"] == rows[0]["id"]
    assert restored["recall_session"]["id"] == sid


def test_b_reuses_only_current_citation_as_followup_hint(tmp_path, monkeypatch):
    app, _, _, _, _, rows = setup_app(tmp_path, enabled=False, adaptive_recall_b_enabled=True, stop_limit=3)
    convo = app.state.conversations
    owner = "alice-id"
    cid = convo.create_conversation(owner)["id"]
    calls = []

    def generate(packet):
        calls.append(packet)
        return output(packet, rows[0], answer="青松廟")

    monkeypatch.setattr(convo.llm, "generate_adaptive_recall", generate, raising=False)
    assert convo.post_message(owner, cid, "以前去過哪間廟？")["status"] == "answered"
    assert convo.post_message(owner, cid, "那天我還去了哪裡？")["status"] == "answered"
    assert "追問參照的足跡：青松廟" in calls[-1]["question"]
    app.state.travel.update_event(owner, rows[0]["id"], {**rows[0], "notes": "已補寫內容。"})
    trace = {}
    stale = convo.post_message(owner, cid, "那天去了哪裡？", evidence_trace=trace)
    assert stale["status"] == "needs_clarification" and trace["b_outcome"] == "stale_reference"
    assert len(calls) == 2


def test_b_can_return_a_shared_value_or_source_backed_correction(tmp_path, monkeypatch):
    app, _, _, _, trip, rows = setup_app(tmp_path, enabled=False, adaptive_recall_b_enabled=True, stop_limit=2)
    convo = app.state.conversations
    owner = "alice-id"
    revisit = app.state.travel.create_event(owner, trip["id"], {
        "date": "2026-05-10", "place_id": rows[0]["place_id"], "category": "景點",
    })

    def generate(packet):
        if "臺南" in packet["question"]:
            return output(packet, rows[0], answer="足跡記的是臺中。",
                          checks=[condition("city", rows[0], "臺南", value="臺中")])
        return output(packet, rows[0], answer="兩次造訪都記為青松廟。", context=[revisit["id"]])

    monkeypatch.setattr(convo.llm, "generate_adaptive_recall", generate, raising=False)
    shared = convo.post_message(owner, convo.create_conversation(owner)["id"], "之前去的廟叫什麼？")
    assert shared["status"] == "answered"
    assert {cite["event_id"] for cite in shared["citations"]} == {rows[0]["id"], revisit["id"]}
    correction = convo.post_message(owner, convo.create_conversation(owner)["id"], "印象中在臺南拜拜，是在哪個城市？")
    assert correction["status"] == "answered" and correction["content"] == "足跡記的是臺中。"


def test_b_sdk_uses_one_response_parse_without_retry(monkeypatch):
    import openai

    from backend.recall.adaptive_recall_prompt import PROMPT

    output = Response(status="insufficient_evidence", parts=[], collection_scope="none", scope_value="",
                      clarification="")
    calls = []

    class Client:
        def __init__(self, **kwargs):
            assert kwargs["max_retries"] == 0
            self.responses = self

        def __enter__(self): return self

        def __exit__(self, *_): pass

        def parse(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(status="completed", output_parsed=output,
                                   usage=SimpleNamespace(input_tokens=30, output_tokens=5))

    monkeypatch.setattr(openai, "OpenAI", Client)
    assert OpenAILLM("fixture-key").generate_adaptive_recall({"question": "synthetic"}) == (output, (30, 5))
    assert len(calls) == 1
    assert calls[0]["instructions"] == PROMPT and calls[0]["text_format"] is Response
    assert calls[0]["model"] == "gpt-6-luna" and calls[0]["store"] is False


@pytest.mark.skipif(not os.getenv("TRAVELMEMO_B_TEST_URI"), reason="Isolated Neo4j opt-in")
def test_b_real_next_path_and_foreign_edge_fail_closed():
    with GraphDatabase.driver(os.environ["TRAVELMEMO_B_TEST_URI"], auth=None) as driver:
        repo = Neo4jTravelRepository(driver)
        repo.initialize()
        settings = Settings(_env_file=None, session_secret="isolated-neo4j-" * 4)
        search = SearchService(settings, repo, embedder=RealTestEmbedder())
        search.initialize()
        owner = f"b-test-{uuid4()}"
        other = f"b-other-{uuid4()}"

        def make_trip(account):
            return repo.create_trip(account, {
                "name": "海風散步", "start_date": "2026-06-10", "end_date": "2026-06-11",
                "timezone": "Asia/Taipei",
            })["id"]

        def add(account, trip, name, day):
            return repo.create_event(account, trip, {"place_name": name, "date": day,
                                                     "category": "景點", "notes": ""})

        trip = make_trip(owner)
        anchor = add(owner, trip, "紙藝館", "2026-06-10")
        middle = add(owner, trip, "海邊步道", "2026-06-10")
        target = add(owner, trip, "竹林書店", "2026-06-11")
        foreign = add(other, make_trip(other), "竹林書店", "2026-06-11")
        text = "紙藝館之後去的是哪間書店？"

        def generate(packet):
            assert foreign["id"] not in {row["event_id"] for row in packet["events"]}
            return output(packet, target, context=[anchor["id"]],
                          checks=[condition("after", target, "之後", ref=anchor["id"])])

        b = AdaptiveRecallB(TemporalRecall(search, temporal_enabled=False), generate, max_chars=24000)
        result = b.answer(owner, text, {}, None, {})
        assert result.status == "answered"
        proof = next(row["temporal_evidence"] for row in result.items if row["event"]["id"] == target["id"])
        assert proof.source == "NEXT" and [s.event_id for s in proof.steps] == [
            anchor["id"], middle["id"], target["id"],
        ]
        ordinal = "紙藝館之後，第二站是哪裡？"
        with_excluded_middle = {"excluded_event_ids": {middle["id"]}}
        result = b.answer(owner, ordinal, with_excluded_middle, None, {})
        assert result.status == "answered" and target["place_name"] in result.message
        proof = next(row["temporal_evidence"] for row in result.items if row["event"]["id"] == target["id"])
        assert [s.event_id for s in proof.steps] == [
            anchor["id"], middle["id"], target["id"],
        ]
        assert b.answer(owner, "紙藝館之後，當天第二站是哪裡？", {}, None, {}).status == "insufficient_evidence"
        driver.execute_query(
            "MATCH (a:Event {id:$a}),(b:Event {id:$b}) CREATE (a)-[:NEXT]->(b)",
            a=middle["id"], b=foreign["id"],
        )
        assert b.answer(owner, text, {}, None, {}).status == "insufficient_evidence"
        assert b.answer(owner, ordinal, {}, None, {}).status == "insufficient_evidence"
        driver.execute_query(
            "MATCH (:Event {id:$a})-[r:NEXT]->(:Event {id:$b}) DELETE r",
            a=middle["id"], b=foreign["id"],
        )
        driver.execute_query(
            "MATCH (:Event {id:$a})-[r:NEXT]->(:Event {id:$b}) DELETE r",
            a=middle["id"], b=target["id"],
        )
        assert b.answer(owner, text, {}, None, {}).status == "insufficient_evidence"


@pytest.mark.skipif(not os.getenv("TRAVELMEMO_B_TEST_URI"), reason="Isolated Neo4j opt-in")
def test_b_recovery_with_neo4j_preserves_revisits_and_checks_real_path():
    with GraphDatabase.driver(os.environ["TRAVELMEMO_B_TEST_URI"], auth=None) as driver:
        repo = Neo4jTravelRepository(driver)
        repo.initialize()
        settings = Settings(_env_file=None, session_secret="isolated-neo4j-" * 4)
        search = SearchService(settings, repo, embedder=RealTestEmbedder())
        search.initialize()
        owner = f"recovery-test-{uuid4()}"
        trip = repo.create_trip(owner, {
            "name": "海風散步", "start_date": "2026-06-10", "end_date": "2026-06-11",
            "timezone": "Asia/Taipei",
        })
        records = [repo.create_event(owner, trip["id"], {
            "place_name": name, "date": day, "time": f"{hour:02}:00", "category": "景點", "notes": "",
        }) for hour, name, day in [(10, "紙藝館", "2026-06-10"), (11, "海堤", "2026-06-10"),
                                 (12, "木作廊", "2026-06-10"), (13, "海堤", "2026-06-10"),
                                 (14, "觀鳥台", "2026-06-11")]]
        anchor, wrong, correct, revisit, next_day = records

        def generate(packet):
            assert all(event["trip_id"] == trip["id"] for event in packet["events"])
            query = packet["question"]
            if "當天還" in query:
                draft = output(packet, wrong, context=[anchor["id"]], scope="candidate_only")
                draft.parts[0].target_source_ids = [event["sources"][0][0] for event in packet["events"]
                                                    if event["event_id"] in {wrong["id"], correct["id"], revisit["id"]}]
                return draft
            return output(packet, wrong, context=[anchor["id"]], answer="海堤是第二站。")

        b = AdaptiveRecallB(TemporalRecall(search, temporal_enabled=False), generate, max_chars=24000)
        ordinal = "從紙藝館離開後，第二站是哪裡？"
        same_day = "離開紙藝館後，當天還去了哪些地方？"
        result = b.answer(owner, ordinal, {}, None, {})
        assert result.status == "answered" and result.candidates[0]["event"]["id"] == correct["id"]
        assert b.answer(owner, "從紙藝館離開後，當天第四站是哪裡？", {}, None, {}).status == "insufficient_evidence"
        result = b.answer(owner, same_day, {}, None, {})
        assert result.status == "answered" and result.message.count("海堤") == 2
        assert [item["event"]["id"] for item in result.candidates] == [e["id"] for e in records[1:4]]

        driver.execute_query("MATCH (a:Event {id:$a}),(b:Event {id:$b}) CREATE (a)-[:NEXT]->(b)",
                             a=wrong["id"], b=next_day["id"])
        assert b.answer(owner, ordinal, {}, None, {}).status == "insufficient_evidence"
        assert b.answer(owner, same_day, {}, None, {}).status == "needs_clarification"
        driver.execute_query("MATCH (:Event {id:$a})-[r:NEXT]->(:Event {id:$b}) DELETE r",
                             a=wrong["id"], b=next_day["id"])
        driver.execute_query("MATCH (:Event {id:$a})-[r:NEXT]->(:Event {id:$b}) DELETE r",
                             a=wrong["id"], b=correct["id"])
        assert b.answer(owner, ordinal, {}, None, {}).status == "insufficient_evidence"
        assert b.answer(owner, same_day, {}, None, {}).status == "needs_clarification"
