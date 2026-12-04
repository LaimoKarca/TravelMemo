from backend.recall_session import RecallFeedback, RecallInteraction
from backend.retrieval import SearchService
from backend.temporal_recall import TemporalRecall, classify_temporal_recall
from backend.travel_store import MemoryTravelRepository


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


def test_structured_parser_keeps_last_explicit_relation_and_date():
    question = '2024年7月17日那天，我先躲了一下雨，後來去看湖區的展覽。看完展後，那天還去了哪裡？'
    result = classify_temporal_recall(question, structured=True)
    assert result.task == 'temporal_range'
    assert '湖區的展覽' in result.anchor
    assert '躲雨' not in result.anchor and '躲了一下雨' not in result.anchor
    assert result.date_from == result.date_to == '2024-07-17'


def test_structured_activity_and_next_are_distinct():
    intent = classify_temporal_recall('木棧道散步後，在窗邊喝熱飲的歇腳去處是在哪裡？', structured=True)
    assert (intent.task, intent.anchor, intent.condition) == ('temporal_match', '木棧道散步', 'hot_drink')
    ambiguous = classify_temporal_recall('在市場吃過熱湯後，我接著先去看了哪一處老建築或展覽？', structured=True)
    assert ambiguous.task == 'first_matching'
    assert [choice.task for choice in ambiguous.alternatives] == ['adjacent']


def test_two_stage_explores_weak_anchor_without_calling_it_confirmed():
    original, _, events = fixture([('樹蔭公園', '景點', '08:00'), ('老木屋展示間', '文化', '09:00'),
                                    ('紙藝館', '文化', '10:00'), ('展館', '文化', '11:00')])
    query = '看過老木屋和工藝之後，後來還參觀了哪些文化景點？'
    before = TemporalRecall(original.search, anchor_limit=5).resolve('owner', query)
    after = TemporalRecall(original.search, anchor_limit=5, two_stage=True).resolve('owner', query)
    assert before.status == after.status == 'needs_clarification'
    assert not after.items
    assert after.branch_evidence[events[2]['id']][0]['anchor_id'] == events[1]['id']


def test_confirmed_start_does_not_discard_a_second_reference_or_subjective_condition():
    original, _, events = fixture([('老木屋', '景點', '09:00'), ('紙藝館', '文化', '10:00'),
                                    ('街口食堂', '美食', '11:00'), ('河岸', '景點', '12:00')])
    event = events[0]
    context = {"event_id": event["id"], "trip_id": event["trip_id"],
               "version": event["version"], "recall_selected": True}
    for structured in (False, True):
        recall = TemporalRecall(original.search, two_stage=True, structured=structured)
        for query in ('老木屋之後，我去吃午餐前的第二站是哪裡？',
                      '老木屋之後，有哪些停留能讓一天以不匆忙的節奏收尾？'):
            result = recall.resolve('owner', query, context=context)
            assert result.status == 'needs_clarification' and not result.items


def test_asking_drink_kind_checks_visit_notes_instead_of_returning_venue_only():
    original, _, _ = fixture([('鹽霧茶亭', '景點', '09:00')])
    recall = TemporalRecall(original.search, structured=True)
    query = '我記得在鹽霧茶亭坐下來喝茶，那時喝的茶是什麼種類？'
    assert recall.classify(query).attribute == "drink"
    result = recall.resolve("owner", query)
    assert result.status == "insufficient_evidence" and "飲品種類" in result.message


def test_the_recorded_drink_is_used_as_evidence_after_a_fuzzy_match():
    original, trip, _ = fixture([('木棧道', '景點', '09:00')])
    event = original.repository.create_event("owner", trip["id"], {
        "place_name": "水社茶亭", "date": "2026-04-10", "category": "咖啡",
        "notes": "我在步道旁點一杯熱紅茶，坐在窗邊；沒有急著查下一站。",
    })
    recall = TemporalRecall(original.search, structured=True)
    answer = recall.resolve("owner", "我在水社茶亭喝的茶是什麼種類？")
    assert answer.status == "answered" and "熱紅茶" in answer.message
    for beverage, status in (("熱飲", "answered"), ("熱咖啡", "insufficient_evidence")):
        path = recall.resolve("owner", f"木棧道之後，在窗邊喝{beverage}的地方是哪裡？")
        assert path.status == status
        assert bool(path.items and path.items[0]["event"]["id"] == event["id"]) == (status == "answered")


def test_ordinal_counts_intermediate_stops_before_filtering():
    recall, _, events = fixture([('福佑宮', '文化', '09:00'), ('河岸', '風景', '10:00'),
                                 ('市集', '購物', '11:00'), ('午餐店', '美食', '12:00')])
    result = recall.resolve('owner', '福佑宮之後的第三站是哪裡？', filters={'category': '美食'})
    assert result.status == 'answered'
    assert result.items[0]['event']['id'] == events[-1]['id']
    evidence = result.items[0]['temporal_evidence']
    assert evidence['source'] == 'position'
    assert [step['event_id'] for step in evidence['steps']] == [event['id'] for event in events]


def test_two_named_boundaries_exclude_both_endpoints_and_verify_both_paths():
    recall, _, events = fixture([('福佑宮', '文化', '09:00'), ('河岸', '風景', '10:00'),
                                 ('市集', '購物', '11:00'), ('淡水車站', '交通', '12:00'),
                                 ('午餐店', '美食', '13:00')])
    result = recall.resolve('owner', '離開福佑宮之後、到淡水車站之前，去了哪些地方？')
    assert result.status == 'answered'
    assert [item['event']['id'] for item in result.items] == [event['id'] for event in events[1:3]]
    evidence = result.items[0]['temporal_evidence']
    assert evidence['end_steps'][-1]['event_id'] == events[3]['id']
    assert recall.verify_evidence('owner', evidence)
    assert not recall.verify_evidence('stranger', evidence)
    evidence['end_steps'][-1]['version'] += 1
    assert not recall.verify_evidence('owner', evidence)


def test_repeated_end_boundary_can_be_selected_without_changing_start():
    recall, _, events = fixture([('福佑宮', '文化', '09:00'), ('河岸', '風景', '10:00'),
                                 ('淡水車站', '交通', '11:00'), ('市集', '購物', '12:00'),
                                 ('淡水車站', '交通', '13:00')])
    interaction = RecallInteraction(recall)
    state, result = interaction.step('owner', '福佑宮之後、到淡水車站之前，去了哪些地方？')
    assert result.status == 'needs_clarification' and state.anchor_side == 'end'
    assert {row.event_id for row in state.candidates} == {events[2]['id'], events[4]['id']}
    feedback = RecallFeedback(session_id=state.id, action='confirm_event', subject_id=events[2]['id'])
    _, result = interaction.step('owner', '', state, feedback=feedback)
    assert [item['event']['id'] for item in result.items] == [events[1]['id']]
    assert result.items[0]['temporal_evidence']['anchor_id'] == events[0]['id']


def test_nested_range_is_not_expanded_to_all_stops_after_reference():
    recall, _, _ = fixture([('青松廟', '文化', '09:00'), ('河岸', '風景', '10:00'),
                            ('淡水車站', '交通', '11:00'), ('市集', '購物', '12:00')])
    _, result = RecallInteraction(recall).step('owner', '青松廟之後，從河岸到淡水車站，那一小段去了哪些地方？')
    assert result.status == 'needs_clarification' and not result.items
    assert '起訖' in result.message


def test_compound_range_keeps_temple_and_revisit_separate():
    recall, _, events = fixture([('舊宿舍', '文化', '09:00'), ('河岸', '風景', '10:00'),
                                 ('福佑宮', '文化', '11:00'), ('晚餐店', '美食', '12:00'),
                                 ('舊宿舍', '文化', '13:00'), ('地方文化館', '文化', '14:00')])
    first_visit = events[0]
    result = recall.resolve(
        'owner', '那裡之後，那趟還去過哪些廟或地方文化館？如果有再回去看宿舍，我也想知道是哪幾次。',
        context={'event_id': first_visit['id'], 'trip_id': first_visit['trip_id'], 'version': first_visit['version']},
    )
    assert result.status == 'answered'
    assert [item['event']['id'] for item in result.items] == [events[i]['id'] for i in (2, 4, 5)]
    assert '重訪' in result.message


def test_fuzzy_direct_rrf_shortlist_is_not_a_confirmed_answer():
    recall, _, events = fixture([('河岸夜市', '美食', '11:00'), ('渡船站', '交通', '12:00')])
    result = recall.direct_recall('owner', '我記得是在夜市買的，是哪裡？')
    assert result.status == 'needs_clarification' and not result.items
    assert result.candidates[0]['event']['id'] == events[0]['id']


def test_day_range_reads_past_hop_limit_and_discloses_display_limit():
    recall, trip, _ = fixture([(f'第{i}站', '文化', f'{i:02d}:00') for i in range(12)])
    result = recall.resolve('owner', '2026-04-10 那天全部去了哪些地方？', filters={'trip_id': trip['id']}, limit=10)
    assert result.status == 'answered'
    assert result.total_matches == 12 and not result.complete
    assert len(result.items) == 10


def test_context_day_is_not_restricted_to_events_after_mentioned_place():
    recall, trip, events = fixture([('海岸', '風景', '09:00'), ('河岸', '風景', '10:00'), ('市集', '購物', '11:00')])
    result = recall.resolve('owner', '那天全部去了哪些地方？', context={
        'event_id': events[1]['id'], 'trip_id': trip['id'], 'version': events[1]['version'],
    })
    assert result.complete and result.total_matches == 3
    assert [item['event']['id'] for item in result.items] == [event['id'] for event in events]


def test_stale_history_does_not_fall_back_to_another_visit():
    recall, trip, events = fixture([('福佑宮', '文化', '09:00'), ('河岸', '風景', '10:00')])
    result = recall.resolve('owner', '那裡之後下一站去哪？', context={
        'event_id': events[0]['id'], 'trip_id': trip['id'], 'version': 0,
    })
    assert result.status == 'needs_clarification' and not result.items


def test_missing_time_keeps_explicit_clock_window_incomplete():
    recall, trip, events = fixture([('福佑宮', '文化', '09:00'), ('河岸', '風景', None),
                                    ('市集', '購物', '11:30')])
    result = recall.resolve(
        'owner', '2026-04-10 上午09:00 至 10:00 去了哪些地方？', filters={'trip_id': trip['id']}
    )
    assert [item['event']['id'] for item in result.items] == [events[0]['id']]
    assert not result.complete and result.total_matches == 1
    assert '缺少' in result.message


def test_first_condition_does_not_skip_an_unknown_earlier_record():
    recall, _, _ = fixture([('福佑宮', '文化', '09:00'), ('未標地名', '未分類', '10:00'),
                             ('午餐店', '美食', '12:00')])
    result = recall.resolve('owner', '拜完福佑宮後第一間餐廳在哪？')
    assert result.status == 'insufficient_evidence'
    assert '較早' in result.message and not result.items


def test_same_place_twice_requires_anchor_clarification():
    recall, _, _ = fixture([('福佑宮', '文化', '09:00'), ('河岸', '風景', '10:00'),
                             ('福佑宮', '文化', '11:00'), ('市集', '購物', '12:00')])
    result = recall.resolve('owner', '福佑宮後第三站是哪裡？')
    assert result.status == 'needs_clarification' and not result.items
    assert '多次' in result.message


def test_multi_anchor_explores_second_visit_and_retains_shared_target_proofs():
    original, _, events = fixture([('福佑宮', '文化', '09:00'), ('河岸', '風景', '10:00'),
                                    ('福佑宮', '文化', '11:00'), ('午餐店', '美食', '12:00')])
    query = '福佑宮之後，第一次吃飯在哪？'
    assert original.resolve('owner', query).status == 'needs_clarification'
    recall = TemporalRecall(original.search, anchor_limit=5)
    result = recall.resolve('owner', query)
    assert result.status == 'answered'
    assert [item['event']['id'] for item in result.items] == [events[3]['id']]
    proofs = result.branch_evidence[events[3]['id']]
    assert {proof['anchor_id'] for proof in proofs} == {events[0]['id'], events[2]['id']}
    assert all(recall.verify_evidence('owner', proof) for proof in proofs)
    capped = TemporalRecall(original.search, anchor_limit=1).resolve('owner', query)
    assert capped.status == 'needs_clarification'


def test_multi_anchor_does_not_traverse_weak_candidates_or_leak_foreign_events():
    original, trip, events = fixture([('福佑宮', '文化', '09:00'), ('福佑公園', '風景', '10:00'),
                                       ('午餐店', '美食', '11:00')])
    repo = original.repository
    other = repo.create_trip('another', {'name': '私人手記', 'start_date': '2026-04-10', 'end_date': '2026-04-10'})
    repo.create_event('another', other['id'], {
        'place_name': '福佑宮', 'city': '新北市', 'category': '文化', 'date': '2026-04-10', 'time': '09:00', 'notes': '',
    })
    result = TemporalRecall(original.search, anchor_limit=5).resolve('owner', '福佑宮之後的下一站在哪？')
    assert result.status == 'answered'
    assert [item['event']['id'] for item in result.items] == [events[1]['id']]
    assert result.items[0]['temporal_evidence']['trip_id'] == trip['id']


def test_multi_anchor_soft_clue_does_not_remove_other_plausible_visits():
    original, _, events = fixture([('福佑宮', '文化', '09:00'), ('河岸', '風景', '10:00'),
                                    ('福佑宮', '文化', '11:00'), ('午餐店', '美食', '12:00')])
    repo = original.repository
    other = repo.create_trip('owner', {'name': '基隆週末', 'start_date': '2026-04-11', 'end_date': '2026-04-11'})
    alternate = repo.create_event('owner', other['id'], {
        'place_name': '福佑宮', 'city': '基隆', 'category': '文化', 'date': '2026-04-11', 'time': '09:00', 'notes': '',
    })
    repo.create_event('owner', other['id'], {
        'place_name': '港邊餐館', 'city': '基隆', 'category': '美食', 'date': '2026-04-11', 'time': '10:00', 'notes': '',
    })
    interaction = RecallInteraction(TemporalRecall(original.search, anchor_limit=5))
    start, _ = interaction.step('owner', '福佑宮之後，第一次吃飯在哪？')
    revised, result = interaction.step('owner', '好像在基隆', start)
    assert revised.id == start.id
    assert revised.candidates[0].event_id == alternate['id']
    assert revised.active_exclusions('trip') == set()
    assert {row.event_id for row in revised.candidates} == {events[0]['id'], events[2]['id'], alternate['id']}
    assert result.status == 'needs_clarification'


def test_multi_anchor_end_exclusion_leaves_intermediate_visit_in_the_proof():
    original, _, events = fixture([('福佑宮', '文化', '09:00'), ('河岸', '風景', '10:00'),
                                    ('淡水車站', '交通', '11:00'), ('市集', '購物', '12:00'),
                                    ('淡水車站', '交通', '13:00')])
    interaction = RecallInteraction(TemporalRecall(original.search, anchor_limit=5))
    state, result = interaction.step('owner', '福佑宮之後、到淡水車站之前，去了哪些地方？')
    assert result.status == 'needs_clarification' and state.anchor_side == 'end'
    feedback = RecallFeedback(session_id=state.id, action='exclude_event', subject_id=events[2]['id'])
    revised, result = interaction.step('owner', '', state, feedback=feedback)
    assert revised.active_exclusions('event', 'anchor', 'end') == {events[2]['id']}
    assert revised.active_exclusions('event', 'anchor', 'start') == set()
    assert result.status == 'answered'
    ids = [step['event_id'] for step in result.items[0]['temporal_evidence']['end_steps']]
    assert ids == [event['id'] for event in events[1:]]
    restored, result = interaction.step('owner', '', revised, feedback=feedback.model_copy(update={'action': 'restore_event'}))
    assert restored.active_exclusions('event', 'anchor', 'end') == set()
    assert result.status != 'answered'


def test_multi_anchor_third_question_requires_new_discriminating_information():
    original, _, _ = fixture([('福佑宮', '文化', '09:00'), ('第一餐館', '美食', '12:00')])
    repo = original.repository
    for day, category in (('2026-04-11', '景點'), ('2026-04-12', '休閒')):
        trip = repo.create_trip('owner', {'name': f'旅程 {day}', 'start_date': day, 'end_date': day})
        repo.create_event('owner', trip['id'], {
            'place_name': '福佑宮', 'city': '新北', 'category': category, 'date': day, 'time': '09:00', 'notes': '',
        })
        repo.create_event('owner', trip['id'], {
            'place_name': f'{day} 餐館', 'city': '新北', 'category': '美食', 'date': day, 'time': '11:00', 'notes': '',
        })
    interaction = RecallInteraction(TemporalRecall(original.search, anchor_limit=5))
    first, _ = interaction.step('owner', '福佑宮之後，第一次吃飯在哪？')
    second, _ = interaction.step('owner', '不知道', first)
    assert second.asked == ['trip', 'date']
    stopped, _ = interaction.step('owner', '不知道', second, allow_third=True)
    assert stopped.status == 'unresolved' and len(stopped.asked) == 2
    default, _ = interaction.step('owner', '我記得2026-04-11', second)
    assert default.status == 'unresolved' and len(default.asked) == 2
    experimental, _ = interaction.step('owner', '我記得2026-04-11', second, allow_third=True)
    assert experimental.asked == ['trip', 'date', 'activity']


def test_first_match_limit_does_not_claim_to_exhaust_full_trip():
    recall, _, _ = fixture([('福佑宮', '文化', '09:00'),
                             *[(f'街道{i}', '風景', '10:00') for i in range(8)],
                             ('午餐店', '美食', '12:00')])
    result = recall.resolve('owner', '福佑宮後第一間餐廳在哪？')
    assert result.status == 'insufficient_evidence' and not result.complete
    assert '8 站' in result.message and '尚未核對' in result.message


def test_foreign_trip_is_not_used_even_as_clarification_candidate():
    recall, trip, events = fixture([('福佑宮', '文化', '09:00'), ('河岸', '風景', '10:00')])
    result = recall.resolve('stranger', '那裡之後下一站去哪？', context={
        'event_id': events[0]['id'], 'trip_id': trip['id'], 'version': events[0]['version'],
    })
    assert result.status == 'needs_clarification' and not result.items
    assert '福佑宮' not in result.message


def test_evidence_revalidation_checks_trip_version_and_malformed_data():
    recall, trip, _ = fixture([('福佑宮', '文化', '09:00'), ('河岸', '風景', '10:00')])
    result = recall.resolve('owner', '福佑宮後下一站去哪？')
    evidence = result.items[0]['temporal_evidence']
    assert recall.verify_evidence('owner', evidence)
    assert not recall.verify_evidence('stranger', evidence)
    assert not recall.verify_evidence('owner', {'steps': []})
    recall.repository.trips[trip['id']]['version'] += 1
    assert not recall.verify_evidence('owner', evidence)


def test_aggregation_counts_entire_range_before_display_limiting():
    recall, trip, _ = fixture([(f'街道{i}', '風景', '10:00') for i in range(12)])
    result = recall.resolve('owner', '2026-04-10 總共有幾筆足跡？', filters={'trip_id': trip['id']}, limit=5)
    assert result.status == 'answered' and result.task == 'comparison'
    assert result.total_matches == 12 and len(result.items) == 5


def test_price_comparison_reports_missing_amounts_and_rejects_mixed_units():
    recall, trip, events = fixture([('甲餐館', '美食', '09:00'), ('乙餐館', '美食', '10:00'),
                                    ('丙餐館', '美食', '11:00')])
    repo = recall.repository
    repo.events[events[0]['id']]['notes'] = '每人 TWD 250'
    repo.events[events[1]['id']]['notes'] = '每人 NT$ 330'
    filters = {'trip_id': trip['id']}
    result = recall.resolve('owner', '哪間餐廳最貴？', filters=filters)
    assert result.status == 'answered' and result.items[0]['event']['id'] == events[1]['id']
    assert '另有 1 筆無法納入' in result.message and not result.complete

    repo.events[events[1]['id']]['notes'] = '共 TWD 330'
    mixed = recall.resolve('owner', '哪間餐廳最貴？', filters=filters)
    assert mixed.status == 'insufficient_evidence' and not mixed.items


def test_premise_is_only_corrected_for_a_uniquely_identified_record():
    recall, _, events = fixture([('福佑宮', '文化', '09:00'), ('河岸', '風景', '10:00')])
    result = recall.resolve('owner', '我是不是在台南去過福佑宮？')
    assert result.status == 'answered' and result.items[0]['event']['id'] == events[0]['id']
    assert '新北市' in result.message and '不同' in result.message


def test_confirmation_with_an_unverified_city_and_place_question_asks_for_clues():
    recall, _, events = fixture([('河岸公園', '風景', '09:00')])
    recall.repository.events[events[0]['id']]['notes'] = '在堤岸等了一場雨。外套口袋裡有紙票。'

    reply = recall.resolve('owner', '我是不是在台南遇到那場雨，外套裡有張票？那是哪裡？')

    assert reply.status == 'needs_clarification'
    assert not reply.items and not reply.corrected_premise


def test_source_is_next_only_when_current_explicit_graph_edge_exists(monkeypatch):
    recall, _, _ = fixture([('福佑宮', '文化', '09:00'), ('河岸', '風景', '10:00')])
    recall.graph_available = True
    detail = recall.repository.get_trip_detail
    total_degrees = {}

    def checked_detail(owner, trip, *, verify_next=False):
        snapshot = detail(owner, trip)
        if not verify_next or not snapshot:
            return snapshot
        return {**snapshot, 'next_degrees': total_degrees}

    monkeypatch.setattr(recall.repository, 'get_trip_detail', checked_detail)
    owned = recall.repository.get_trips('owner')[0]
    anchor, target = detail('owner', owned['id'])['events']
    total_degrees[anchor['id']] = {'outgoing': 1, 'incoming': 0}
    total_degrees[target['id']] = {'outgoing': 0, 'incoming': 1}
    result = recall.resolve('owner', '福佑宮後下一站去哪？')
    next_evidence = result.items[0]['temporal_evidence']
    assert next_evidence['source'] == 'NEXT' and recall.verify_evidence('owner', next_evidence)

    # A foreign or unrelated NEXT endpoint is excluded from the scoped edge listing.
    # Its degree must still invalidate the visible edge's unambiguous proof.
    total_degrees[anchor['id']]['outgoing'] = 2
    next_result = recall.resolve('owner', '福佑宮後下一站去哪？')
    assert next_result.items[0]['temporal_evidence']['source'] == 'position'
    assert not recall.verify_evidence('owner', next_evidence)
    total_degrees[anchor['id']]['outgoing'] = 1
    total_degrees[target['id']]['incoming'] = 2
    assert not recall.verify_evidence('owner', next_evidence)
    total_degrees.clear()
    assert not recall.verify_evidence('owner', next_evidence)


def test_association_excludes_reference_trip_before_vector_top_k(monkeypatch):
    recall, reference_trip, events = fixture([('福佑宮', '文化', '09:00')])
    repo = recall.repository
    other = repo.create_trip('owner', {'name': '鹿港', 'start_date': '2026-04-10', 'end_date': '2026-04-10'})
    match = repo.create_event('owner', other['id'], {'place_name': '鹿港廟宇', 'category': '文化',
                                                     'date': '2026-04-10', 'notes': '寺廟拜拜'})
    queried = []

    def vector(owner, _vector, filters, limit):
        queried.append((owner, filters['trip_id']))
        return [(match, 0.9)]

    monkeypatch.setattr(recall.search.store, 'query_vector', vector)
    result = recall.resolve('owner', '另一趟旅程有類似那次嗎？', context={
        'event_id': events[0]['id'], 'trip_id': reference_trip['id'], 'version': events[0]['version'],
    })
    assert queried == [('owner', other['id'])]
    assert result.status == 'answered' and [item['event']['id'] for item in result.items] == [match['id']]


def test_explicit_association_anchor_takes_precedence_over_recent_context(monkeypatch):
    recall, context_trip, events = fixture([('福佑宮', '文化', '09:00')])
    repo = recall.repository
    named_trip = repo.create_trip('owner', {'name': '鹿港', 'start_date': '2026-04-10', 'end_date': '2026-04-10'})
    repo.create_event('owner', named_trip['id'], {'place_name': '龍山寺', 'category': '文化', 'date': '2026-04-10'})
    queried = []

    def vector(owner, _vector, filters, limit):
        queried.append((owner, filters['trip_id']))
        return [(events[0], 0.9)]

    monkeypatch.setattr(recall.search.store, 'query_vector', vector)
    context = {'event_id': events[0]['id'], 'trip_id': context_trip['id'], 'version': events[0]['version']}
    question = '另一趟旅程有沒有跟龍山寺類似的地方？'
    result = recall.resolve('owner', question, context=context)
    assert queried == [('owner', context_trip['id'])]
    assert result.items[0]['event']['id'] == events[0]['id']

    repo.create_event('owner', named_trip['id'], {'place_name': '龍山寺', 'category': '文化', 'date': '2026-04-10'})
    ambiguous = recall.resolve('owner', question, context=context)
    assert ambiguous.status == 'needs_clarification' and not ambiguous.items


def test_colloquial_times_and_nonadjacent_questions_keep_their_intents():
    window = classify_temporal_recall('2026 年 5 月 9 日下午兩點到五點，含兩點和五點，我去過哪些地方？')
    assert (window.task, window.date_from, window.time_from, window.time_to) == (
        'temporal_range', '2026-05-09', '14:00', '17:00',
    )
    unknown = classify_temporal_recall('2026 年 5 月 9 日兩點到五點，我去過哪些地方？')
    assert unknown.task == 'clarify'
    first = classify_temporal_recall('離開福佑宮後，第一次坐下來吃正餐是在哪裡？')
    assert (first.task, first.condition) == ('first_matching', 'meal')
    ordinal = classify_temporal_recall('福佑宮後面第三處是哪？')
    assert (ordinal.task, ordinal.hop) == ('exact_hop', 3)
    sequel = classify_temporal_recall('福佑宮再走兩站到了哪？')
    assert (sequel.task, sequel.anchor, sequel.hop) == ('exact_hop', '福佑宮', 2)


def test_natural_after_query_only_returns_single_constrained_match():
    recall, _, events = fixture([('福佑宮', '文化', '09:00'), ('河岸', '風景', '10:00'),
                                 ('市集', '購物', '11:00'), ('午餐店', '美食', '12:00')])
    query = '我記得去福佑宮拜拜後有吃東西，那間店叫什麼？'
    result = recall.resolve('owner', query)
    assert result.status == 'answered' and result.complete
    assert [item['event']['id'] for item in result.items] == [events[3]['id']]
    assert [step['event_id'] for step in result.items[0]['temporal_evidence']['steps']] == [
        event['id'] for event in events
    ]
    repo = recall.repository
    repo.create_event('owner', events[0]['trip_id'], {
        'place_name': '晚餐店', 'category': '餐飲', 'date': '2026-04-10', 'time': '18:00',
    })
    multiple = recall.resolve('owner', query)
    assert multiple.status == 'needs_clarification' and not multiple.items
    listed = recall.resolve('owner', '我那天去完福佑宮後還去吃了哪些餐廳？')
    assert listed.status == 'answered' and listed.complete
    assert [item['event']['place_name'] for item in listed.items] == ['午餐店', '晚餐店']
    first = recall.resolve('owner', '拜完福佑宮後，第一次用餐是哪間？')
    assert first.status == 'answered' and [item['event']['id'] for item in first.items] == [events[3]['id']]


def test_colloquial_temporal_scope_handles_context_and_horizon():
    recall, trip, events = fixture([('海岸步道', '風景', '08:00'), ('午餐店', '餐飲', '09:00'),
                                    *[(f'街道{i}', '風景', '10:00') for i in range(8)],
                                    ('晚餐店', '美食', '18:00')])
    user_context = {'event_id': events[0]['id'], 'trip_id': trip['id'], 'version': events[0]['version']}
    question = '之後有去吃東西，那一家店叫什麼？'
    bounded = recall.resolve('owner', question, context=user_context)
    assert bounded.status == 'insufficient_evidence' and not bounded.complete and not bounded.items
    assert '8 站' in bounded.message
    assert recall.resolve('owner', question).status == 'needs_clarification'
    results = recall.resolve('owner', '去完海岸步道後，那天吃了哪些餐廳？')
    assert results.complete and [item['event']['id'] for item in results.items] == [events[1]['id'], events[-1]['id']]


def test_requested_meal_and_price_require_attribute_evidence():
    recall, _, events = fixture([('海岸步道', '風景', '09:00'), ('市集', '購物', '11:00'),
                                 ('午餐店', '美食', '12:00')])
    question = '我記得走完海岸步道後好像還有去吃東西，吃了什麼？'
    missing = recall.resolve('owner', question)
    assert missing.status == 'insufficient_evidence' and missing.items[0]['event']['id'] == events[2]['id']
    recall.repository.events[events[2]['id']]['notes'] = '我想點牛肉麵但沒有點。我點了鹹粥和油條。'
    named_source = recall.resolve('owner', question)
    assert named_source.status == 'answered' and '鹹粥和油條' in named_source.message
    assert '牛肉麵' not in named_source.message
    assert named_source.items[0]['temporal_evidence']['hops'] == 2
    missing_price = recall.resolve('owner', '我去午餐店吃飯那次，花了多少錢？')
    assert missing_price.status == 'insufficient_evidence' and missing_price.items[0]['event']['id'] == events[2]['id']
    recall.repository.events[events[2]['id']]['notes'] = '最後結帳 300 元，含茶水。'
    valid_price = recall.resolve('owner', '我去午餐店吃飯那次，花了多少錢？')
    assert valid_price.status == 'answered' and '300 元，含茶水' in valid_price.message
    recall.repository.events[events[2]['id']]['notes'] = '差點花了 300 元。'
    hypothetical = recall.resolve('owner', '我去午餐店吃飯那次，花了多少錢？')
    assert hypothetical.status == 'insufficient_evidence'


def test_single_event_recall_and_explicit_cross_trip_reference_stay_distinct():
    single = classify_temporal_recall('我之前好像去過一家咖啡館，店裡放著爵士樂，是哪間？')
    association = classify_temporal_recall('另一趟旅程有沒有跟福佑宮類似的地方？')
    assert single.task == 'direct' and association.task == 'associative'


def test_natural_before_query_stays_in_the_requested_direction():
    recall, _, events = fixture([('午餐店', '餐飲', '09:00'), ('市集', '購物', '11:00'),
                                 ('海岸步道', '風景', '12:00'), ('晚餐店', '餐飲', '18:00')])
    result = recall.resolve('owner', '去海岸步道之前有吃東西，那家店叫什麼？')
    assert result.status == 'answered' and result.items[0]['event']['id'] == events[0]['id']
    evidence = result.items[0]['temporal_evidence']
    assert evidence['direction'] == 'prev'
    assert [step['event_id'] for step in evidence['steps']] == [event['id'] for event in reversed(events[:3])]


def test_fuzzy_city_correction_requires_two_corroborating_note_fragments():
    recall, _, events = fixture([('海岸步道', '風景', '09:00'), ('碼頭公園', '風景', '11:00')])
    first, second = (recall.repository.events[event['id']] for event in events)
    first['notes'] = '在岸邊拍風箏。相機鏡頭沾砂。'
    second['notes'] = '在岸邊拍風箏。我坐在碼頭邊。'
    weak_question = '好像是去基隆那次，我在岸邊拍風箏，那片海在哪裡？'
    weak = recall.resolve('owner', weak_question)
    assert weak.status == 'needs_clarification' and not weak.corrected_premise
    question = '好像是去基隆那次，我在岸邊拍風箏，相機鏡頭沾砂，那片海在哪裡？'
    corrected = recall.resolve('owner', question)
    assert corrected.status == 'answered' and corrected.corrected_premise
    assert corrected.items[0]['event']['id'] == events[0]['id'] and '新北市' in corrected.message
    second['notes'] += '不是相機鏡頭沾砂。'
    assert recall.resolve('owner', question).corrected_premise
    second['notes'] += '相機鏡頭沾砂。'
    ambiguous = recall.resolve('owner', question)
    assert ambiguous.status == 'needs_clarification' and not ambiguous.corrected_premise


def test_rank_score_cannot_choose_between_similar_revisits(monkeypatch):
    recall, _, events = fixture([('河畔書屋', '文化', '09:00'), ('午餐店', '美食', '11:00')])
    repo = recall.repository
    second_trip = repo.create_trip('owner', {'name': '週末', 'start_date': '2026-05-10', 'end_date': '2026-05-10'})
    revisit = repo.create_event('owner', second_trip['id'], {
        'place_name': '河畔書屋', 'city': '新北市', 'category': '文化',
        'date': '2026-05-10', 'time': '09:00', 'notes': '窗邊有一隻柴犬。點了柚子茶。',
    })
    repo.create_event('owner', second_trip['id'], {
        'place_name': '另外一家餐廳', 'category': '餐飲', 'date': '2026-05-10', 'time': '11:00',
    })
    repo.events[events[0]['id']]['notes'] = '窗邊有一隻柴犬。點了焦糖拿鐵。'

    def strong_first(_owner, _text, candidates, **_options):
        best = [event for event in candidates if event['id'] == events[0]['id']]
        ranked = [(event, 0.99, ['lexical']) for event in best]
        return ranked, [(event, 12.0) for event in best], [], 'ready'

    monkeypatch.setattr(recall, '_hybrid', strong_first)
    unclear = recall.resolve('owner', '我記得看到窗邊有柴犬之後去吃飯，那間店叫什麼？')
    assert unclear.status == 'needs_clarification' and not unclear.items
    narrowed = recall.resolve('owner', '2026-04-10 看到窗邊有柴犬之後去吃飯，那間店叫什麼？')
    assert narrowed.status == 'answered' and narrowed.items[0]['event']['id'] == events[1]['id']
    distinctive = recall.resolve('owner', '窗邊有一隻柴犬，點了焦糖拿鐵之後去吃飯，那間店叫什麼？')
    assert distinctive.status == 'answered' and distinctive.items[0]['event']['id'] == events[1]['id']
    assert revisit['trip_id'] != events[0]['trip_id']


def test_cross_trip_revisit_uses_reference_date_and_same_place_only():
    recall, _, _ = fixture([('河畔書屋', '文化', '09:00')])
    repo = recall.repository
    second_trip = repo.create_trip('owner', {'name': '週末', 'start_date': '2026-05-10', 'end_date': '2026-05-10'})
    revisit = repo.create_event('owner', second_trip['id'], {
        'place_name': '河畔書屋', 'city': '新北市', 'category': '文化', 'date': '2026-05-10',
    })
    repo.create_event('owner', second_trip['id'], {
        'place_name': '河畔畫廊', 'city': '新北市', 'category': '文化', 'date': '2026-05-10',
    })
    query = '除了 2026-04-10 那趟，我另一趟也有去過河畔書屋嗎？是哪一次？'
    result = recall.resolve('owner', query)
    assert result.task == 'associative' and result.status == 'answered'
    assert [item['event']['id'] for item in result.items] == [revisit['id']]
    assert recall.resolve('owner', query.replace('2026-04-10', '2026-04-11')).status == 'needs_clarification'
