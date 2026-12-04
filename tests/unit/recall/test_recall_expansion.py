from tests.fixtures.expansion import reply
from backend.recall.recall_expansion import ExpansionOutput, RecallExpansion, fuse_rankings
from backend.recall.temporal_recall import TemporalRecall
from tests.fixtures.temporal import fixture


def test_expansion_scope_cache_and_term_types():
    calls = []

    def provider(question, clues):
        calls.append(question)
        return reply(question, clues)

    service = RecallExpansion(provider, kinds={"synonym", "hypernym"})
    query = "我記得找過一處歇腳的地方，是哪裡？"
    for _ in range(2):
        suggestion = service.request("owner", query)
        assert suggestion.terms("target", query) == ("小憩",)
        assert not suggestion.terms("anchor", query)
    service.request("other", query).terms("target", query)
    assert calls == [query, query]


def test_rank_fusion_caps_expansion_and_can_surface_new_candidates():
    result = fuse_rankings(["a", "b"], [["c", "b"], ["c", "b"]], key=str, k=60)
    assert [entry for entry, score in result] == ["b", "a", "c"]


def test_direct_expansion_works_without_temporal_and_cannot_answer_from_generated_terms():
    recall, _, events = fixture([("小憩", "景點", "09:00")])
    candidate = TemporalRecall(recall.search, expansion=RecallExpansion(reply), temporal_enabled=False)
    question = "我記得找過一處歇腳的地方，是哪裡？"
    search = candidate.expanded_search("owner", question)
    assert search["items"][0]["event"]["id"] == events[0]["id"]
    reply_result = candidate.direct_recall("owner", question)
    assert reply_result.status == "needs_clarification"
    assert reply_result.candidates[0]["event"]["id"] == events[0]["id"]
    assert not reply_result.items
