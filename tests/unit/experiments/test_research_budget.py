import json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from importlib import import_module
from threading import Event

import pytest
from openai import APIConnectionError, DefaultHttpxClient, InternalServerError

from experiments.common.research_budget import ResearchBudget, ResearchBudgetExceeded

http = import_module(DefaultHttpxClient.__mro__[1].__module__.split(".")[0])


def request(ledger, handler, **payload):
    with ledger.openai_client(
        api_key="test-only",
        base_url="https://example.test/v1/",
        transport=http.MockTransport(handler),
    ) as client:
        return client.responses.create(
            model="test-model",
            input="private draft text",
            store=False,
            max_output_tokens=512,
            **payload,
        )


def provider_response(input_tokens=100, output_tokens=20):
    return http.Response(
        200,
        json={
            "id": "resp_test",
            "object": "response",
            "status": "completed",
            "output": [],
            "usage": {
                "input_tokens": input_tokens,
                "input_tokens_details": {"cached_tokens": input_tokens},
                "output_tokens": output_tokens,
                "output_tokens_details": {"reasoning_tokens": output_tokens},
                "total_tokens": input_tokens + output_tokens,
            },
        },
    )


def guard_error(exception_type, ledger, **payload):
    with pytest.raises((exception_type, APIConnectionError)) as caught:
        request(ledger, lambda _: pytest.fail("request must be blocked before send"), **payload)
    error = caught.value
    assert isinstance(
        error.__cause__ if isinstance(error, APIConnectionError) else error, exception_type
    )


def test_sdk_usage_is_measured_and_recovered_without_request_content(tmp_path):
    journal = tmp_path / "usage.jsonl"
    ledger = ResearchBudget(journal)
    request(ledger, lambda req: provider_response())
    measured = ledger.summary()
    assert Decimal(measured["measured_usd"]) == Decimal("0.00002")
    assert measured["requests_without_verified_usage"] == 0
    assert measured["input_tokens"] == 100
    assert measured["output_tokens"] == 20
    assert ResearchBudget(journal).summary() == measured
    assert "private draft text" not in journal.read_text()
    assert "test-only" not in journal.read_text()


def test_http_failure_is_reserved_and_does_not_retry(tmp_path):
    ledger = ResearchBudget(tmp_path / "usage.jsonl")
    calls = []

    def send(req):
        calls.append(req)
        return http.Response(503, json={"error": {"message": "provider unavailable"}})

    with pytest.raises(InternalServerError):
        request(ledger, send)
    assert len(calls) == 1
    measured = ledger.summary()
    assert measured["requests"] == measured["requests_without_verified_usage"] == 1
    assert Decimal(measured["measured_usd"]) == 0
    assert Decimal(measured["committed_usd"]) > 0
    records = [json.loads(line) for line in ledger.journal.read_text().splitlines()]
    assert records[-1]["http_status"] == 503


def test_usage_missing_on_success_retains_reservation(tmp_path):
    journal = tmp_path / "usage.jsonl"
    ledger = ResearchBudget(journal)
    response = provider_response().json()
    response.pop("usage")
    request(ledger, lambda req: http.Response(200, json=response))
    assert ResearchBudget(journal).summary()["requests_without_verified_usage"] == 1
    assert Decimal(ledger.summary()["committed_usd"]) > 0
    assert Decimal(ledger.summary()["measured_usd"]) == 0


def test_formal_budget_counts_conservative_input_and_stops_on_unknown_usage(tmp_path):
    journal = tmp_path / "formal.jsonl"
    options = {"ceiling_usd": "1", "input_rate": "0.125", "stop_on_unknown_usage": True}
    ledger = ResearchBudget(journal, **options)
    request(ledger, lambda req: provider_response())
    assert Decimal(ledger.summary()["measured_usd"]) == Decimal("0.0000225")

    response = provider_response().json()
    response.pop("usage")
    request(ledger, lambda req: http.Response(200, json=response))
    restored = ResearchBudget(journal, **options)
    assert restored.summary()["halt_reason"] == "unverified_provider_usage"
    guard_error(ResearchBudgetExceeded, restored)


def test_concurrent_request_cannot_spend_same_reservation(tmp_path):
    ledger = ResearchBudget(tmp_path / "usage.jsonl", ceiling_usd="0.0009")
    started, release = Event(), Event()

    def send(req):
        started.set()
        assert release.wait(5)
        return provider_response()

    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(request, ledger, send)
        try:
            assert started.wait(5)
            guard_error(ResearchBudgetExceeded, ledger)
            assert ledger.summary()["halt_reason"] == "reservation_exceeds_ceiling"
        finally:
            release.set()
        first.result(timeout=5)
    assert ledger.summary()["requests"] == 1


def test_over_reservation_provider_usage_halts_future_requests_and_survives_resume(tmp_path):
    journal = tmp_path / "usage.jsonl"
    ledger = ResearchBudget(journal)
    request(ledger, lambda req: provider_response(output_tokens=600))
    assert ledger.halted
    restored = ResearchBudget(journal)
    assert restored.halted
    assert restored.summary()["halt_reason"] == "usage_exceeded_reservation"
    guard_error(ResearchBudgetExceeded, restored)


def test_hidden_context_and_non_text_tool_rejected_before_network(tmp_path):
    ledger = ResearchBudget(tmp_path / "usage.jsonl")
    for payload in ({"previous_response_id": "resp_old"}, {"tools": [{"type": "web_search"}]}):
        guard_error(ValueError, ledger, **payload)
    assert ledger.summary()["requests"] == 0
