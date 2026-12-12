"""Bounded, private clip validation and transcription for memory drafts."""

from contextlib import nullcontext
from datetime import datetime, timedelta, UTC
import json
import math
from pathlib import Path
import subprocess

from backend.travel.store import TravelValidationError

AUDIO_MAX_BYTES = 10 * 1024 * 1024
AUDIO_MAX_SECONDS = 90
AUDIO_TYPES = {"audio/webm": (".webm", "webm"), "audio/mp4": (".m4a", "mp4"),
               "video/mp4": (".m4a", "mp4"), "audio/x-m4a": (".m4a", "mp4")}
AUDIO_TTL = timedelta(hours=24)


def _ffprobe(path, *args):
    return json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-protocol_whitelist", "file", *args, "-of", "json", str(path)],
        capture_output=True, check=True, timeout=8,
    ).stdout)


def validate_audio(path, content_type):
    """Check the actual container, stream layout and duration, including browser WebM blobs."""
    try:
        audio = _ffprobe(path, "-show_entries", "format=format_name,duration:stream=codec_type,codec_name")
        fmt = audio["format"]
        streams = audio["streams"]
        expected = AUDIO_TYPES[content_type][1]
        if (expected not in fmt["format_name"].split(",") or len(streams) != 1 or
                streams[0]["codec_type"] != "audio" or
                streams[0]["codec_name"] not in ({"opus", "vorbis"} if expected == "webm" else {"aac", "alac", "opus"})):
            raise ValueError("unsupported format")
        declared = float(fmt.get("duration", "nan"))
        # WebM blobs may omit container duration, and an uploaded duration declaration is untrusted.
        packets = _ffprobe(path, "-select_streams", "a:0", "-read_intervals", f"%+{AUDIO_MAX_SECONDS + 2}",
                           "-show_packets", "-show_entries", "packet=pts_time,duration_time")["packets"]
        times = [(float(packet["pts_time"]), float(packet.get("duration_time", 0))) for packet in packets]
        start = min(pts for pts, _ in times)
        stop = max(pts + length for pts, length in times)
        duration = max(stop - min(start, 0), declared) if math.isfinite(declared) else stop - min(start, 0)
    except FileNotFoundError as exc:
        raise RuntimeError("audio verification unavailable") from exc
    except (ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        raise TravelValidationError("無法辨識錄音格式或長度，請重新錄製。") from exc
    if not math.isfinite(duration) or duration <= 0 or duration > AUDIO_MAX_SECONDS + 0.2:
        raise TravelValidationError(f"錄音長度須在 {AUDIO_MAX_SECONDS} 秒內。")
    return duration


class DraftTranscriber:
    def __init__(self, settings, observe=None):
        self.settings = settings
        self.observe = observe

    def transcribe(self, owner, path, *, duration=None):
        from openai import OpenAI

        key = getattr(self.settings, "openai_api_key", "")
        if not key:
            raise RuntimeError("audio transcription unavailable")
        model = getattr(self.settings, "memory_draft_transcription_model", "gpt-transcribe")
        timeout = min(90.0, self.settings.openai_timeout)
        with OpenAI(api_key=key, timeout=timeout, max_retries=0) as client, path.open("rb") as audio:
            observation = self.observe(self.settings, owner, "audio_transcription", model) if self.observe else nullcontext(None)
            with observation as measured:
                if measured is not None:
                    measured.audio_duration_seconds = duration
                response = client.audio.transcriptions.create(model=model, file=audio)
                if measured is not None:
                    measured.response = response
                text = response.text or ""
                if not text.strip():
                    raise TravelValidationError("這段錄音沒有可辨識的文字，可重試或輸入文字。")
                return text


def clip_path(root, name):
    if not name or Path(name).name != name:
        return None
    return root / name


def sweep_clips(root, now):
    for path in root.glob("clip-*"):
        try:
            if path.is_file() and datetime.fromtimestamp(path.stat().st_mtime, UTC) + AUDIO_TTL <= now:
                path.unlink(missing_ok=True)
        except OSError:
            continue
