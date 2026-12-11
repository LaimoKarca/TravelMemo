from fastapi.testclient import TestClient

from backend.app import create_app
from backend.auth.store import MemoryStore
from backend.core.config import Settings


def test_invite_is_admin_only_and_survives_app_recreation():
    sent = []
    now = [1000.0]
    settings = Settings(_env_file=None, session_secret="x"*40,
                        allowed_emails="owner@example.com,friend@example.com",
                        admin_email="owner@example.com")
    store = MemoryStore()
    def login(client, email):
        assert client.post("/api/v1/auth/request-code", json={"email":email}).status_code == 202
        r = client.post("/api/v1/auth/verify-code", json={"email":email,"code":sent[-1][1]})
        assert r.status_code == 200
        return r.json()
    def create():
        return create_app(settings, store, lambda email, code: sent.append((email,code)), clock=lambda:now[0])
    with TestClient(create()) as client:
        path = "/api/v1/admin/members"
        assert client.get(path).status_code == 401
        friend = login(client, "friend@example.com")
        assert friend["user"]["is_admin"] is False
        assert client.get(path).status_code == 403
        assert client.post(path, json={"email":"new@example.com"}, headers={"X-CSRF-Token":friend["csrf_token"]}).status_code == 403
        owner = login(client, "owner@example.com")
        assert owner["user"]["is_admin"] is True
        assert client.get(path).status_code == 200
        assert client.post(path, json={"email":"new@example.com"}).status_code == 403
        headers = {"X-CSRF-Token":owner["csrf_token"]}
        assert client.post(path, json={"email":"bad"}, headers=headers).status_code == 422
        for email in ["new@example.com","NEW@example.com"]:
            r = client.post(path, json={"email":email}, headers=headers)
            assert r.status_code == 200
            assert len(r.json()["items"]) == 3
        assert "new@example.com" not in settings.emails
        assert login(client,"new@example.com")["user"]["is_admin"] is False
    now[0] += 61
    with TestClient(create()) as client:
        assert login(client,"new@example.com")["user"]["is_admin"] is False
        before = len(sent)
        assert client.post("/api/v1/auth/request-code", json={"email":"outsider@example.com"}).status_code == 202
        assert len(sent) == before
