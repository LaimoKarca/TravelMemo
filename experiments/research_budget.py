"""Meter isolated text Responses experiments before sending billable requests."""

from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path
from threading import Lock
from uuid import uuid4

from openai import DefaultHttpxClient, OpenAI

INPUT_RATE = Decimal("0.10")
OUTPUT_RATE = Decimal("0.50")
MILLION = Decimal(1_000_000)
# Serialized UTF-8 bytes bound the text tokenization plus a margin for Responses framing.
FRAMING_TOKENS = 4096
TEXT_TYPES = {"message", "input_text", "output_text", "function_call", "function_call_output"}


class ResearchBudgetExceeded(RuntimeError):
    """A request could not be reserved within the authorized budget."""


def _tokens(value) -> bool:
    return type(value) is int and value >= 0


def _text_input(item) -> bool:
    if isinstance(item, str):
        return True
    if isinstance(item, list):
        return all(_text_input(child) for child in item)
    return (
        isinstance(item, dict)
        and item.get("type", "message") in TEXT_TYPES
        and all(_text_input(item[key]) for key in ("content", "output") if key in item)
    )


def _request_limits(request) -> tuple[int, int]:
    if request.method != "POST" or not request.url.path.rstrip("/").endswith("/responses"):
        raise ValueError("The research budget only meters POST /responses")
    raw = request.read()
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise TypeError("Invalid Responses request envelope")
    output = payload.get("max_output_tokens")
    if (
        not _tokens(output)
        or output == 0
        or payload.get("store") is not False
        or not _text_input(payload.get("input"))
        or any(
            payload.get(key)
            for key in (
                "stream",
                "background",
                "previous_response_id",
                "conversation",
                "prompt",
            )
        )
        or payload.get("service_tier") not in (None, "default", "auto")
        or any(tool.get("type") != "function" for tool in payload.get("tools", []))
    ):
        raise ValueError("Research requests require capped text-only, non-stored Responses calls")
    return len(raw) + FRAMING_TOKENS, output


class _MeteredHttpClient(DefaultHttpxClient):
    def __init__(self, ledger: ResearchBudget, **options):
        options["follow_redirects"] = False
        super().__init__(**options)
        self.ledger = ledger

    def send(self, request, **options):
        if options.get("stream"):
            raise ValueError("Streaming cannot be usage-metered by the research budget")
        input_limit, output_limit = _request_limits(request)
        request_id = self.ledger._reserve(input_limit, output_limit)
        try:
            options["follow_redirects"] = False
            response = super().send(request, **options)
        except BaseException:
            self.ledger._finish(request_id, None, None)
            raise
        try:
            contents = response.json()
            usage = contents.get("usage") if isinstance(contents, dict) else None
        except ValueError:
            usage = None
        self.ledger._finish(request_id, response.status_code, usage)
        return response


class ResearchBudget:
    """Share one ledger across all SDK clients for a run, with one writer process."""

    def __init__(
        self,
        journal: Path,
        ceiling_usd: str | Decimal = "10",
        *,
        input_rate: str | Decimal = INPUT_RATE,
        output_rate: str | Decimal = OUTPUT_RATE,
        stop_on_unknown_usage: bool = False,
        max_input_tokens: int | None = None,
        max_requests: int | None = None,
    ):
        self.journal = Path(journal)
        self.ceiling = Decimal(str(ceiling_usd))
        if not self.ceiling.is_finite() or self.ceiling <= 0:
            raise ValueError("The research budget must be positive and finite")
        self.input_rate = Decimal(str(input_rate))
        if not self.input_rate.is_finite() or self.input_rate < INPUT_RATE:
            raise ValueError("The input reservation rate cannot be below the standard rate")
        self.output_rate = Decimal(str(output_rate))
        if not self.output_rate.is_finite() or self.output_rate < OUTPUT_RATE:
            raise ValueError("The output reservation rate cannot be below the standard rate")
        if max_input_tokens is not None and (not _tokens(max_input_tokens) or not max_input_tokens):
            raise ValueError("The input token ceiling must be a positive integer")
        if max_requests is not None and (not _tokens(max_requests) or not max_requests):
            raise ValueError("The request ceiling must be a positive integer")
        self.stop_on_unknown_usage = stop_on_unknown_usage
        self.max_input_tokens = max_input_tokens
        self.max_requests = max_requests
        self._lock = Lock()
        self._pending = {}
        self._spent = Decimal(0)
        self._reserved = Decimal(0)
        self._measured = Decimal(0)
        self._requests = 0
        self._unverified = 0
        self._input_tokens = 0
        self._output_tokens = 0
        self._halt_reason: str | None = None
        if self.journal.exists():
            with self.journal.open(encoding="utf-8") as records:
                for line in records:
                    self._apply(json.loads(line))

    def http_client(self, **options):
        """Build one guarded SDK-compatible HTTP client."""
        return _MeteredHttpClient(self, **options)

    def openai_client(self, *, max_retries: int = 0, transport=None, **options):
        """Build a Responses SDK client without automatic attempts or redirects."""
        if max_retries != 0 or "http_client" in options:
            raise ValueError("Use only the research budget HTTP client with zero SDK retries")
        http_options = {"transport": transport} if transport is not None else {}
        return OpenAI(max_retries=0, http_client=self.http_client(**http_options), **options)

    @property
    def halted(self) -> bool:
        with self._lock:
            return self._halt_reason is not None

    def _append(self, record):
        self.journal.parent.mkdir(parents=True, exist_ok=True)
        with self.journal.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, separators=(",", ":")) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        self._apply(record)

    def _cost(self, input_tokens: int, output_tokens: int) -> Decimal:
        return (self.input_rate * input_tokens + self.output_rate * output_tokens) / MILLION

    def _apply(self, record):
        request_id = record["request_id"]
        if record["event"] == "reserved" and request_id not in self._pending:
            input_limit, output_limit = record["input_limit"], record["output_limit"]
            if not _tokens(input_limit) or not _tokens(output_limit):
                raise ValueError("Invalid token limits in research journal")
            self._pending[request_id] = (input_limit, output_limit)
            self._reserved += self._cost(input_limit, output_limit)
            self._requests += 1
        elif record["event"] == "finished" and request_id in self._pending:
            input_limit, output_limit = self._pending.pop(request_id)
            held = self._cost(input_limit, output_limit)
            self._reserved -= held
            if record["usage"] is None:
                self._spent += held
                self._unverified += 1
                if self.stop_on_unknown_usage and self._halt_reason is None:
                    self._halt_reason = "unverified_provider_usage"
            else:
                input_tokens, output_tokens = record["usage"]
                if not _tokens(input_tokens) or not _tokens(output_tokens):
                    raise ValueError("Invalid usage in research journal")
                actual = self._cost(input_tokens, output_tokens)
                self._spent += actual
                self._measured += actual
                self._input_tokens += input_tokens
                self._output_tokens += output_tokens
                if input_tokens > input_limit or output_tokens > output_limit:
                    self._halt_reason = "usage_exceeded_reservation"
        else:
            raise ValueError("Invalid transition in research usage journal")

    def _reserve(self, input_limit, output_limit):
        with self._lock:
            if self.max_requests is not None and self._requests >= self.max_requests:
                raise ResearchBudgetExceeded("request_ceiling_reached")
            held = self._cost(input_limit, output_limit)
            if self.max_input_tokens is not None and input_limit > self.max_input_tokens:
                raise ResearchBudgetExceeded("input_exceeds_standard_price_window")
            if self._halt_reason is None and self._spent + self._reserved + held > self.ceiling:
                self._halt_reason = "reservation_exceeds_ceiling"
            if self._halt_reason is not None:
                raise ResearchBudgetExceeded(self._halt_reason)
            request_id = uuid4().hex
            self._append(
                {
                    "event": "reserved",
                    "request_id": request_id,
                    "input_limit": input_limit,
                    "output_limit": output_limit,
                }
            )
            return request_id

    def _finish(self, request_id, status, usage):
        values = (
            [usage.get(key) for key in ("input_tokens", "output_tokens")]
            if isinstance(usage, dict)
            else []
        )
        with self._lock:
            self._append(
                {
                    "event": "finished",
                    "request_id": request_id,
                    "http_status": status,
                    "usage": values if len(values) == 2 and all(map(_tokens, values)) else None,
                }
            )

    def summary(self) -> dict:
        with self._lock:
            return {
                "ceiling_usd": str(self.ceiling),
                "committed_usd": str(self._spent + self._reserved),
                "measured_usd": str(self._measured),
                "pending_usd": str(self._reserved),
                "requests": self._requests,
                "requests_without_verified_usage": self._unverified + len(self._pending),
                "input_tokens": self._input_tokens,
                "output_tokens": self._output_tokens,
                "halt_reason": self._halt_reason,
            }
