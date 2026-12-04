from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.auth.service import AuthService
from backend.conversation.service import ConversationService, create_conversation_router
from backend.conversation.store import MemoryConversationStore
from backend.llm.client import MockLLM
from backend.auth.store import MemoryStore


class FakeSearchService:
    def __init__(self, events=None):
        self.events = events or {}

    def search(
        self,
        owner_id: str,
        query: str,
        limit: int = 10,
        anchor_id: str | None = None,
    ):
        items = []
        for ev in self.events.values():
            if ev.get("owner_id") == owner_id:
                items.append({"event": ev, "score": 1.0, "reasons": ["命中"]})
        return {"items": items, "clarification": None}

    def get_event(self, owner_id: str, event_id: str):
        ev = self.events.get(event_id)
        if ev and ev.get("owner_id") == owner_id:
            return ev
        return None


def create_test_api():
    settings = SimpleNamespace(
        session_secret="test-secret-at-least-32-chars-long!",
        session_days=7,
        allowed_emails="alice@example.com,bob@example.com",
        emails={"alice@example.com", "bob@example.com"},
        ip_hourly_limit=100,
        email_hourly_limit=100,
        resend_seconds=1,
        otp_attempts=5,
        cookie_secure=False,
        openai_model="gpt-6-luna",
        openai_api_key="test-key",
    )
    auth_store = MemoryStore()
    auth_service = AuthService(settings, auth_store, lambda e, c: None)

    events = {
        "evt-tokyo": {
            "id": "evt-tokyo",
            "owner_id": "alice-id",
            "trip_id": "trip-1",
            "place_name": "東京晴空塔",
            "date": "2026-11-01",
            "version": 1,
            "category": "景點",
            "notes": "展望台門票已預約",
        }
    }
    search_service = FakeSearchService(events=events)
    conv_store = MemoryConversationStore()
    llm = MockLLM(
        default_status="answered",
        default_content="您在11月1日造訪了東京晴空塔。",
        default_cited_event_ids=["evt-tokyo"],
        input_tokens=20,
        output_tokens=30,
    )
    conv_service = ConversationService(
        settings, search_service, store=conv_store, llm=llm
    )

    app = FastAPI()
    router = create_conversation_router(auth_service, conv_service)
    app.include_router(router)

    return app, auth_service, conv_service, events


def login_user(client: TestClient, auth_service: AuthService, email: str, user_id: str):
    import secrets

    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    with auth_service.store.atomic() as tx:
        tx.user(user_id, email)
        tx.put(
            "session:" + auth_service.digest(token),
            {
                "user": {"id": user_id, "email": email},
                "csrf_token": csrf,
                "expires_at": auth_service.clock() + 86400 * 7,
            },
        )
    client.cookies.set("travelmemo_session", token)
    return csrf
