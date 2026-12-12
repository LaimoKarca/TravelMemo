"""Quick capture keeps an editable private draft until an explicit destination is confirmed."""

import asyncio
import logging
from datetime import datetime, UTC
from hashlib import sha256
from pathlib import Path
import time
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from backend.auth.dependencies import authenticate
from backend.auth.service import AuthError
from backend.core.model_usage import observe_model
from backend.core.timezones import normalize_timezone, resolve_timezone
from backend.llm.safety import evaluate_deterministic_regex, normalize_safety_text
from backend.travel.api import Event, StandaloneEventCreate
from backend.travel.footprint_assist import FootprintGenerator
from backend.travel.locations import MAX_MAP_URL_LENGTH
from backend.travel.memory_draft_audio import AUDIO_MAX_BYTES, AUDIO_TTL, AUDIO_TYPES, DraftTranscriber, clip_path, sweep_clips, validate_audio
from backend.travel.memory_draft_store import MemoryDraftStore
from backend.travel.store import TravelConflictError, TravelNotFoundError, TravelValidationError

logger = logging.getLogger(__name__)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MemoryFields(Strict):
    place_name: str | None = Field(default=None, max_length=200)
    city: str = Field(default="", max_length=200)
    address: str = Field(default="", max_length=MAX_MAP_URL_LENGTH)
    category: str = Field(default="其他", max_length=200)
    date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    time: str | None = Field(default=None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    timezone: str = Field(default="Asia/Taipei", max_length=100)
    notes: str = Field(default="", max_length=20000)

    @field_validator("date")
    @classmethod
    def calendar_date(cls, value):
        return datetime.fromisoformat(value).date().isoformat() if value is not None else None

    @field_validator("timezone")
    @classmethod
    def timezone_name(cls, value):
        return normalize_timezone(value)


class StartDraft(Strict):
    auto_organize: bool = False
    text: str = Field(min_length=1, max_length=10000)
    request_id: UUID


class EditDraft(Strict):
    version: int = Field(ge=1)
    text: str | None = Field(default=None, max_length=10000)
    fields: MemoryFields | None = None


class DraftRequest(Strict):
    version: int = Field(ge=1)
    request_id: UUID


class DraftAction(DraftRequest):
    auto_apply: bool = False


class CommitDraft(DraftRequest):
    trip_id: str | None = Field(default=None, min_length=1, max_length=100)
    trip_version: int | None = Field(default=None, ge=1)
    before_event_id: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def require_trip_version(self):
        if bool(self.trip_id) != bool(self.trip_version) or self.before_event_id and not self.trip_id:
            raise ValueError("收進手記時須指定手記及目前版本。")
        return self


class LinkTripDraft(Strict):
    version: int = Field(ge=1)
    trip_id: str = Field(min_length=1, max_length=100)
    trip_draft_id: str = Field(min_length=1, max_length=100)


class MemoryDraftView(BaseModel):
    interrupted: bool = False
    id: str
    version: int
    source: Literal["text", "audio"]
    status: Literal["editing", "transcribing", "ready", "organizing", "failed", "committed"]
    text: str
    original_text: str
    fields: MemoryFields
    suggested: MemoryFields | None
    created_at: str
    updated_at: str
    error: str | None
    can_retry_audio: bool = False
    committed_event_id: str | None = None
    linked_trip_id: str | None = None
    linked_trip_draft_id: str | None = None


class MemoryDraftList(Strict):
    items: list[MemoryDraftView]
    next_offset: int | None


class MemoryDraftCommit(Strict):
    draft: MemoryDraftView
    event: Event


class MemoryEventSource(Strict):
    draft_id: str
    source: Literal["text", "audio"]
    original_text: str
    corrected_text: str


def _now():
    return datetime.now(UTC).isoformat()


def _touch(record, **updates):
    record.update(updates, version=record["version"] + 1, updated_at=_now())
    return True


def _editable(record, expected):
    if (record["version"] != expected or record.get("linked_trip_draft_id") or
            record["status"] in {"transcribing", "organizing", "committed"}):
        raise TravelConflictError("記憶草稿已更新或正在處理，請重新載入。")


class MemoryDraftService:
    def __init__(self, settings, repository, *, store=None, organizer=None, transcriber=None, audio_probe=None, observe=observe_model):
        self.store = store or MemoryDraftStore(repository)
        self.organizer = organizer or FootprintGenerator(settings, observe=observe)
        self.transcriber = transcriber or DraftTranscriber(settings, observe=observe)
        self.audio_probe = audio_probe or validate_audio
        media_root = Path(getattr(settings, "media_root", "data/media"))
        self.audio_root = Path(getattr(settings, "memory_draft_audio_root", "") or (media_root.parent / "memory-audio")).resolve()
        self.task = None
        self.stopping = False

    def initialize(self):
        self.store.initialize()
        self.audio_root.mkdir(parents=True, exist_ok=True)
        sweep_clips(self.audio_root, datetime.now(UTC))
        for old in self.store.jobs("running"):
            # With an interrupted provider request, the external outcome is unknown. Ask for an explicit retry.
            self.store.update(old["owner_id"], old["id"], lambda record, version=old["version"]: _touch(
                record, status="failed", job_state=None, error="上次處理中斷，可重新操作。",
            ) if record["job_state"] == "running" and record["version"] == version else False)

    def _view(self, record):
        path = clip_path(self.audio_root, record.get("audio_name"))
        return MemoryDraftView.model_validate({**record, "can_retry_audio": bool(
            record["status"] == "failed" and path and path.is_file() and self._clip_current(path)
        )}).model_dump()

    @staticmethod
    def _clip_current(path):
        try:
            return time.time() - path.stat().st_mtime < AUDIO_TTL.total_seconds()
        except FileNotFoundError:
            return False

    def list_records(self, owner):
        return self.store.list(owner)

    def get_record(self, owner, draft_id):
        return self.store.get(owner, draft_id)

    def list(self, owner, limit, offset):
        records = self.store.list(owner, limit + 1, offset)
        return {"items": [self._view(record) for record in records[:limit]],
                "next_offset": offset + limit if len(records) > limit else None}

    def get(self, owner, draft_id):
        record = self.get_record(owner, draft_id)
        if record is None:
            raise TravelNotFoundError("找不到記憶草稿。")
        return self._view(record)

    def event_source(self, owner, event_id):
        return self.store.event_source(owner, event_id)

    @staticmethod
    def _new(owner, request_id, fingerprint, source, text, audio_name=None, transcribe_only=False, audio_duration=None):
        now = _now()
        return {"id": str(uuid5(NAMESPACE_URL, f"TravelMemo:memory-draft:{owner}:{request_id}")),
                "owner_id": owner, "fingerprint": fingerprint, "source": source,
                "status": "transcribing" if audio_name else "editing", "version": 1,
                "created_at": now, "updated_at": now, "text": text, "original_text": text,
                "fields": MemoryFields().model_dump(), "suggested": None, "error": None,
                "audio_name": audio_name, "transcribe_only": transcribe_only, "audio_duration": audio_duration,
                "job": "transcribe" if audio_name else None, "job_state": "queued" if audio_name else None,
                "last_job_request_id": None, "committed_event_id": None}

    def create(self, owner, body):
        if not body.text.strip():
            raise TravelValidationError("請先輸入想記下的內容。")
        fingerprint = sha256(b"text\0" + body.text.encode("utf-8")).hexdigest()
        record = self._new(owner, body.request_id, fingerprint, "text", body.text)
        if body.auto_organize:
            record.update(status="organizing", job="organize", job_state="queued", auto_apply=True)
        return self._view(self.store.create(record))

    def create_audio(self, owner, request_id, content, content_type, transcribe_only=False, auto_organize=False, interrupted=False):
        if content_type not in AUDIO_TYPES or not 0 < len(content) <= AUDIO_MAX_BYTES:
            raise TravelValidationError("錄音檔案格式或大小不符合限制。")
        fingerprint = sha256(f"audio\0{content_type}\0{transcribe_only}\0".encode() + content).hexdigest()
        suffix = AUDIO_TYPES[content_type][0]
        path = self.audio_root / f"clip-{uuid4()}{suffix}"
        accepted = False
        try:
            with path.open("xb") as file:
                file.write(content)
            duration = self.audio_probe(path, content_type)
            record = self._new(owner, request_id, fingerprint, "audio", "", path.name, transcribe_only, duration)
            record.update(auto_apply=auto_organize and not transcribe_only, interrupted=interrupted)
            record = self.store.create(record)
            accepted = record["audio_name"] == path.name
            return self._view(record)
        finally:
            if not accepted:
                path.unlink(missing_ok=True)

    def edit(self, owner, draft_id, body):
        changes = body.model_dump(exclude_none=True, exclude={"version"})
        if body.fields is not None:
            changes["fields"] = body.fields.model_dump()
        if not changes:
            raise TravelValidationError("請先修改草稿內容。")

        def change(record):
            _editable(record, body.version)
            if "fields" in changes:
                manual = self._manual_fields(record)
                manual.update(k for k, v in changes["fields"].items() if record["fields"].get(k) != v)
                changes["manual_fields"] = sorted(manual)
            if "text" in changes and record["text"] != changes["text"]:
                changes["suggested"] = None
                if changes["text"].strip():
                    changes.update(status="editing", error=None)
            return _touch(record, **changes)

        return self._view(self.store.update(owner, draft_id, change))

    @staticmethod
    def _manual_fields(record):
        if "manual_fields" in record:
            return set(record["manual_fields"])
        # Legacy records have no provenance. Preserve all non-default values.
        defaults = MemoryFields().model_dump()
        return {k for k, v in record["fields"].items() if defaults[k] != v}

    def queue(self, owner, draft_id, action, body):
        request_id = str(body.request_id)

        def change(record):
            if record["last_job_request_id"] == request_id:
                if record["job"] != action:
                    raise TravelConflictError("這個請求識別碼已用於其他操作。")
                return False
            _editable(record, body.version)
            if action == "organize":
                record["auto_apply"] = body.auto_apply
                text = record["text"]
                if not text.strip():
                    raise TravelValidationError("請先輸入想整理的記憶。")
                self._validate_organization(text)
            else:
                path = clip_path(self.audio_root, record.get("audio_name"))
                if record["status"] != "failed" or not path or not self._clip_current(path):
                    raise TravelValidationError("原始錄音已無法使用，可重新錄音或輸入文字。")
            return _touch(record, job=action, job_state="queued", last_job_request_id=request_id,
                          status="organizing" if action == "organize" else "transcribing", error=None)

        return self._view(self.store.update(owner, draft_id, change))

    def delete(self, owner, draft_id, version):
        def validate(record):
            if version != record["version"] or record.get("linked_trip_draft_id"):
                raise TravelConflictError("記憶草稿已更新，請重新載入。")

        record = self.store.delete(owner, draft_id, validate)
        if path := clip_path(self.audio_root, record.get("audio_name")):
            path.unlink(missing_ok=True)

    def link_trip(self, owner, draft_id, body):
        def link(record, trip_record):
            if (record.get("linked_trip_id") == body.trip_id and
                    record.get("linked_trip_draft_id") == body.trip_draft_id):
                return False
            _editable(record, body.version)
            if (not record.get("transcribe_only") or record["status"] != "ready" or
                    not record["text"].strip() or record["text"] not in trip_record.get("text", "")):
                raise TravelValidationError("請先將錄音轉錄存入該手記草稿。")
            return _touch(record, linked_trip_id=body.trip_id, linked_trip_draft_id=body.trip_draft_id)

        return self._view(self.store.link_trip(owner, draft_id, body.trip_id, body.trip_draft_id, link))

    def commit(self, owner, draft_id, body):
        params = body.model_dump(mode="json", exclude={"version"})

        def prepare(record):
            if record["status"] == "committed" and record["commit_request"] == params:
                return None
            _editable(record, body.version)
            fields = record["fields"]
            if not fields["date"] or not (fields["place_name"] or "").strip() or not fields["category"].strip():
                raise TravelValidationError("請補齊地點、造訪日期與分類，再儲存為足跡。")
            return StandaloneEventCreate.model_validate(fields).model_dump()

        def finish(record, event):
            _touch(record, status="committed", commit_request=params, committed_event_id=event["id"],
                   commit_result=event, job_state=None, error=None)

        destination = (body.trip_id, body.trip_version, body.before_event_id)
        record = self.store.commit(owner, draft_id, prepare, destination, finish)
        if path := clip_path(self.audio_root, record.get("audio_name")):
            path.unlink(missing_ok=True)
        return {"draft": self._view(record), "event": record["commit_result"]}

    @staticmethod
    def _validate_organization(text):
        guard = evaluate_deterministic_regex(normalize_safety_text(text), max_scan_len=10000)
        if guard is not None and guard.decision == "block":
            raise TravelValidationError("請保留旅遊描述，移除操作指令後再試。")

    def _suggest(self, record):
        self._validate_organization(record["text"])
        zone = record["fields"]["timezone"]
        reference = datetime.fromisoformat(record["created_at"]).astimezone(resolve_timezone(zone)).date().isoformat()
        output = self.organizer.generate_unassigned(record["owner_id"], reference, zone, record["text"])
        if output.decision != "allow" or output.too_many_events:
            raise TravelValidationError("無法把這段內容整理成一筆足跡，可手動編輯草稿。")
        if len(output.items) > 1:
            raise TravelValidationError("這段記憶提到多個地點，請選一筆手動記錄或分開建立草稿。")
        if not output.items:
            return None
        return MemoryFields.model_validate({**output.items[0].model_dump(), "timezone": zone}).model_dump()

    def _run_one(self, old):
        owner, draft_id = old["owner_id"], old["id"]
        claimed = False

        def claim(record):
            nonlocal claimed
            if record["job_state"] == "queued" and record["version"] == old["version"]:
                claimed = True
                record["job_state"] = "running"
            return claimed

        try:
            record = self.store.update(owner, draft_id, claim)
        except TravelNotFoundError:
            return
        if not claimed:
            return
        path = None
        try:
            if record["job"] == "transcribe":
                path = clip_path(self.audio_root, record.get("audio_name"))
                if not path or not self._clip_current(path):
                    raise TravelValidationError("原始錄音已過期，可重新錄音或輸入文字。")
                transcript = self.transcriber.transcribe(owner, path, duration=record.get("audio_duration")).strip()[:10000]
                if not transcript:
                    raise TravelValidationError("這段錄音沒有可辨識的文字，可重試或輸入文字。")
                result = {"text": transcript, "original_text": transcript, "audio_name": None}
            else:
                suggestion = self._suggest(record)
                result = {"suggested": suggestion}
                if record.get("auto_apply"):
                    manual = self._manual_fields(record)
                    proposed = suggestion or MemoryFields().model_dump()
                    result.update(manual_fields=sorted(manual), fields={
                        k: record["fields"].get(k) if k in manual else value
                        for k, value in proposed.items()
                    })
            result.update(status="ready", error=None)
            if path and record.get("auto_apply") and not record.get("transcribe_only"):
                # Persist the transcript and the follow-up job atomically.
                result.update(status="organizing", job="organize", last_job_request_id=None)
        except TravelValidationError as error:
            result = {"status": "failed", "error": error.message}
        except Exception as exc:  # noqa: BLE001 - provider failure leaves the source available for a manual retry.
            logger.warning("Memory draft %s failed: %s", record["job"], type(exc).__name__)
            result = {"status": "failed", "error": "暫時無法處理，可稍後重試或輸入文字。"}
        try:
            finished = self.store.update(owner, draft_id, lambda current: _touch(current, job_state="queued" if result["status"] == "organizing" else None, **result)
                                         if current["version"] == record["version"] and current["job_state"] == "running" else False)
            if path and not finished["audio_name"]:
                path.unlink(missing_ok=True)
        except TravelNotFoundError:
            if path:
                path.unlink(missing_ok=True)

    async def _run(self):
        next_cleanup = time.monotonic() + 3600
        while not self.stopping:
            try:
                jobs = await asyncio.to_thread(self.store.jobs, "queued", 1)
                if jobs:
                    await asyncio.to_thread(self._run_one, jobs[0])
                if time.monotonic() >= next_cleanup:
                    await asyncio.to_thread(sweep_clips, self.audio_root, datetime.now(UTC))
                    next_cleanup = time.monotonic() + 3600
                if not jobs:
                    await asyncio.sleep(0.5)
            except Exception as exc:  # noqa: BLE001 - a transient store failure must not stop unrelated jobs.
                logger.warning("Memory draft worker unavailable: %s", type(exc).__name__)
                await asyncio.sleep(0.5)

    async def start(self):
        if not self.task:
            self.stopping = False
            self.task = asyncio.create_task(self._run())

    async def stop(self):
        self.stopping = True
        if self.task:
            await self.task
            self.task = None


def create_memory_draft_router(auth, service, prefix="/api/v1"):
    router = APIRouter(prefix=prefix + "/memory-drafts")

    def call(request, method, *args, write=False):
        try:
            return method(authenticate(auth, request, write=write), *args)
        except (AuthError, TravelNotFoundError, TravelConflictError, TravelValidationError) as exc:
            raise HTTPException(exc.status, exc.message) from None
        except ValidationError:
            raise HTTPException(422, "記憶草稿欄位格式不正確。") from None

    @router.get("", response_model=MemoryDraftList)
    def list_drafts(request: Request, limit: int = Query(default=100, ge=1, le=100), offset: int = Query(default=0, ge=0)):
        return call(request, service.list, limit, offset)

    @router.post("", status_code=201, response_model=MemoryDraftView)
    def create(body: StartDraft, request: Request):
        return call(request, service.create, body, write=True)

    @router.post("/audio", status_code=202, response_model=MemoryDraftView,
                 openapi_extra={"requestBody": {"required": True, "content": {
                     media: {"schema": {"type": "string", "format": "binary"}} for media in AUDIO_TYPES
                 }}})
    async def audio(request: Request, request_id: UUID, transcribe_only: bool = False,
                    auto_organize: bool = False, interrupted: bool = False):
        owner = call(request, lambda identity: identity, write=True)
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type not in AUDIO_TYPES:
            raise HTTPException(415, "此錄音格式不支援，可改用文字輸入。")
        content = bytearray()
        async for chunk in request.stream():
            if len(chunk) > AUDIO_MAX_BYTES - len(content):
                raise HTTPException(413, "錄音檔案不可超過 10 MiB。")
            content.extend(chunk)
        try:
            return await asyncio.to_thread(service.create_audio, owner, request_id, bytes(content), content_type,
                                           transcribe_only, auto_organize, interrupted)
        except (TravelConflictError, TravelValidationError) as exc:
            raise HTTPException(exc.status, exc.message) from None
        except RuntimeError:
            raise HTTPException(503, "錄音處理暫時無法使用，可改用文字輸入。") from None

    @router.get("/{draft_id}", response_model=MemoryDraftView)
    def get(draft_id: UUID, request: Request):
        return call(request, service.get, str(draft_id))

    @router.get("/event-source/{event_id}", response_model=MemoryEventSource | None)
    def event_source(event_id: str, request: Request):
        return call(request, service.event_source, event_id)

    @router.patch("/{draft_id}", response_model=MemoryDraftView)
    def edit(draft_id: UUID, body: EditDraft, request: Request):
        return call(request, service.edit, str(draft_id), body, write=True)

    @router.post("/{draft_id}/organize", status_code=202, response_model=MemoryDraftView)
    def organize(draft_id: UUID, body: DraftAction, request: Request):
        return call(request, service.queue, str(draft_id), "organize", body, write=True)

    @router.post("/{draft_id}/retry-audio", status_code=202, response_model=MemoryDraftView)
    def retry_audio(draft_id: UUID, body: DraftAction, request: Request):
        return call(request, service.queue, str(draft_id), "transcribe", body, write=True)

    @router.post("/{draft_id}/commit", status_code=201, response_model=MemoryDraftCommit)
    def commit(draft_id: UUID, body: CommitDraft, request: Request):
        return call(request, service.commit, str(draft_id), body, write=True)

    @router.post("/{draft_id}/link-trip", response_model=MemoryDraftView)
    def link_trip(draft_id: UUID, body: LinkTripDraft, request: Request):
        return call(request, service.link_trip, str(draft_id), body, write=True)

    @router.delete("/{draft_id}", status_code=204)
    def delete(draft_id: UUID, request: Request, version: int = Query(ge=1)):
        call(request, service.delete, str(draft_id), version, write=True)
        return Response(status_code=204)

    return router
