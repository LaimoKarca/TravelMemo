"""Finite, source-backed feedback for a single conversation recall task."""

import re
from collections import Counter
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.retrieval.directional_retrieval import normalize_hint
from backend.recall.temporal_recall import RecallResult, classify_temporal_recall

_NEW = re.compile(r"^(?:另外(?:[，,]|想|問|查|幫)|換個問題|換一題|我想改查|新問題|另問|幫我改查)")
_NO = re.compile(r"^(?:應該|好像|可能)?(?:不對|不是|沒去|排除)")
_YES = re.compile(r"^(?:對(?:了|啊)?|沒錯|是那[家間次趟筆]|就是)(?:$|[，,。！!\s]|那)")
_UNKNOWN = re.compile(r"^(?:我)?(?:真的|完全|也)?(?:不記得|不知道|忘記了?|想不起來)(?:$|[，,。！!\s])")
_RESTORE = re.compile(r"撤回|重新納入|再納入|剛剛說錯|(?:等等|等一下).*(?:在|是|有去)")
_CLUE = re.compile(r"記得|印象|好像|附近|那[天次趟]|補充|有下雨")
_TASK = re.compile(r"哪[裡裏一個家間趟筆]|去了哪|做了什麼|吃了什麼|花了多少|多少錢|[？?]$")
_CLAUSE = re.compile(r"[，,。！？!?；;]")
_FILLER = re.compile(r"^(?:(?:喔對了|對了|我記得|我好像|我印象中|應該|好像|印象中|那天|那次|附近|還有|有|我)\s*)+")
_RECALL_START = re.compile(r"想回憶|想回想|想不起|忘了|我(?:記得|好像)|記得曾")
_NEGATIVE_QUESTION = re.compile(r"(?:嗎|嗎[?？]|對不對[?？]?)$")
_DAY_CUE = re.compile(r"\d{4}-\d{2}-\d{2}|\d{1,2}月\d{1,2}日")
_TRIP_SCOPE = re.compile(r"旅程|手記|整(?:趟|次)|(?:這|那)趟")
_SOFT_NEGATIVE = re.compile(r"^(?:應該|好像|可能)(?=不是)")
_EXTRA_CLUE = re.compile(r"下雨|下雪|晴天|上午|早上|中午|下午|晚上|很貴|偏貴|不便宜|人很多|很安靜")


class RecallFeedback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=100)
    action: Literal["exclude_event", "exclude_trip", "restore_event", "restore_trip", "confirm_event", "unknown", "stop", "new"]
    subject_id: str | None = Field(default=None, max_length=150)

    @model_validator(mode="after")
    def validate_subject(self):
        if self.action.startswith(("exclude_", "restore_", "confirm_")) != bool(self.subject_id):
            raise ValueError("此回饋需要明確指定對象。")
        return self


class RecallCandidate(BaseModel):
    event_id: str
    version: int
    trip_id: str | None = None
    trip_version: int | None = None
    place_name: str
    trip_name: str | None = None
    date: str
    time: str | None = None
    category: str = ""
    city: str = ""
    exclusion_scope: Literal["event", "trip"] | None = None


class RecallStateSummary(BaseModel):
    id: str
    status: Literal["active", "proposed", "confirmed", "unresolved"]
    clarification_turns: int
    candidates: list[RecallCandidate]
    reversible: list[RecallCandidate]
    confirmable: bool = True


class RecallExclusion(BaseModel):
    scope: Literal["event", "trip"]
    subject_id: str
    action: Literal["exclude", "restore"]
    reason: Literal["explicit_feedback", "text_feedback"]
    remark: str = ""
    at: str
    role: Literal["anchor", "target"] | None = None
    anchor_side: Literal["start", "end"] | None = Field(default=None, exclude_if=lambda value: value is None)


class RecallSession(BaseModel):
    id: str
    original_query: str
    anchor_clues: list[str] = Field(default_factory=list)
    end_anchor_clues: list[str] = Field(default_factory=list)
    target_clues: list[str] = Field(default_factory=list)
    candidate_role: Literal["anchor", "target"] = "target"
    anchor_side: Literal["start", "end"] = "start"
    candidates: list[RecallCandidate] = Field(default_factory=list)
    seen: dict[str, RecallCandidate] = Field(default_factory=dict)
    exclusions: list[RecallExclusion] = Field(default_factory=list)
    asked: list[str] = Field(default_factory=list)
    offered: tuple[Literal["event", "trip"], str] | None = None
    no_information: int = 0
    progress: bool = False
    status: Literal["active", "proposed", "confirmed", "unresolved"] = "active"
    selected_anchor: RecallCandidate | None = None
    selected_end_anchor: RecallCandidate | None = None
    selected_target: RecallCandidate | None = None
    resolved_task: str | None = None

    @classmethod
    def start(cls, question):
        return cls(id=str(uuid4()), original_query=question)

    @staticmethod
    def starts_new_task(text):
        return bool(_NEW.search(normalize_hint(text).strip()))

    def is_followup(self, text, *, adaptive=False):
        clean = normalize_hint(text).strip()
        if self.starts_new_task(clean):
            return False
        if _NO.search(clean) or _YES.search(clean) or _UNKNOWN.search(clean) or _RESTORE.search(clean):
            return True
        if self.status not in {"active", "unresolved"} and not (adaptive and self.status == "proposed"):
            return False
        if self.text_candidates(clean) and not _TASK.search(clean):
            return True
        return bool((_CLUE.search(clean) or clean in {"下雨", "沒下雨"}) and not _TASK.search(clean))

    def active_exclusions(self, scope, role=None, side=None):
        active = set()
        for row in self.exclusions:
            if row.scope != scope:
                continue
            if row.action == "restore":
                active = {(key, kind, bound) for key, kind, bound in active if key != row.subject_id
                          or (row.role and kind and row.role != kind)
                          or (row.anchor_side and bound and row.anchor_side != bound)}
            else:
                active.add((row.subject_id, row.role, row.anchor_side))
        return {key for key, kind, bound in active if (not role or not kind or role == kind)
                and (not side or not bound or side == bound)}

    def text_candidates(self, text):
        matches = {}
        for event in self.seen.values():
            names = ((event.place_name, "event", event.event_id), (event.trip_name, "trip", event.trip_id))
            for label, scope, key in names:
                if label and key and len(label) >= 2 and normalize_hint(label) in text:
                    matches[(scope, key)] = len(label)
            if event.date in text:
                matches[("event", event.event_id)] = 10
            if event.city and normalize_hint(event.city) in text and event.trip_id:
                matches[("trip", event.trip_id)] = len(event.city)
        if matches:
            length = max(matches.values())
            return [key for key, score in matches.items() if score == length]
        return []

    def public(self):
        events, trips = self.active_exclusions("event"), self.active_exclusions("trip")
        reversible = [row.model_dump() | {"exclusion_scope": "trip" if row.trip_id in trips else "event"}
                      for row in self.seen.values() if row.event_id in events or row.trip_id in trips]
        reversible = list({(r["exclusion_scope"], r["trip_id"] if r["exclusion_scope"] == "trip" else r["event_id"]): r
                           for r in reversed(reversible)}.values())
        return {"id": self.id, "status": self.status, "clarification_turns": len(self.asked),
                "candidates": [row.model_dump() for row in self.candidates[:3]], "reversible": reversible[:10],
                "confirmable": self.can_confirm_candidate()}

    def can_confirm_candidate(self):
        task = self.resolved_task or classify_temporal_recall(self.original_query).task
        return self.candidate_role == "anchor" or task not in {"temporal_range", "comparison"}


class RecallInteraction:
    multi_anchor = False

    def __init__(self, recall, *, budget=2, negative_feedback=True):
        self.recall = recall
        self.repository = recall.repository
        self.budget = budget
        self.negative_feedback = negative_feedback
        self.multi_anchor = getattr(recall, "anchor_limit", None) is not None

    def current(self, owner, candidate):
        event = self.repository.get_event(owner, candidate.event_id)
        if not event or (event.get("trip_id"), event["version"]) != (candidate.trip_id, candidate.version):
            return None
        if candidate.trip_id:
            trip = self.repository.get_trip(owner, candidate.trip_id)
            if not trip or trip["version"] != candidate.trip_version:
                return None
        return event

    def _candidate(self, owner, item):
        event = item["event"]
        trip_id = event.get("trip_id")
        trip = self.repository.get_trip(owner, trip_id) if trip_id else None
        candidate = RecallCandidate(event_id=event["id"], version=event["version"], trip_id=trip_id,
                                    trip_version=trip.get("version") if trip else None, date=event["date"],
                                    time=event.get("time"),
                                    place_name=event["place_name"], trip_name=trip.get("name") if trip else None,
                                    category=event.get("category") or "", city=event.get("city") or "")
        return candidate if self.current(owner, candidate) else None

    def _apply(self, owner, state, text, feedback, *, adaptive=False):
        raw_clauses = [piece.strip() for piece in _CLAUSE.split(text) if piece.strip()]
        text = normalize_hint(text).strip()
        clauses = [piece.strip() for piece in _CLAUSE.split(text) if piece.strip()]
        negatives = _NO.search(text) if not _NEGATIVE_QUESTION.search(text) else None
        soft_negative = bool(self.multi_anchor and not feedback and negatives and _SOFT_NEGATIVE.search(text))
        if soft_negative:
            negatives = None
        restores = _RESTORE.search(text)
        active_offer = state.offered
        subject_text = text if restores else clauses[0] if clauses else ""
        matches = state.text_candidates(subject_text)
        if negatives or restores:
            if _TRIP_SCOPE.search(subject_text):
                trips = {entry.trip_id for entry in state.seen.values() if entry.trip_id and entry.trip_name
                         and normalize_hint(entry.trip_name) in subject_text}
                if not trips and active_offer and active_offer[0] == "trip" and re.search(
                    r"(?:這|那)(?:一)?趟(?:旅程|旅行)?|(?:這|那)本手記", subject_text,
                ):
                    trips.add(active_offer[1])
                matches = [("trip", key) for key in sorted(trips)]
            else:
                matches = [match for match in matches if match[0] == "event"]
        action = feedback.action if feedback else (
            "restore" if restores else "exclude" if negatives else "confirm" if _YES.search(text) else None)
        changed = False
        subject = None
        scope = None
        if feedback and feedback.subject_id:
            action, scope = action.split("_", 1)
            subject = feedback.subject_id
        elif action:
            standalone_reply = clauses and re.fullmatch(
                r"(?:應該|可能|好像)?(?:不是|不對|對|對啊|沒錯|是的)", clauses[0],
            )
            if not matches and active_offer and standalone_reply and (action == "confirm" or active_offer[0] == "event"):
                matches = [active_offer]
            if len(matches) == 1:
                scope, subject = matches[0]
            elif action in {"exclude", "restore"} and not (negatives and len(clauses) > 1):
                return False, "請指出要排除或重新納入的是哪筆足跡或哪趟旅程。"
        if subject:
            pool = [row for row in state.seen.values() if (row.event_id if scope == "event" else row.trip_id) == subject]
            valid = [row for row in pool if self.current(owner, row)]
            if not valid:
                return False, "這個候選已更新或不屬於這次回憶，請重新選擇。"
            if action in {"exclude", "restore"} and self.negative_feedback:
                role = state.candidate_role if scope == "event" else None
                side = state.anchor_side if self.multi_anchor and role == "anchor" else None
                if (self.multi_anchor and scope == "event" and action == "exclude"
                        and subject not in {row.event_id for row in state.candidates[:3]}):
                    return False, "請從這輪候選選擇要排除的足跡。"
                if scope == "event" and action == "restore" and subject not in state.active_exclusions("event", role, side):
                    role = "anchor" if role == "target" else "target"
                    side = None
                    if self.multi_anchor:
                        for restore_role, restore_side in (("anchor", state.anchor_side),
                                                           ("anchor", "end" if state.anchor_side == "start" else "start"),
                                                           ("target", None)):
                            if subject in state.active_exclusions("event", restore_role, restore_side):
                                role, side = restore_role, restore_side
                                break
                present = subject in state.active_exclusions(scope, role, side)
                changed = (action == "exclude") != present
                if changed:
                    state.exclusions.append(RecallExclusion(scope=scope, subject_id=subject, action=action,
                                                            reason="explicit_feedback" if feedback else "text_feedback",
                                                            remark=text[:160],
                                                            role=role,
                                                            anchor_side=side,
                                                            at=datetime.now(UTC).isoformat()))
                    if action == "exclude":
                        for field in ("selected_anchor", "selected_end_anchor", "selected_target"):
                            row = getattr(state, field)
                            if (row and (row.event_id if scope == "event" else row.trip_id) == subject and
                                    (not role or field.endswith(role)) and
                                    (not side or (field == "selected_end_anchor") == (side == "end"))):
                                setattr(state, field, None)
                if not (negatives and len(clauses) > 1):
                    return changed, None
            elif action == "confirm":
                if scope == "event" and not state.can_confirm_candidate():
                    return False, "這次要查一段紀錄。可以補充日期或旅程來縮小範圍。"
                current = {row.event_id for row in state.candidates}
                side = state.anchor_side if self.multi_anchor and state.candidate_role == "anchor" else None
                if len(valid) == 1 and valid[0].event_id in current and self._allowed(state, valid[0], side=side):
                    field = "selected_anchor" if state.candidate_role == "anchor" else "selected_target"
                    if field == "selected_anchor" and state.anchor_side == "end":
                        field = "selected_end_anchor"
                    setattr(state, field, valid[0])
                    return True, None
                if scope == "trip" and valid:
                    # A trip-level yes only refines a clue. It does not confirm a visit.
                    clues = self._clues(state)
                    marker = f"trip:{subject}"
                    if marker not in clues:
                        clues.append(marker)
                        return True, None
                return False, "這個回答仍對應多筆足跡。請選一筆或補充線索。"
        if feedback or _UNKNOWN.search(text):
            return False, None
        if negatives:
            clauses = clauses[1:]
            raw_clauses = raw_clauses[1:]
        clues = self._clues(state)
        for index, piece in enumerate(clauses):
            negated_clue = soft_negative and index == 0
            clue = (_SOFT_NEGATIVE.sub("", piece) if negated_clue else _FILLER.sub("", piece)).strip()
            stored = raw_clauses[index] if adaptive and len(raw_clauses) == len(clauses) else clue
            if (len(clue) >= 2 and stored[:120] not in clues and not _YES.search(clue)
                    and (negated_clue or not _NO.search(clue))):
                clues.append(stored[:120])
                changed = True
        return changed, None

    @staticmethod
    def _clues(state):
        if state.candidate_role == "target":
            return state.target_clues
        return state.end_anchor_clues if state.anchor_side == "end" else state.anchor_clues

    @staticmethod
    def _allowed(state, candidate, role=None, side=None):
        return (candidate.event_id not in state.active_exclusions("event", role or state.candidate_role, side) and
                candidate.trip_id not in state.active_exclusions("trip"))

    def _question(self, state, *, discriminating_only=False):
        repeated_place = (len({row.trip_id for row in state.candidates}) > 1 and
                          len({normalize_hint(row.place_name) for row in state.candidates}) == 1)
        if repeated_place and not self.multi_anchor:
            # Don't suggest one of several visits to the same place before the user identifies it.
            state.offered = None
            if "visit" not in state.asked:
                return "visit", "這個地點有多次到訪。你指的是哪一天或哪趟旅程？也可直接選下方的足跡。"
            return None
        dimensions = (
            ("trip", lambda r: (r.trip_name, r.trip_id)),
            ("date", lambda r: (r.date, r.event_id)),
            ("place", lambda r: (r.place_name, r.event_id)),
            ("activity", lambda r: (r.category, r.event_id)),
        )
        options = []
        words = " ".join((state.original_query, *state.anchor_clues, *state.end_anchor_clues, *state.target_clues))
        for dimension, key in dimensions:
            if dimension in state.asked or (dimension == "date" and _DAY_CUE.search(words)):
                continue
            values = [key(event) for event in state.candidates]
            counts = Counter(label for label, _ in values if label)
            if len(counts) < 2:
                continue
            eligible = [(label, ref) for label, ref in values
                        if label and ref and (
                            counts[label] == 1 or (dimension == "trip" and
                                                   len({id_ for name, id_ in values if name == label}) == 1)
                        )]
            if eligible:
                label, ref = max(eligible, key=lambda x: min(counts[x[0]], len(values) - counts[x[0]]))
                gain = min(counts[label], len(values) - counts[label])
                options.append((gain, dimension, label, ref))
        if options:
            _, dimension, label, ref = max(options, key=lambda option: option[0])
            if repeated_place:
                # A named visit remains ambiguous until the user distinguishes the occurrences.
                state.offered = None
                return dimension, {
                    "trip": "你指的是哪趟旅程？也可直接選下方的足跡。",
                    "date": "你記得是哪一天到訪嗎？",
                    "activity": "你記得當時做了什麼嗎？",
                    "place": "你記得地點附近有什麼不同嗎？",
                }[dimension]
            state.offered = ("trip" if dimension == "trip" else "event", ref)
            return dimension, {
                "trip": f"是「{label}」那趟旅程嗎？",
                "date": f"記得是 {label} 那天嗎？",
                "place": f"你指的是「{label}」嗎？",
                "activity": f"記得當時的活動是「{label}」嗎？",
            }[dimension]
        state.offered = None
        if discriminating_only:
            return None
        for dimension, prompt in (("place", "還記得附近有什麼地標嗎？"), ("date", "還記得大概是哪一天嗎？")):
            if dimension not in state.asked and (dimension != "date" or not _DAY_CUE.search(words)):
                return dimension, prompt
        return None

    def step(self, owner, text, previous=None, *, feedback=None, context=None, allow_third=None, limit=10,
             force_direct=False, answerer=None):
        if feedback and (not previous or feedback.session_id != previous.id):
            return previous, RecallResult("direct", "needs_clarification", "這個回憶任務已變更，請使用目前的候選。")
        followup = previous and ((feedback and feedback.action != "new") or
                                 (not feedback and previous.is_followup(text, adaptive=answerer is not None)))
        if (self.multi_anchor and previous and not feedback and previous.status == "active"
                and not _NEW.search(text) and not _TASK.search(text) and _EXTRA_CLUE.search(text)):
            followup = True
        state = previous.model_copy(deep=True) if followup else RecallSession.start(text)
        changed = False
        if followup:
            changed, error = self._apply(owner, state, text, feedback, adaptive=answerer is not None)
            state.no_information = 0 if changed else state.no_information + 1
            state.progress |= changed
        else:
            error = None
        stop = bool(feedback and feedback.action == "stop")
        filters = {
            "excluded_event_ids": state.active_exclusions("event", "target"),
            "excluded_anchor_ids": state.active_exclusions("event", "anchor"),
            "excluded_trip_ids": state.active_exclusions("trip"),
            "anchor_clues": [clue for clue in state.anchor_clues if not clue.startswith("trip:")],
            "end_anchor_clues": [clue for clue in state.end_anchor_clues if not clue.startswith("trip:")],
            "target_clues": [clue for clue in state.target_clues if not clue.startswith("trip:")],
        }
        if self.multi_anchor:
            for name in ("anchor_clues", "end_anchor_clues", "target_clues"):
                filters[f"soft_{name}"] = filters.pop(name)
            filters["excluded_anchor_ids"] = state.active_exclusions("event", "anchor", "start")
            filters["excluded_end_anchor_ids"] = state.active_exclusions("event", "anchor", "end")
        for field in ("selected_anchor", "selected_end_anchor", "selected_target"):
            row = getattr(state, field)
            role = "anchor" if field.endswith("anchor") else "target"
            side = ("end" if field == "selected_end_anchor" else "start") if self.multi_anchor and role == "anchor" else None
            if row and self.current(owner, row) and self._allowed(state, row, role, side):
                if field == "selected_anchor":
                    context = row.model_dump() | {"recall_selected": True}
                elif field == "selected_end_anchor":
                    filters["end_anchor_context"] = row.model_dump() | {"recall_selected": True}
                else:
                    filters["selected_target"] = row.event_id
            elif row:
                setattr(state, field, None)
                error = "先前選定的足跡已更新，請重新確認。"
        trips = {clue[5:] for clue in state.anchor_clues + state.end_anchor_clues + state.target_clues
                 if clue.startswith("trip:")}
        if len(trips) == 1:
            filters["trip_id"] = next(iter(trips))
        if answerer is not None:
            closing_confirmed = state.status == "confirmed" and (
                feedback.action in {"stop", "unknown"} if feedback else not changed and not error
            )
            if (feedback and feedback.action == "confirm_event") or closing_confirmed:
                candidate = state.selected_target
                event = self.current(owner, candidate) if candidate else None
                if error or not event or not self._allowed(state, candidate, "target"):
                    return state, RecallResult("adaptive_b", "needs_clarification",
                                               error or "請選擇目前可確認的足跡。")
                state.status = "confirmed"
                state.offered = None
                state.candidates = [candidate]
                item = {"event": event}
                return state, RecallResult("adaptive_b", "answered", f"已確認這段回憶是「{candidate.place_name}」。",
                                           items=[item], candidates=[item])
            if error or stop or state.no_information >= 2:
                state.status = "unresolved"
                state.offered = None
                state.candidates = []
                return state, RecallResult("adaptive_b", "insufficient_evidence",
                                           error or "目前的線索不足以確認這段回憶。")
            result = answerer(owner, state.original_query, filters, context if followup else None)
            state.candidate_role = "target"
            state.resolved_task = "temporal_range" if result.complete or len(result.candidates) > 1 and (
                result.status == "answered"
            ) else "direct"
            state.candidates = [row for item in result.candidates if (row := self._candidate(owner, item))]
            state.seen.update({candidate.event_id: candidate for candidate in state.candidates})
            state.offered = None
            if result.status == "answered" and not state.candidates:
                result = RecallResult("adaptive_b", "insufficient_evidence", "足跡已更新，請再查一次。")
            if result.status == "answered":
                single = len(state.candidates) == 1 and state.can_confirm_candidate()
                state.offered = ("event", state.candidates[0].event_id) if single else None
                state.status = "confirmed" if state.selected_target and any(
                    state.selected_target.event_id == row.event_id for row in state.candidates
                ) else "proposed"
            elif result.status == "needs_clarification" and len(state.asked) < self.budget:
                question = self._question(state, discriminating_only=True)
                if question:
                    dimension, message = question
                    result.message = message
                else:
                    dimension = "adaptive_b"
                state.asked.append(dimension)
                state.status = "active"
            else:
                state.status = "unresolved"
                if result.status == "needs_clarification":
                    result.status = "insufficient_evidence"
                    result.message = "目前的線索不足以確認這段回憶。"
            return state, result
        result = self.recall.resolve(owner, state.original_query, filters=filters, context=context, limit=limit)
        if result is None:
            if not self.recall.temporal_enabled and self.recall.classify(state.original_query, filters).task != "direct":
                return None, None
            if not followup and not _RECALL_START.search(text) and not feedback and not force_direct:
                return None, None
            result = self.recall.direct_recall(owner, state.original_query, filters=filters, limit=limit, context=context)
        state.candidate_role = result.candidate_role
        state.anchor_side = result.anchor_side
        if self.recall.structured or self.recall.expansion is not None:
            state.resolved_task = result.task
        candidates = [self._candidate(owner, item) for item in result.candidates or result.items]
        side = state.anchor_side if self.multi_anchor and state.candidate_role == "anchor" else None
        state.candidates = [row for row in candidates if row and self._allowed(state, row, side=side)]
        for row in state.candidates:
            state.seen[row.event_id] = row
        if result.status == "answered" and result.items and not state.candidates:
            result = RecallResult(result.task, "needs_clarification", "足跡剛有變更，請重新確認。")
        if not error and result.status == "answered" and not stop:
            state.offered = ("event", state.candidates[0].event_id) if len(state.candidates) == 1 else None
            state.status = "confirmed" if state.selected_target and any(
                item["event"]["id"] == state.selected_target.event_id for item in result.items
            ) else "proposed"
            return state, result
        if not error and result.status == "insufficient_evidence" and result.items and not stop:
            state.status = "unresolved"
            return state, result
        bounded = self.multi_anchor or self.recall.structured or self.recall.expansion is not None
        room = len(state.asked) < (min(self.budget, 2) if bounded else self.budget)
        if allow_third is None:
            allow_third = not bounded
        progress = changed and previous and (
            state.candidate_role != previous.candidate_role or state.anchor_side != previous.anchor_side or
            [row.event_id for row in state.candidates] != [row.event_id for row in previous.candidates]
        ) if self.multi_anchor else state.progress
        if (allow_third and self.budget == 2 and len(state.asked) == 2 and progress and
                len(state.candidates) > 1):
            room = True
        if room and state.no_information < 2 and not stop and (followup or state.candidates or result.status == "needs_clarification"):
            question = self._question(state, discriminating_only=len(state.asked) >= 2)
            if question:
                dimension, prompt = question
                state.asked.append(dimension)
                state.status = "active"
                if not state.candidates and not followup and result.status == "needs_clarification":
                    prompt = result.message
                return state, RecallResult(result.task, "needs_clarification", error or prompt)
        state.status = "unresolved"
        state.offered = None
        if state.candidates:
            allowed = {row.event_id for row in state.candidates[:3]}
            citations = [item for item in result.candidates or result.items if item["event"]["id"] in allowed]
            return state, RecallResult(result.task, "insufficient_evidence",
                                       error or "仍有幾筆可能相關，線索不足以確認。可以查看這些足跡。",
                                       citations)
        return state, RecallResult(result.task, "insufficient_evidence", error or "目前的紀錄與線索不足以確認。")
