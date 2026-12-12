import json
from types import SimpleNamespace

import pytest

from backend.core.model_usage import audit_owner, call_model, observe_model


def test_usage_records_attempts_without_provider_payload(tmp_path):
    path = tmp_path / "private" / "usage.jsonl"
    settings = SimpleNamespace(model_usage_log_path=str(path))

    def respond(**_request):
        return SimpleNamespace(
            status="completed", output_parsed={"content": "private response"},
            usage=SimpleNamespace(input_tokens=7, output_tokens=0,
                                  input_tokens_details=SimpleNamespace(cached_tokens=2)),
        )

    with audit_owner("owner-a"):
        call_model(settings, None, "recall_answer", respond, model="test-model",
                   input="private request", text_format=dict)
        with pytest.raises(TimeoutError):
            with observe_model(settings, "owner-b", "audio_transcription", "test-audio") as usage:
                usage.audio_duration_seconds = 2.75
                raise TimeoutError("private provider error")
    with observe_model(settings, None, "test_unowned", "test-model") as usage:
        usage.response = {"usage": {"seconds": 4}}

    contents = path.read_text(encoding="utf-8")
    first, failure, unowned = [json.loads(line) for line in contents.splitlines()]
    assert "private" not in contents
    assert (first["owner_id"], first["action"], first["model"]) == ("owner-a", "recall_answer", "test-model")
    assert first["timestamp"].endswith("+00:00") and first["elapsed_ms"] >= 0
    assert first["success"] is True and first["usage_known"] is True
    assert (first["input_tokens"], first["output_tokens"], first["cached_input_tokens"]) == (7, 0, 2)
    assert failure["owner_id"] == "owner-b" and failure["success"] is False
    assert failure["usage_known"] is False and failure["input_tokens"] is None
    assert failure["audio_duration_seconds"] == 2.75
    assert unowned["owner_id"] is None and unowned["usage_known"] is True
    assert unowned["audio_duration_seconds"] == 4


def test_unwritable_usage_ledger_does_not_break_provider_call(tmp_path, caplog):
    with observe_model(SimpleNamespace(model_usage_log_path=str(tmp_path)), "owner-a", "test", "test-model"):
        pass
    assert "Model usage metadata could not be written" in caplog.text
    assert "owner-a" not in caplog.text
