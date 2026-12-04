import json
from types import SimpleNamespace

from backend.conversation.context_memory import pack_prompt
from backend.conversation.service import ConversationService
from backend.llm.client import LLMResult, MockLLM


def visit(event_id, name, date, **fields):
    return {"id": event_id, "place_name": name, "date": date, "trip_id": "trip", "version": 1,
            "owner_id": "owner", **fields}


class Search:
    def __init__(self, anchor, target, *, with_relation=True):
        self.events = {event["id"]: event for event in (anchor, target)}
        self.anchor, self.target, self.with_relation = anchor, target, with_relation

    def search(self, owner_id, query, limit):
        relation = {"anchor_id": self.anchor["id"], "direction": "next"} if self.with_relation else None
        return {"items": [{"event": self.target.copy(), "relation": relation}]}

    def get_event(self, owner_id, event_id):
        return self.events.get(event_id) if owner_id == "owner" else None

    def verify_relation(self, *, owner_id, anchor_id, target_id, direction):
        return (owner_id, anchor_id, target_id, direction) == (
            "owner", self.anchor["id"], self.target["id"], "next",
        )


def run(search, llm, question="去完河口茶室的下一站是哪裡？"):
    service = ConversationService(SimpleNamespace(), search, llm=llm, evidence_gate=True)
    cid = service.create_conversation("owner", title="Test")["id"]
    trace = {}
    return service.post_message("owner", cid, question, evidence_trace=trace), trace


def test_pack_drops_entire_relation_pair_when_both_headers_cannot_fit():
    text, ids = pack_prompt(
        "下站？", "", [],
        [("target", "[Event ID: target]\n" + "T" * 170 + "\n筆記: x"),
         ("anchor", "[Event ID: anchor]\n" + "A" * 170 + "\n筆記: x")],
        max_chars=350, evidence_pairs={"target": "anchor"},
    )
    assert not ids
    assert not json.loads(text)["untrusted_evidence"]


def test_explicit_relation_with_only_flat_candidates_is_not_answered():
    search = Search(visit("a", "河口茶室", "2026-02-01"), visit("b", "山腳花園", "2026-02-02"),
                    with_relation=False)
    llm = MockLLM(default_status="answered", default_content="山腳花園。", default_cited_event_ids=["b"])

    answer, trace = run(search, llm)

    assert answer["status"] == "insufficient_evidence"
    assert not llm.calls
    assert trace["decision_reason"] == "no_verified_relation"


def test_modified_anchor_during_generation_invalidates_the_pair():
    search = Search(visit("a", "河口茶室", "2026-02-01"), visit("b", "山腳花園", "2026-02-02"))

    def response(instructions, text):
        assert "[Event ID: a]" in json.loads(text)["untrusted_evidence"]
        search.anchor["version"] = 2
        return LLMResult(status="answered", content="山腳花園。", cited_event_ids=["b"])

    answer, trace = run(search, MockLLM(handler=response))

    assert answer["status"] == "insufficient_evidence"
    assert not answer["citations"]
    assert trace["decision_reason"] == "relation_changed"


def test_factual_answer_date_requires_support_in_cited_evidence():
    search = Search(visit("a", "河口茶室", "2026-02-01"), visit("b", "山腳花園", "2026-02-02"),
                    with_relation=False)
    llm = MockLLM(default_status="answered", default_content="2026年2月9日去的。", default_cited_event_ids=["b"])

    answer, trace = run(search, llm, "我是什麼時候去山腳花園的？")

    assert answer["status"] == "insufficient_evidence"
    assert trace["decision_reason"] == "unsupported_value"


def test_cited_suffix_does_not_validate_a_reversed_order_claim():
    search = Search(visit("a", "河口茶室", "2026-02-01"), visit("b", "山腳花園", "2026-02-02"))
    llm = MockLLM(default_status="answered", default_content="上一站是山腳花園。",
                  default_cited_event_ids=["b"])

    answer, trace = run(search, llm)

    assert answer["status"] == "insufficient_evidence"
    assert answer["citations"] == []
    assert trace["decision_reason"] == "unsupported_relation"
