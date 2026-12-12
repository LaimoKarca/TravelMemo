"""Optional, owner-scoped recall of unconfirmed draft text."""

import logging
import unicodedata
from typing import Literal

from neo4j.exceptions import DriverError, Neo4jError
from pydantic import BaseModel, Field

from backend.retrieval.store import mixed_language_tokenize
from backend.travel.store import TravelNotFoundError

logger = logging.getLogger(__name__)


class DraftItem(BaseModel):
    id: str
    source: Literal["quick_memory", "trip_draft"]
    version: int
    trip_id: str | None = None
    date: str | None = None
    text: str | None = Field(default=None, exclude_if=lambda value: value is None)
    state: Literal["current", "changed", "deleted"] = "current"


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold().strip()


def _qualifies(fields: dict, filters: dict) -> bool:
    date = fields.get("date") or ""
    return (
        (not filters.get("date_from") or bool(date and date >= filters["date_from"]))
        and (not filters.get("date_to") or bool(date and date <= filters["date_to"]))
        and all(
            not filters.get(key) or _normalize(str(fields.get(key) or "")) == _normalize(filters[key])
            for key in ("city", "category")
        )
    )


class DraftRecall:
    def __init__(self, memory_drafts, trip_drafts):
        self.memory_drafts = memory_drafts
        self.trip_drafts = trip_drafts

    @staticmethod
    def _view(record: dict, source: str) -> DraftItem | None:
        if record.get("status") in {"committed", "linked"} or record.get("linked_trip_draft_id"):
            return None
        fields = record.get("fields") or {}
        text = (record.get("text") or "").strip()
        if not text:
            text = "\n".join(str(fields[key]) for key in ("place_name", "notes") if fields.get(key))
        if not text:
            return None
        return DraftItem(id=record["id"], source=source, version=record["version"],
                         trip_id=record.get("trip_id"), date=fields.get("date") or record.get("record_date"),
                         text=text[:800])

    def _records(self, owner_id: str, filters: dict):
        scope, trip_id = filters.get("record_scope"), filters.get("trip_id")
        if self.memory_drafts is not None and scope != "trip" and not trip_id:
            try:
                for record in self.memory_drafts.list_records(owner_id):
                    yield "quick_memory", record
            except (DriverError, Neo4jError, OSError, ValueError) as exc:
                logger.warning("Supplemental draft recall unavailable source=quick_memory error_type=%s", type(exc).__name__)
        if self.trip_drafts is not None and scope != "standalone":
            try:
                for record in self.trip_drafts.list_records(owner_id, trip_id):
                    yield "trip_draft", record
            except (DriverError, Neo4jError, OSError, ValueError) as exc:
                logger.warning("Supplemental draft recall unavailable source=trip_draft error_type=%s", type(exc).__name__)

    def search(self, owner_id: str, query: str, *, filters: dict | None = None, limit: int = 5) -> list[DraftItem]:
        filters = filters or {}
        phrase = _normalize(query)
        query_tokens = {token for token in mixed_language_tokenize(phrase) if len(token) >= 2}
        if not query_tokens:
            return []
        matches = []
        for source, record in self._records(owner_id, filters):
            view = self._view(record, source)
            if view is None:
                continue
            rows = ([record.get("fields") or {}] if source == "quick_memory" else record.get("items")) or [{}]
            rows = [fields for fields in rows if _qualifies({"date": record.get("record_date"), **fields}, filters)]
            if not rows:
                continue
            # Original superseded transcripts and internal/audio metadata never enter matching.
            text = (record.get("text") or "")[:10000]
            terms = " ".join(str(row.get(key) or "") for row in rows
                             for key in ("place_name", "city", "address", "category", "notes"))
            tokens = set(mixed_language_tokenize(text + " " + terms))
            hits = query_tokens & tokens
            if hits:
                matches.append((phrase in _normalize(text + " " + terms), len(hits),
                                record.get("updated_at") or "", view.id, view))
        matches.sort(key=lambda match: match[:4], reverse=True)
        return [match[-1] for match in matches[:min(limit, 5)]]

    @staticmethod
    def references(items: list[DraftItem]) -> list[dict]:
        return [item.model_dump(include={"id", "source", "trip_id", "version"}) for item in items]

    def verified(self, owner_id: str, references: list[dict]) -> list[dict]:
        verified = []
        for ref in references:
            item = DraftItem.model_validate(ref)
            try:
                if item.source == "quick_memory" and self.memory_drafts is not None:
                    record = self.memory_drafts.get_record(owner_id, item.id)
                elif item.source == "trip_draft" and self.trip_drafts is not None and item.trip_id:
                    record = self.trip_drafts.get(owner_id, item.trip_id, item.id)
                else:
                    continue
            except TravelNotFoundError:
                record = None
            except (DriverError, Neo4jError, OSError, ValueError) as exc:
                logger.warning("Supplemental draft verification unavailable error_type=%s", type(exc).__name__)
                continue
            current = self._view(record, item.source) if record else None
            if current is None:
                item.state = "deleted"
            elif current.version != item.version:
                item.state = "changed"
            else:
                item = current
            verified.append(item.model_dump())
        return verified
