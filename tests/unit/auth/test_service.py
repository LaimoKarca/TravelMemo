import asyncio

import pytest
from fastapi import BackgroundTasks

from backend.auth.service import AuthService
from backend.auth.store import MemoryStore
from backend.core.config import Settings


EMAIL = "friend@example.com"


@pytest.fixture
def auth():
    settings = Settings(_env_file=None, session_secret="x" * 40, allowed_emails=EMAIL)
    now = [1000.0]
    sent = []
    service = AuthService(settings, MemoryStore(), lambda _, code: sent.append(code), lambda: now[0])
    return service, now, sent


@pytest.mark.parametrize("reason", ["expired", "revoked", "superseded"])
def test_background_delivery_rechecks_eligibility(auth, reason):
    service, now, sent = auth
    first = BackgroundTasks()
    service.request_code(EMAIL, "local", background=first)
    assert not sent
    if reason == "expired":
        now[0] += service.settings.otp_seconds
    elif reason == "revoked":
        service.settings.allowed_emails = ""
    else:
        now[0] += service.settings.resend_seconds
        service.request_code(EMAIL, "local", background=BackgroundTasks())
    asyncio.run(first())
    assert not sent


def test_late_delivery_failure_preserves_newer_code(auth, caplog):
    service, now, sent = auth
    first, second = BackgroundTasks(), BackgroundTasks()
    sender = service.sender

    def delayed_failure(email, code):
        now[0] += service.settings.resend_seconds
        service.request_code(email, "local", background=second)
        raise OSError(f"private delivery details {email} {code}")

    service.sender = delayed_failure
    service.request_code(EMAIL, "local", background=first)
    asyncio.run(first())
    assert "OSError" in caplog.text
    assert "private delivery details" not in caplog.text and EMAIL not in caplog.text
    service.sender = sender
    asyncio.run(second())
    assert len(sent) == 1
    _, user, _ = service.verify(EMAIL, sent[0], "local")
    assert user["email"] == EMAIL
