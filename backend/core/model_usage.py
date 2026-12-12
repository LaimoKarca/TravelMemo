"""Private append-only model usage metadata. Provider content is never written."""

import json
import logging
import math
import os
import time
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
_owner = ContextVar[str | None]("model_usage_owner", default=None)


@contextmanager
def audit_owner(owner_id: str):
    token = _owner.set(owner_id)
    try:
        yield
    finally:
        _owner.reset(token)


@dataclass
class ModelObservation:
    response: Any = None
    audio_duration_seconds: float | None = None
    success: bool = True


def _field(source: Any, name: str):
    return source.get(name) if isinstance(source, Mapping) else getattr(source, name, None)


def _count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _duration(value: Any) -> float | None:
    return float(value) if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None


def _append(path: str, entry: dict) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    payload = (json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    handle = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0), 0o600)
    try:
        if os.write(handle, payload) != len(payload):
            raise OSError("incomplete usage write")
    finally:
        os.close(handle)


@contextmanager
def observe_model(settings, owner_id: str | None, action: str, model: str):
    """Observe a single provider attempt, including failures with unknown usage."""
    path = getattr(settings, "model_usage_log_path", "")
    observation = ModelObservation()
    if not path:
        yield observation
        return

    started = time.perf_counter()
    timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    try:
        yield observation
    except BaseException:
        observation.success = False
        raise
    finally:
        usage = _field(observation.response, "usage")
        input_tokens = _count(_field(usage, "input_tokens"))
        output_tokens = _count(_field(usage, "output_tokens"))
        provider_audio_seconds = _duration(_field(usage, "seconds"))
        audio_seconds = _duration(observation.audio_duration_seconds)
        if audio_seconds is None:
            audio_seconds = provider_audio_seconds
        entry = {
            "timestamp": timestamp,
            "owner_id": owner_id if owner_id is not None else _owner.get(),
            "action": action,
            "model": model,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            "success": observation.success,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cached_input_tokens": _count(_field(_field(usage, "input_tokens_details"), "cached_tokens")),
            "audio_duration_seconds": audio_seconds,
            "usage_known": (input_tokens is not None and output_tokens is not None)
            or provider_audio_seconds is not None,
        }
        try:
            _append(path, entry)
        except OSError as exc:
            logger.warning("Model usage metadata could not be written: %s", type(exc).__name__)


def call_model(settings, owner_id: str | None, action: str, request, *, model: str, **kwargs):
    with observe_model(settings, owner_id, action, model) as observation:
        response = request(model=model, **kwargs)
        observation.response = response
        status = getattr(response, "status", None)
        observation.success = not (
            isinstance(status, str) and status != "completed"
            or "text_format" in kwargs and getattr(response, "output_parsed", None) is None
            or bool(getattr(response, "refusal", None))
        )
        return response
