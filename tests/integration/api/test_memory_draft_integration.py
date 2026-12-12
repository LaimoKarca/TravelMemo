from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.auth.store import MemoryStore
from backend.core.config import Settings
from backend.travel.memory_drafts import MemoryDraftService
from backend.travel.store import MemoryTravelRepository


def test_quick_draft_auth_audio_errors_and_source_after_draft_delete(tmp_path):
    settings = Settings(_env_file=None, session_secret="x" * 48, allowed_emails="owner@example.com,other@example.com",
                        smtp_host="localhost", media_root=str(tmp_path / "media"))
    codes = {}
    repo = MemoryTravelRepository()
    memory = MemoryDraftService(SimpleNamespace(media_root=settings.media_root), repo)
    app = create_app(settings, MemoryStore(), sender=lambda email, code: codes.update({email: code}),
                     travel_repository=repo, memory_draft_service=memory)
    with TestClient(app) as client:
        root = "/api/v1/memory-drafts"
        assert client.get(root).status_code == 401

        def login(email):
            assert client.post("/api/v1/auth/request-code", json={"email": email}).status_code == 200
            response = client.post("/api/v1/auth/verify-code", json={"email": email, "code": codes[email]})
            assert response.status_code == 200, response.text
            return {"X-CSRF-Token": response.json()["csrf_token"]}

        headers = login("owner@example.com")
        audio = root + f"/audio?request_id={uuid4()}"
        assert client.post(audio, content=b"x", headers={**headers, "Content-Type": "image/png"}).status_code == 415
        assert client.post(audio, content=b"x" * (10 * 1024 * 1024 + 1),
                           headers={**headers, "Content-Type": "audio/webm"}).status_code == 413
        body = {"text": "我原本寫到去過河畔", "request_id": str(uuid4())}
        assert client.post(root, json=body).status_code == 403
        created = client.post(root, headers=headers, json=body)
        assert created.status_code == 201, created.text
        draft = created.json()
        assert "owner_id" not in draft and "audio_name" not in draft
        path = root + "/" + draft["id"]
        assert client.get(root).json()["items"] == [draft]
        assert client.get("/api/v1/events").json()["items"] == []
        draft = client.patch(path, headers=headers, json={"version": draft["version"], "text": "更正為河口",
                             "fields": {"place_name": "河口", "date": "2026-12-12"}}).json()
        response = client.post(path + "/commit", headers=headers, json={"version": draft["version"], "request_id": str(uuid4())})
        assert response.status_code == 201, response.text
        result = response.json()
        assert client.delete(path + f"?version={result['draft']['version']}", headers=headers).status_code == 204
        assert client.get(path).status_code == 404
        event_id = result["event"]["id"]
        source_url = root + f"/event-source/{event_id}"
        assert client.get(source_url).json() == {"draft_id": draft["id"], "source": "text",
                                               "original_text": "我原本寫到去過河畔", "corrected_text": "更正為河口"}
        assert client.get(f"/api/v1/events/{event_id}").json().get("original_text") is None
        login("other@example.com")
        assert client.get(source_url).status_code == 404
