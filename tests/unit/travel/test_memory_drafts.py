from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.travel.footprint_assist import GeneratedItem, GenerationOutput
from backend.travel.footprint_store import FootprintStore
from backend.travel.memory_draft_audio import validate_audio
from backend.travel.memory_drafts import CommitDraft, DraftAction, EditDraft, LinkTripDraft, MemoryDraftService, MemoryFields, StartDraft
from backend.travel.store import MemoryTravelRepository, TravelConflictError, TravelNotFoundError, TravelValidationError


class FixedOrganizer:
    def generate_unassigned(self, owner, reference, timezone, text):
        assert timezone == "Asia/Taipei"
        return GenerationOutput(decision="allow", too_many_events=False, items=[GeneratedItem(
            place_name="市集", date=reference, time=None, city="", address="", category="景點", notes=text,
        )])


class FixedTranscriber:
    calls = 0

    def transcribe(self, owner, path, *, duration=None):
        self.calls += 1
        assert duration == 2.0
        assert Path(path).read_bytes() == b"audio fixture"
        if self.calls == 1:
            raise RuntimeError("retryable stub failure")
        return "我去逛了市集"


@pytest.fixture
def setup(tmp_path):
    repo = MemoryTravelRepository()
    settings = SimpleNamespace(media_root=str(tmp_path / "photos"), memory_draft_audio_root=str(tmp_path / "audio"))
    service = MemoryDraftService(settings, repo, organizer=FixedOrganizer(), transcriber=FixedTranscriber(),
                                 audio_probe=lambda path, content_type: 2.0)
    service.initialize()
    return service, repo


def saved_text(service, owner="owner"):
    return service.create(owner, StartDraft(text="剛去逛市集。", request_id=uuid4()))


def edited(service, draft, date="2026-12-12", timezone="Asia/Taipei"):
    return service.edit("owner", draft["id"], EditDraft(version=draft["version"], fields=MemoryFields(
        place_name="市集", date=date, timezone=timezone, notes="拍了很多照片", category="休閒",
    )))


def test_private_source_is_immutable_and_suggestion_does_not_overwrite_edits(setup):
    service, repo = setup
    start = StartDraft(text="去了市集", request_id=uuid4())
    draft = service.create("owner", start)
    assert service.create("owner", start) == draft
    assert service.list("other", 100, 0)["items"] == []
    assert service.get_record("other", draft["id"]) is None
    with pytest.raises(TravelNotFoundError):
        service.get("other", draft["id"])
    with pytest.raises(TravelConflictError):
        service.create("owner", start.model_copy(update={"text": "不同內容"}))
    draft = service.edit("owner", draft["id"], EditDraft(version=1, text="更正：市集到訪"))
    draft = service.queue("owner", draft["id"], "organize", DraftAction(version=draft["version"], request_id=uuid4()))
    old = service.store.jobs("queued")[0]
    service._run_one(old)
    service._run_one(old)
    updated = service.get("owner", draft["id"])
    assert updated["status"] == "ready"
    assert updated["original_text"] == "去了市集"
    assert updated["text"] == "更正：市集到訪"
    assert updated["suggested"]["place_name"] == "市集"
    assert updated["fields"]["place_name"] is None
    assert not repo.events


def test_concurrent_standalone_conversion_returns_one_confirmed_event(setup):
    service, repo = setup
    draft = edited(service, saved_text(service))
    action = CommitDraft(version=draft["version"], request_id=uuid4())
    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(lambda _: service.commit("owner", draft["id"], action), range(2)))
    assert len(repo.events) == 1
    assert outcomes[0] == outcomes[1]
    assert outcomes[0]["event"]["trip_id"] is None
    assert outcomes[0]["event"]["time"] is None
    assert service.list_records("owner") == []
    assert service.get("owner", draft["id"])["original_text"] == "剛去逛市集。"
    with pytest.raises(TravelConflictError):
        service.commit("owner", draft["id"], action.model_copy(update={"request_id": uuid4()}))
    event_id = outcomes[0]["event"]["id"]
    source = service.event_source("owner", event_id)
    assert source == {"draft_id": draft["id"], "source": "text", "original_text": "剛去逛市集。", "corrected_text": "剛去逛市集。"}
    assert "memory_source" not in repo.get_event("owner", event_id)
    with pytest.raises(TravelNotFoundError):
        service.event_source("other", event_id)
    service.delete("owner", draft["id"], outcomes[0]["draft"]["version"])
    assert service.get_record("owner", draft["id"]) is None
    assert service.event_source("owner", event_id) == source


def test_trip_conversion_checks_owner_versions_ranges_timezone_and_before_event(setup):
    service, repo = setup
    trip = repo.create_trip("owner", {"name": "手記", "start_date": "2026-12-12", "end_date": "2026-12-13"})
    old = repo.create_event("owner", trip["id"], {"place_name": "舊站", "category": "其他", "date": "2026-12-12"})
    version = repo.get_trip("owner", trip["id"])["version"]
    draft = edited(service, saved_text(service), date="2026-12-11")
    action = CommitDraft(version=draft["version"], request_id=uuid4(), trip_id=trip["id"], trip_version=version)
    with pytest.raises(TravelNotFoundError):
        service.commit("other", draft["id"], action)
    with pytest.raises(TravelValidationError, match="日期"):
        service.commit("owner", draft["id"], action)
    draft = edited(service, draft, timezone="Asia/Tokyo")
    action = action.model_copy(update={"version": draft["version"]})
    with pytest.raises(TravelValidationError, match="時區"):
        service.commit("owner", draft["id"], action)
    draft = edited(service, draft)
    action = action.model_copy(update={"version": draft["version"], "before_event_id": "missing"})
    with pytest.raises(TravelValidationError, match="前置"):
        service.commit("owner", draft["id"], action)
    assert len(repo.places) == 1
    with pytest.raises(TravelConflictError):
        service.commit("owner", draft["id"], action.model_copy(update={"trip_version": 1}))
    outcome = service.commit("owner", draft["id"], action.model_copy(update={"before_event_id": old["id"]}))
    assert outcome["event"]["position"] == 0
    assert repo.events[old["id"]]["position"] == 1


def test_failed_audio_retained_until_retry_and_success_clears_raw_file(setup):
    service, _ = setup
    draft = service.create_audio("owner", uuid4(), b"audio fixture", "audio/webm")
    assert draft["status"] == "transcribing"
    service._run_one(service.store.jobs("queued")[0])
    draft = service.get("owner", draft["id"])
    assert draft["status"] == "failed" and draft["can_retry_audio"]
    assert len(list(service.audio_root.iterdir())) == 1
    service.queue("owner", draft["id"], "transcribe", DraftAction(version=draft["version"], request_id=uuid4()))
    service._run_one(service.store.jobs("queued")[0])
    result = service.get("owner", draft["id"])
    assert result["status"] == "ready"
    assert result["original_text"] == "我去逛了市集"
    assert not list(service.audio_root.iterdir())


def test_transcribe_only_links_to_same_owner_saved_trip_without_duplicate(setup):
    service, repo = setup
    service.transcriber.calls = 1
    draft = service.create_audio("owner", uuid4(), b"audio fixture", "audio/webm", transcribe_only=True)
    service._run_one(service.store.jobs("queued")[0])
    draft = service.get("owner", draft["id"])
    trip = repo.create_trip("owner", {"name": "手記", "start_date": "2026-12-12", "end_date": "2026-12-13"})
    legacy = FootprintStore(repo)
    old = legacy.create("owner", trip["id"], "2026-12-12", "第一段。\n\n" + draft["text"])
    body = LinkTripDraft(version=draft["version"], trip_id=trip["id"], trip_draft_id=old["id"])
    with pytest.raises(TravelNotFoundError):
        service.link_trip("other", draft["id"], body)
    linked = service.link_trip("owner", draft["id"], body)
    assert linked == service.link_trip("owner", draft["id"], body)
    assert linked["linked_trip_draft_id"] == old["id"]
    assert service.list_records("owner") == []
    assert service.get("owner", draft["id"])["original_text"] == "我去逛了市集"
    legacy.discard("owner", trip["id"], old["id"], old["version"])
    recovered = service.list_records("owner")
    assert [record["id"] for record in recovered] == [draft["id"]]
    assert recovered[0]["linked_trip_draft_id"] is None
    assert service.edit("owner", draft["id"], EditDraft(version=linked["version"], text="新內容"))["text"] == "新內容"


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="requires ffmpeg/ffprobe")
def test_real_ffprobe_accepts_webm_blob_and_rejects_mime_mismatch(tmp_path):
    path = tmp_path / "browser.webm"
    path.write_bytes(subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=0.2",
                                     "-c:a", "libopus", "-f", "webm", "pipe:1"], check=True, capture_output=True).stdout)
    assert 0.15 <= validate_audio(path, "audio/webm") <= 0.3
    with pytest.raises(TravelValidationError):
        validate_audio(path, "audio/mp4")


def test_quick_audio_chains_once_and_keeps_interruption(setup):
    service, _ = setup
    service.transcriber.calls = 1
    request = uuid4()
    def upload():
        return service.create_audio("owner", request, b"audio fixture", "audio/webm",
                                    auto_organize=True, interrupted=True)
    draft = upload()
    service._run_one({**draft, "owner_id": "owner"})
    queued = upload()
    assert queued["status"] == "organizing" and queued["interrupted"]
    assert queued["original_text"] and not list(service.audio_root.glob("clip-*"))
    service._run_one({**queued, "owner_id": "owner"})
    service._run_one({**queued, "owner_id": "owner"})
    result = upload()
    assert result["status"] == "ready" and result["fields"]["place_name"] == "市集"
    assert service.transcriber.calls == 2 and result["version"] == 3


def test_auto_apply_preserves_manual_edits_including_cleared_date(setup):
    service, _ = setup
    draft = service.create("owner", StartDraft(text="市集", request_id=uuid4(), auto_organize=True))
    service._run_one({**draft, "owner_id": "owner"})
    row = service.get("owner", draft["id"])
    assert row["fields"]["date"]
    fields = MemoryFields(**{**row["fields"], "place_name": "早市", "date": None})
    edited_row = service.edit("owner", row["id"], EditDraft(version=row["version"], fields=fields, text="新的內容"))
    task = service.queue("owner", row["id"], "organize", DraftAction(
        version=edited_row["version"], request_id=uuid4(), auto_apply=True))
    service._run_one({**task, "owner_id": "owner"})
    row = service.get("owner", row["id"])
    assert row["fields"]["place_name"] == "早市" and row["fields"]["date"] is None
    assert row["fields"]["notes"] == "新的內容"
    assert row["original_text"] == "市集"


def test_trip_voice_never_triggers_single_organizer(setup):
    service, _ = setup
    service.transcriber.calls = 1
    row = service.create_audio("owner", uuid4(), b"audio fixture", "audio/webm",
                               transcribe_only=True, auto_organize=True)
    service._run_one({**row, "owner_id": "owner"})
    assert service.get("owner", row["id"])["status"] == "ready"
    assert not service.store.jobs("queued", 1)


def test_organizer_failure_retries_without_retranscribing(setup):
    service, _ = setup
    service.transcriber.calls = 1
    row = service.create_audio("owner", uuid4(), b"audio fixture", "audio/webm", auto_organize=True)
    service._run_one(service.store.jobs("queued", 1)[0])

    def fail(*args):
        raise RuntimeError("offline")

    service.organizer = SimpleNamespace(generate_unassigned=fail)
    service._run_one(service.store.jobs("queued", 1)[0])
    failed = service.get("owner", row["id"])
    assert failed["status"] == "failed" and failed["original_text"]
    assert not failed["can_retry_audio"] and not service.store.jobs("queued", 1)
    service.organizer = FixedOrganizer()
    service.queue("owner", row["id"], "organize", DraftAction(
        version=failed["version"], request_id=uuid4(), auto_apply=True))
    service._run_one(service.store.jobs("queued", 1)[0])
    result = service.get("owner", row["id"])
    assert result["fields"]["place_name"] == "市集" and service.transcriber.calls == 2
