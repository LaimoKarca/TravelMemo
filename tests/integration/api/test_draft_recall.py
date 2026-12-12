from copy import deepcopy

from fastapi.testclient import TestClient

from backend.conversation.jobs import ChatJobService, create_chat_job_router
from backend.retrieval.api import create_search_router
from backend.retrieval.drafts import DraftRecall
from backend.travel.footprint_store import FootprintStore
from backend.travel.store import MemoryTravelRepository
from tests.fixtures.conversation import create_test_api, login_user


class DraftRows:
    def __init__(self):
        self.rows = {
            "quick": self.row("quick", "alice-id", "在山路好了以後去看流星。", "追鯨魚", "ready"),
            "other": self.row("other", "bob-id", "流星，這是其他帳號的草稿。", "", "ready"),
            "old": self.row("old", "alice-id", "流星，已轉成正式足跡。", "", "committed"),
        }

    @staticmethod
    def row(id, owner, text, original, status):
        return {"id": id, "owner": owner, "version": 1, "text": text, "original_text": original,
                "fields": {"date": "2026-12-12"}, "status": status}

    def list_records(self, owner):
        return [row for row in self.rows.values() if row["owner"] == owner and row["status"] != "committed"]

    def get_record(self, owner, id):
        record = self.rows.get(id)
        return deepcopy(record) if record and record["owner"] == owner else None


class EmptySearch:
    def search(self, **_):
        return {"items": [], "vector_status": "ready"}


def build_api():
    app, auth, conversation, _ = create_test_api()
    trips = MemoryTravelRepository()
    trip = trips.create_trip("alice-id", {"name": "山上", "start_date": "2026-12-12", "end_date": "2026-12-14"})
    store = FootprintStore(trips)
    legacy = store.create("alice-id", trip["id"], "2026-12-13", "旅程中也去看流星。")
    rows = DraftRows()
    recall = DraftRecall(rows, store)
    conversation.draft_recall = recall
    app.include_router(create_search_router(auth, EmptySearch(), draft_recall=recall))
    jobs = ChatJobService(conversation)
    app.include_router(create_chat_job_router(auth, jobs))
    client = TestClient(app)
    headers = {"x-csrf-token": login_user(client, auth, "alice@example.com", "alice-id")}
    return client, headers, conversation, jobs, rows, legacy, auth


def test_drafts_are_supplemental_and_keep_search_filters():
    client, headers, _, _, _, legacy, auth = build_api()

    def search(**body):
        response = client.post("/api/v1/search", json={"query": "流星", **body}, headers=headers)
        assert response.status_code == 200
        return response.json()

    result = search()
    assert not result["items"]
    assert {draft["id"]: draft["source"] for draft in result["draft_items"]} == {
        "quick": "quick_memory", legacy["id"]: "trip_draft",
    }
    disabled = search(include_drafts=False)
    assert disabled == {key: value for key, value in result.items() if key != "draft_items"}
    assert "draft_items" not in search(query="鯨魚")
    assert [draft["id"] for draft in search(trip_id=legacy["trip_id"])["draft_items"]] == [legacy["id"]]
    assert [draft["id"] for draft in search(record_scope="standalone")["draft_items"]] == ["quick"]
    assert [draft["id"] for draft in search(date_to="2026-12-12")["draft_items"]] == ["quick"]
    headers["x-csrf-token"] = login_user(client, auth, "bob@example.com", "bob-id")
    assert [draft["id"] for draft in search()["draft_items"]] == ["other"]


def test_chat_keeps_draft_references_versioned_and_out_of_evidence():
    client, headers, service, jobs, rows, legacy, _ = build_api()
    service.search_service.events.clear()
    conversation = service.create_conversation("alice-id", "夜空")["id"]
    path = f"/api/v1/conversations/{conversation}"

    off = client.post(path + "/messages", json={"content": "哪裡去看流星？", "include_drafts": False}, headers=headers)
    on = client.post(path + "/messages", json={"content": "哪裡去看流星？"}, headers=headers)
    assert off.status_code == on.status_code == 200
    first, second = off.json(), on.json()
    assert "draft_items" not in first
    assert first["status"] == second["status"] == "insufficient_evidence"
    assert first["content"] == second["content"]
    assert first["citations"] == second["citations"] == []
    assert {item["id"] for item in second["draft_items"]} == {"quick", legacy["id"]}
    stored = service.store.get_messages("alice-id", conversation)[-1]
    assert all("text" not in reference for reference in stored["draft_references"])

    queued = client.post(path + "/requests", headers=headers, json={
        "request_id": "9b6d576c-6e51-49f2-a669-412adc75bc6b", "content": "哪裡去看流星？",
    })
    assert queued.status_code == 202
    assert jobs.process_pending() == 1
    polled = client.get(path + "/requests/" + queued.json()["id"], headers=headers).json()["message"]
    assert {item["id"] for item in polled["draft_items"]} == {"quick", legacy["id"]}

    rows.rows["quick"].update(version=2, text="修正後的私人敘事")
    changed = next(item for item in client.get(path + "/messages").json()["items"][-1]["draft_items"] if item["id"] == "quick")
    assert changed["state"] == "changed" and "text" not in changed
    del rows.rows["quick"]
    deleted = next(item for item in client.get(path + "/messages").json()["items"][-1]["draft_items"] if item["id"] == "quick")
    assert deleted["state"] == "deleted" and "text" not in deleted


def test_never_sends_supplemental_text_to_chat_model_or_its_history():
    client, headers, service, _, rows, _, _ = build_api()
    rows.rows["quick"]["text"] = "這是未確認的東京晴空塔私密草稿。"
    conversation = service.create_conversation("alice-id", "東京")["id"]
    path = f"/api/v1/conversations/{conversation}/messages"
    result = client.post(path, headers=headers, json={"content": "哪一天去了東京晴空塔？"}).json()
    assert result["status"] == "answered" and result["citations"][0]["event_id"] == "evt-tokyo"
    assert any(draft["id"] == "quick" for draft in result["draft_items"])
    client.post(path, headers=headers, json={"content": "東京晴空塔當天有門票嗎？"})
    assert len(service.llm.calls) == 2
    for call in service.llm.calls:
        assert "私密草稿" not in call["input_text"]
        assert "draft_references" not in call["input_text"]
