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


def test_revoking_invite_blocks_old_code_and_cookie_after_reinviting():
    now = [1000.0]
    sent = []
    settings = Settings(_env_file=None, session_secret="x" * 40,
                        allowed_emails="owner@example.com,friend@example.com",
                        admin_email="owner@example.com")
    app = create_app(settings, MemoryStore(), lambda email, code: sent.append((email, code)),
                     clock=lambda: now[0])
    member = {"email": "member@example.com"}
    path = "/api/v1/admin/members"

    def request_code(client, body):
        assert client.post("/api/v1/auth/request-code", json=body).status_code == 202
        assert sent[-1][0] == body["email"]
        return sent[-1][1]

    def verify(client, body, code):
        return client.post("/api/v1/auth/verify-code", json={**body, "code": code})

    with TestClient(app) as admin:
        owner = {"email": "owner@example.com"}
        session = verify(admin, owner, request_code(admin, owner))
        assert session.status_code == 200
        headers = {"X-CSRF-Token": session.json()["csrf_token"]}
        assert admin.post(path, json=member, headers=headers).status_code == 200
        visitor = TestClient(app)
        first = verify(visitor, member, request_code(visitor, member))
        assert first.status_code == 200
        assert visitor.get("/api/v1/auth/me").status_code == 200
        assert visitor.request("DELETE", path, json=member, headers={
            "X-CSRF-Token": first.json()["csrf_token"]}).status_code == 403
        now[0] += 61
        stale_code = request_code(visitor, member)
        assert admin.request("DELETE", path, json=member).status_code == 403
        assert admin.request("DELETE", path, json=owner, headers=headers).status_code == 409
        assert admin.request("DELETE", path, json={"email": "friend@example.com"},
                             headers=headers).status_code == 409
        removed = admin.request("DELETE", path, json=member, headers=headers)
        assert removed.status_code == 200
        assert member["email"] not in {item["email"] for item in removed.json()["items"]}
        assert visitor.get("/api/v1/auth/me").status_code == 401
        assert admin.request("DELETE", path, json=member, headers=headers).status_code == 200
        assert admin.post(path, json=member, headers=headers).status_code == 200
        assert visitor.get("/api/v1/auth/me").status_code == 401
        assert verify(visitor, member, stale_code).status_code == 401
        now[0] += 61
        renewed = verify(visitor, member, request_code(visitor, member))
        assert renewed.status_code == 200
        assert renewed.json()["user"]["id"] == first.json()["user"]["id"]
