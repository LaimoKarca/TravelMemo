"""Configuration B and its adapter to current owned travel records."""

import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from hashlib import sha256
from itertools import pairwise
from time import perf_counter
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from backend.recall.temporal_recall import (
    RecallResult,
    TemporalRecall,
    _evidence,
    _has_edges,
    _path_is_contiguous,
    classify_temporal_recall,
    normalize_hint,
)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Check(Strict):
    kind: Literal["date", "time_period", "price", "city", "same_trip", "same_day",
                  "after", "before", "next", "previous", "next_day"]
    event_id: str
    reference_id: str
    value: str
    query_span: str


class AnswerPart(Strict):
    answer: str
    target_source_ids: list[str]
    context_source_ids: list[str]
    checks: list[Check]


class Response(Strict):
    status: Literal["supported_proposal", "needs_clarification", "insufficient_evidence", "missing_fact"]
    parts: list[AnswerPart]
    collection_scope: Literal["none", "candidate_only", "day", "trip", "owner"]
    scope_value: str
    clarification: str


_DIGITS = "零〇一二三四五六七八九兩十百千"
_NUM = rf"[0-9{_DIGITS}]+"
_DATE = re.compile(rf"(?:(?P<y>{_NUM})\s*年\s*)?(?P<m>{_NUM})\s*月\s*(?P<d>{_NUM})\s*[日號]")
_LITERAL_DATE = re.compile(rf"(?:(?P<y>{_NUM})年)?(?P<m>{_NUM})月(?P<d>{_NUM})[日號]")
_MONEY = re.compile(rf"(?:花費|花了|付了|支付)(?:了)?(?:新[台臺]幣)?\s*({_NUM})\s*元")
_EXPENSE = re.compile(rf"(?:花費|花了|付了|支付|結帳|共花|總共花)(?:了)?(?:新[台臺]幣)?\s*({_NUM})\s*元")
_UNSAFE_EXPENSE = re.compile(
    r"同行|朋友|同伴|小孩|孩子|別人|他(?:喝|吃|買|點|花)|她(?:喝|吃|買|點|花)|"
    r"沒有|沒喝|沒吃|沒買|沒點|不確定|好像|可能|原本|打算|想要|想沿|希望|差點|未曾|未能|不是|寫下.*印象|"
    r"(?:替|幫|代|為|給|送給|帶給|買給)(?:了)?(?:我的?|他們的?|她們的?)?"
    r"(?:同事|同學|家人|親友|友人|朋友|孩子|小孩|爸媽|父母|客人|別人|他人|伴侶|男友|女友)|"
    r"每人|每份|每杯|每碗|約|大概|原價"
)
_CLAUSE = re.compile(r"[^。；！？\n]+[。；！？\n]?")
_FIELDS = ("place_name", "date", "time", "city", "category")
_DATE_DIGITS = str.maketrans("〇零一二三四五六七八九", "00123456789")
_PERIODS = {
    "清晨": (4, 8), "晨間": (4, 12), "早上": (5, 12), "上午": (5, 12),
    "中午": (11, 14), "午後": (12, 18), "下午": (12, 18), "傍晚": (16, 19),
    "晚上": (18, 24), "晚間": (18, 24), "當晚": (18, 24),
}
_GRAPH_RELATIONS = {"after", "before", "next", "previous"}
_RELATIONS = _GRAPH_RELATIONS | {"next_day", "same_day", "same_trip"}
_RECOVERY_QUERY = re.compile(
    r"(?:從?(?P<depart>.+?)離開後|離開(?P<leave>.+?)後|(?P<named>.+?)(?P<relation>之後|之前|的))"
    r"\s*[,]?\s*(?P<request>.+)"
)
_RECOVERY_STOP = re.compile(
    r"(?P<day>當天|當日|同一天)?\s*(?P<stop>第\s*[一二兩三四五六七八九十\d]+\s*站|下一站|上一站|前一站)"
    r"(?:是(?:哪裡|哪裏|哪個地方))?"
)
_RECOVERY_DAY = re.compile(r"(?:當天|當日|同一天)(?:還)?去(?:了)?哪些地方")


def _number(text, *, expense=False):
    if text.isdigit():
        return int(text)
    digits = dict(zip("零一二三四五六七八九〇兩", (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 0, 2)))
    if all(c in digits for c in text):
        return int("".join(str(digits[c]) for c in text))
    total = digit = 0
    previous = 10000
    for char in text:
        if char in digits:
            digit = digits[char]
        elif unit := {"十": 10, "百": 100, "千": 1000}.get(char):
            if expense and unit >= previous:
                return None
            total += (digit or 1) * unit
            digit, previous = 0, unit
        else:
            return None
    return total + digit


def _dates(question, pattern=_DATE):
    for match in pattern.finditer(question):
        y = _number(match["y"]) if match["y"] else None
        try:
            value = date(y or 2000, _number(match["m"]), _number(match["d"]))
        except (ValueError, TypeError):
            continue
        if y is None or 1900 <= y <= 2100:
            yield match[0], value.isoformat() if y is not None else value.isoformat()[5:]


def _date_matches(actual, value):
    return actual == value or len(value) == 5 and actual[5:] == value


def _canonical_date(value):
    value = value.strip().translate(_DATE_DIGITS)
    if match := re.fullmatch(r"(\d{4})[年/-](\d{1,2})[月/-](\d{1,2})日?", value):
        try:
            return date(*map(int, match.groups())).isoformat()
        except ValueError:
            return value
    if match := re.fullmatch(r"(\d{1,2})[月/-](\d{1,2})日?", value):
        return f"{int(match[1]):02}-{int(match[2]):02}"
    return value


def _normalized_city(value):
    text = unicodedata.normalize("NFKC", value).casefold().replace("臺", "台")
    return re.sub(r"[^\w\u3400-\u9fff]", "", text)


def _price_matches(check, amount):
    try:
        return float(check.value) == amount
    except ValueError:
        return False


def _fingerprint(record):
    return sha256(json.dumps(record, ensure_ascii=False, sort_keys=True).encode()).digest()


@dataclass(frozen=True)
class Source:
    event_id: str
    field: str
    text: str


class CandidatePacket:
    def __init__(self, question, events, ranked, trips, *, excluded=(), clues=(), reference_hint=""):
        self.events = events
        self.trips = trips
        self.dates = list(_dates(question))
        trip_ids = {tid for tid, t in trips.items() if len(t["name"]) >= 3 and t["name"] in question}
        ordered = list(dict.fromkeys(ranked))
        reserved = {eid for eid, event in events.items() if event.get("trip_id") in trip_ids or any(
            _date_matches(event["date"], value) for _, value in self.dates
        )}
        # Unindexed scope records remain eligible. No unranked unrelated records are substituted.
        preferred = [eid for eid in ordered if eid in reserved]
        preferred.extend(sorted(reserved.difference(ordered, excluded)))
        selected = list(dict.fromkeys(preferred + ordered))[:10]
        self.selected = {eid: events[eid] for eid in selected}
        self.sources: dict[str, Source] = {}
        rows = [self._row(event) for event in sorted(
            self.selected.values(), key=lambda e: (e.get("trip_id") or "", e.get("position") or 0, e["id"])
        )]
        self.question_text = "\n".join([question, *clues])
        model_question = f"{self.question_text}\n{reference_hint}" if reference_hint else self.question_text
        self.payload = {"question": model_question, "date_coverage": [
            {"literal": span, "date": value, "records": len(ids), "provided": len(ids & self.selected.keys())}
            for span, value in self.dates
            for ids in [self.scope("day", value)]
        ], "events": rows}

    def _row(self, event):
        trip_id = event.get("trip_id")
        fields = [(key, str(event.get(key))) for key in _FIELDS]
        fields.extend(("notes", m[0]) for m in _CLAUSE.finditer(event["notes"]) if m[0].strip())
        if trip_id:
            fields.append(("trip_name", self.trips[trip_id]["name"]))
        public = []
        for field, value in fields:
            sid = f"S{len(self.sources) + 1:03d}"
            self.sources[sid] = Source(event["id"], field, value)
            public.append([sid, field, value])
        return {"event_id": event["id"], "trip_id": trip_id, "position": event.get("position"), "sources": public}

    def scope(self, scope, value):
        if scope == "owner":
            return set(self.events)
        if scope == "day":
            return {eid for eid, event in self.events.items() if _date_matches(event["date"], value)}
        if scope == "trip":
            return {eid for eid, event in self.events.items() if event.get("trip_id") == value}
        return set()


def _scalar_check(check, event):
    if check.kind == "date":
        return _date_matches(event["date"], _canonical_date(check.value))
    if check.kind == "city":
        return bool(event["city"]) and _normalized_city(event["city"]) == _normalized_city(check.value)
    if check.kind == "time_period":
        if not event["time"] or check.value not in _PERIODS:
            return False
        hour = int(event["time"].split(":")[0])
        low, high = _PERIODS[check.value]
        return low <= hour < high
    amounts = [
        n for clause in re.split(r"[。；！？\n]", event["notes"]) if not _UNSAFE_EXPENSE.search(clause)
        for match in _EXPENSE.finditer(clause)
        if (n := _number(match[1], expense=True)) is not None
    ]
    return len(amounts) == 1 and _price_matches(check, amounts[0])


def _verify(packet, response, question, checked_path):
    """Resolve only packet sources; cross-part references must already appear in the answer."""
    supplied = {}
    target_ids = set()
    for part in response.parts:
        ids = part.target_source_ids + part.context_source_ids
        if (not part.answer.strip() or not part.target_source_ids or len(set(ids)) != len(ids)
                or not set(ids) <= packet.sources.keys()):
            return "invalid_source", set()
        for sid in ids:
            source = packet.sources[sid]
            supplied[source.event_id] = packet.selected[source.event_id]
        target_ids.update(packet.sources[sid].event_id for sid in part.target_source_ids)
    if not target_ids:
        return "invalid_source", set()
    checks = []
    for part in response.parts:
        local = {packet.sources[sid].event_id for sid in part.target_source_ids + part.context_source_ids}
        for check in part.checks:
            if not check.query_span or check.query_span not in packet.question_text or check.event_id not in local:
                return "invalid_check", set()
            event = supplied[check.event_id]
            if check.kind not in _RELATIONS:
                valid = _scalar_check(check, event)
            else:
                reference = supplied.get(check.reference_id)
                valid = reference is not None and event["id"] != reference["id"] and (
                    _relation_check(check.kind, event, reference, checked_path)
                )
            if not valid:
                return "invalid_check", set()
            checks.append(check)
    for span, value in _dates(question, _LITERAL_DATE):
        if not any(c.kind == "date" and span in c.query_span
                   and _date_matches(supplied[c.event_id]["date"], value) for c in checks):
            return "missing_literal", set()
    for match in _MONEY.finditer(question):
        if not any(c.kind == "price" and match[0] in c.query_span
                   and _price_matches(c, _number(match[1])) for c in checks):
            return "missing_literal", set()
    scope = response.collection_scope
    if scope in {"day", "trip", "owner"}:
        ids = packet.scope(scope, response.scope_value)
        if not ids or not ids <= packet.selected.keys() or not target_ids <= ids:
            return "incomplete_scope", set()
    if scope == "candidate_only":
        return "incomplete_scope", set()
    return "verified", target_ids


def _relation_check(kind, event, reference, checked_path):
    if kind == "same_day":
        return event["date"] == reference["date"]
    if kind == "next_day":
        return date.fromisoformat(event["date"]) - date.fromisoformat(reference["date"]) == timedelta(days=1)
    if not event.get("trip_id") or event["trip_id"] != reference.get("trip_id"):
        return False
    if kind == "same_trip":
        return True
    return checked_path(event, reference, kind)


def _without_reference_hint_date(response, packet, hint, reference):
    """Return a validation-only copy for the known product hint provenance error."""
    if (not hint or hint in packet.question_text or response.collection_scope != "none"
            or response.scope_value or len(response.parts) != 1):
        return None
    part = response.parts[0]
    matching = [check for check in part.checks if check.query_span == hint]
    if len(matching) != 1:
        return None
    check = matching[0]
    if (check.kind, check.event_id, check.value, check.reference_id) != (
        "date", reference["id"], reference["date"], "",
    ):
        return None
    return response.model_copy(update={"parts": [part.model_copy(update={
        "checks": [remaining for remaining in part.checks if remaining is not check],
    })]})


class AdaptiveRecallB:
    def __init__(self, retrieval: TemporalRecall, generate: Callable, *, max_chars: int):
        self.retrieval = retrieval
        self.repository = retrieval.repository
        self.generate = generate
        self.max_chars = max_chars

    def has_named_event(self, owner, question):
        return any(len(event["place_name"]) >= 2 and event["place_name"] in question
                   for event in self.retrieval._events(owner, {}))

    def answer(self, owner, question, filters, context, trace):
        """Build a model packet, then verify against freshly loaded owned records."""
        started = perf_counter()
        trace["b_generation_calls"] = 0
        try:
            return self._answer(owner, question, filters, context, trace)
        finally:
            trace["b_elapsed_ms"] = round((perf_counter() - started) * 1000, 2)

    def _answer(self, owner, question, filters, context, trace):
        trips = {trip["id"]: trip for trip in self.repository.get_trips(owner)}
        events = {event["id"]: event for event in self.retrieval._events(owner, {})}
        # Trip metadata and the event listing must agree. Do not send a mixed snapshot.
        if any(e.get("trip_id") and e["trip_id"] not in trips for e in events.values()):
            return self._result(trace, "stale_source", "insufficient_evidence", "手記已更新，請再查一次。")
        allowed = [e for e in events.values() if self._allowed(e, filters)]
        rank_text = question
        clues = list(dict.fromkeys(clue for key in ("anchor_clues", "end_anchor_clues", "target_clues")
                                  for clue in filters.get(key, ())))
        if clues:
            rank_text = "\n".join([question, *clues])
        ranked, _, _, _ = self.retrieval._hybrid(owner, rank_text, allowed, depth=len(allowed))
        allowed_ids = {event["id"] for event in allowed}
        fixed = [filters.get("selected_target")]
        reference_hint = ""
        reference_event = None
        if context:
            row = events.get(context.get("event_id"))
            if row and row["version"] == context.get("version") and row["id"] in allowed_ids:
                fixed.append(row["id"])
                if context.get("recall_selected"):
                    reference_hint = f"追問參照的足跡：{row['place_name']}（{row['date']}）"
                    if context.get("trip_id") == row.get("trip_id") and row.get("trip_id"):
                        reference_event = row
        end = filters.get("end_anchor_context")
        if end and end["event_id"] in allowed_ids and events[end["event_id"]]["version"] == end["version"]:
            fixed.append(end["event_id"])
        ordered = [eid for eid in fixed if eid in allowed_ids] + [entry[0]["id"] for entry in ranked]
        packet = CandidatePacket(question, events, ordered, trips, excluded=events.keys() - allowed_ids,
                                 clues=clues, reference_hint=reference_hint)
        if not packet.selected:
            return self._result(trace, "empty_packet", "insufficient_evidence", "找不到足以核對這個問題的足跡。")
        if len(json.dumps(packet.payload, ensure_ascii=False)) > self.max_chars:
            return self._result(trace, "packet_limit", "needs_clarification", "可以先指定一趟旅程或一天嗎？")
        begun = perf_counter()
        trace["b_generation_calls"] = 1
        try:
            output = self.generate(packet.payload)
            if isinstance(output, tuple):
                output, trace["b_token_usage"] = output
            response = Response.model_validate(output)
        except (ValidationError, ValueError, RuntimeError) as exc:
            trace["b_generation_error"] = type(exc).__name__
            return self._result(trace, "generation_failed", "unavailable", "AI 暫時無法回答，請稍後再試。")
        finally:
            trace["b_generation_ms"] = round((perf_counter() - begun) * 1000, 2)
        if response.status != "supported_proposal":
            if response.parts:
                return self._result(trace, "invalid_nonanswer", "insufficient_evidence", "目前無法核對答案。")
            if response.status == "needs_clarification":
                candidates = [{"event": event} for event in packet.selected.values()
                              if self._current(owner, event, trips)]
                return self._result(trace, response.status, "needs_clarification",
                                    "你還記得日期、地點，或是哪一趟旅行嗎？", candidates=candidates)
            message = ("已核對的紀錄沒有足夠資料回答你問的細節。" if response.status == "missing_fact"
                       else "目前找到的足跡不足以確認答案。")
            return self._result(trace, response.status, "insufficient_evidence", message)

        cited = {packet.sources[sid].event_id for part in response.parts
                 for sid in part.target_source_ids + part.context_source_ids if sid in packet.sources}
        if not all(self._current(owner, packet.selected[eid], trips) for eid in cited):
            return self._result(trace, "stale_source", "insufficient_evidence", "引用的足跡已更新，請再查一次。")
        details, proofs = {}, {}

        def checked_path(event, reference, kind):
            tid = event["trip_id"]
            if tid not in details:
                details[tid] = self.retrieval._path_detail(owner, tid)
            detail = details[tid]
            proof = self._path(detail, event, reference, kind)
            if proof:
                proofs[event["id"]] = proof
            return proof is not None

        outcome, targets = _verify(packet, response, question, checked_path)
        trace["b_research_outcome"] = outcome
        if outcome != "verified":
            trace["b_prior_product_outcome"] = outcome
            if outcome == "invalid_check" and reference_event is not None:
                intent = classify_temporal_recall(question)
                if intent.task in {"adjacent", "exact_hop"} and intent.anchor:
                    proposal = _without_reference_hint_date(response, packet, reference_hint, reference_event)
                    if proposal is not None:
                        checked, draft_targets = _verify(packet, proposal, question, checked_path)
                        if checked == "verified" and len(draft_targets) == 1 and all(
                            eid != reference_event["id"] and packet.selected[eid].get("trip_id") ==
                            reference_event["trip_id"] for eid in draft_targets
                        ):
                            recovered = self._recover(owner, packet, proposal, question, filters, context, cited,
                                                      trace, ordinal=intent)
                            if recovered:
                                trace["b_recovery_trigger"] = "reference_hint_date"
                                return recovered
            if outcome == "incomplete_scope" and response.collection_scope == "candidate_only":
                recovered = self._recover(owner, packet, response, question, filters, context, cited, trace)
                if recovered:
                    return recovered
            if outcome in {"incomplete_scope", "missing_literal"}:
                return self._result(trace, outcome, "needs_clarification", "可以再確認要查的日期或旅程範圍嗎？")
            return self._result(trace, outcome, "insufficient_evidence", "目前無法核對答案與引用的足跡。")
        answer = "\n".join(p.answer.strip() for p in response.parts)
        # Product publication check. The research verifier accepts a broad `after` check.
        intent = classify_temporal_recall(question)
        if intent.task in {"adjacent", "exact_hop"} and intent.anchor:
            anchors = [event for event in allowed if event["place_name"] and
                       normalize_hint(event["place_name"]) in intent.anchor]
            if len(anchors) > 1:
                return self._result(trace, "ordinal_anchor_ambiguous", "needs_clarification",
                                    "你指的是哪一天或哪一趟旅程的足跡？")
            if anchors:
                anchor = anchors[0]
                target = packet.selected[next(iter(targets))] if len(targets) == 1 else None
                direction = "after" if intent.direction == "next" else "before"
                if (anchor["id"] not in cited or not target or not anchor["trip_id"]
                        or target["trip_id"] != anchor["trip_id"]
                        or intent.same_day and target["date"] != anchor["date"]
                        or not checked_path(target, anchor, direction)
                        or proofs[target["id"]].hops != intent.hop):
                    trace["b_prior_product_outcome"] = "ordinal_unverified"
                    if target and response.collection_scope == "none":
                        recovered = self._recover(owner, packet, response, question, filters, context, cited, trace,
                                                  ordinal=intent)
                        if recovered:
                            return recovered
                    return self._result(trace, "ordinal_unverified", "insufficient_evidence",
                                        "目前無法用已記錄的足跡確認這個站次。")
                if intent.attribute is None and not intent.condition:
                    # Publish the verified location even if the draft text disagrees with its citation.
                    order = "往後" if intent.direction == "next" else "往前"
                    answer = f"從「{anchor['place_name']}」{order}數第 {intent.hop} 站是「{target['place_name']}」。"
        if filters.get("selected_target") and filters["selected_target"] not in targets:
            return self._result(trace, "selected_target_mismatch", "needs_clarification",
                                "目前的答案與你選的足跡不一致，可以再確認一次嗎？")
        if response.collection_scope in {"owner", "trip", "day"}:
            fresh = {e["id"]: e for e in self.retrieval._events(owner, {})}
            if not self._scope_current(packet, response, fresh):
                return self._result(trace, "stale_scope", "insufficient_evidence", "這段手記已更新，請再查一次。")
        items = [{"event": event, **({"temporal_evidence": proofs[eid]} if eid in proofs else {})}
                 for eid, event in packet.selected.items() if eid in cited]
        return self._result(trace, outcome, "answered", answer,
                            items=items, candidates=[item for item in items if item["event"]["id"] in targets],
                            complete=response.collection_scope in {"owner", "trip", "day"})

    def _recover(self, owner, packet, response, question, filters, context, cited, trace, *, ordinal=None):
        """Product-only recovery for fully matched wording and independently verified NEXT data."""
        if not self.retrieval.graph_available or any(filters.get(key) for key in (
            "anchor_clues", "end_anchor_clues", "target_clues", "end_anchor_context",
        )):
            return None
        match = _RECOVERY_QUERY.fullmatch(normalize_hint(question).rstrip("?。"))
        if not match:
            return None
        request, relation = match["request"], match["relation"]
        name = (match["depart"] or match["leave"] or match["named"]).strip()
        direction = "prev" if relation == "之前" or (relation == "的" and request.startswith(("上", "前"))) else "next"
        if ordinal:
            stop = _RECOVERY_STOP.fullmatch(request)
            if not stop or direction != ordinal.direction or (
                relation == "的" and stop["stop"].startswith("第")
            ) or (direction == "prev" and stop["stop"] == "下一站") or (
                direction == "next" and stop["stop"].startswith(("上", "前"))
            ):
                return None
        elif direction != "next" or relation == "的" or not _RECOVERY_DAY.fullmatch(request):
            return None

        # An event exclusion cannot disambiguate a named anchor. The confirmed trip can constrain it.
        anchors = [e for e in packet.events.values() if e.get("trip_id") and normalize_hint(e["place_name"]) == name
                   and (not filters.get("trip_id") or e["trip_id"] == filters["trip_id"])]
        if len(anchors) != 1:
            return None
        anchor = anchors[0]
        tid = anchor["trip_id"]
        if anchor["id"] not in packet.selected or not self._allowed(anchor, filters) or (
            context and context.get("recall_selected") and
            (context.get("event_id"), context.get("trip_id"), context.get("version")) !=
            (anchor["id"], tid, anchor["version"])
        ):
            return None
        detail = self.retrieval._path_detail(owner, tid)
        if not detail or detail["trip"]["id"] != tid or detail["trip"]["version"] != packet.trips[tid]["version"]:
            return None
        route = sorted(detail["events"], key=lambda event: event["position"])
        day = [event for event in route if event["date"] == anchor["date"]]
        if ordinal:
            step = 1 if direction == "next" else -1
            position = anchor["position"] + step * ordinal.hop
            targets = [event for event in route if event["position"] == position and (
                not stop["day"] or event["date"] == anchor["date"]
            )]
            if len(targets) != 1:
                return None
            scope = [anchor, *targets]
        else:
            # Certify the database's entire trip-day before looking at what Luna named as targets.
            if {event["id"] for event in day} != {
                eid for eid, event in packet.events.items() if event.get("trip_id") == tid and event["date"] == anchor["date"]
            }:
                return None
            targets = [event for event in day if event["position"] > anchor["position"]]
            scope = day
        if not targets or any(e["id"] not in packet.selected or e.get("trip_id") != tid or
                              _fingerprint(e) != _fingerprint(packet.selected[e["id"]]) for e in scope):
            return None
        target_ids = {e["id"] for e in targets}
        if filters.get("selected_target") and filters["selected_target"] not in target_ids:
            return None
        kind = "after" if direction == "next" else "before"
        proofs = [self._path(detail, event, anchor, kind) for event in targets]
        if any(not proof or proof.source != "NEXT" for proof in proofs):
            return None
        if anchor["id"] not in cited or any(
            check.kind in _GRAPH_RELATIONS and check.reference_id != anchor["id"]
            for part in response.parts for check in part.checks
        ):
            return None
        if not ordinal:
            # Reuse the research verifier for source and claim checks. The original scope declaration is preserved.
            proposal = response.model_copy(update={"collection_scope": "none"})
            outcome, draft_targets = _verify(packet, proposal, question, lambda e, a, k: self._path(detail, e, a, k))
            if outcome != "verified" or draft_targets != target_ids:
                return None
        candidates = [{"event": event, "temporal_evidence": proof} for event, proof in zip(targets, proofs, strict=True)]
        if ordinal:
            order = "往後" if direction == "next" else "往前"
            answer = f"從「{anchor['place_name']}」{order}數第 {ordinal.hop} 站是「{targets[0]['place_name']}」。"
        else:
            places = "、".join(f"「{e['place_name']}」" for e in targets)
            answer = f"離開「{anchor['place_name']}」後，當天依序去了{places}。"
        reason = "recovered_ordinal" if ordinal else "recovered_day"
        trace["b_recovery"] = {"kind": reason, "anchor_id": anchor["id"], "target_ids": [e["id"] for e in targets]}
        return self._result(trace, reason, "answered", answer, items=[{"event": anchor}, *candidates],
                            candidates=candidates, complete=not ordinal)

    @staticmethod
    def _result(trace, reason, status, message, **kwargs):
        trace["b_outcome"] = reason
        return RecallResult("adaptive_b", status, message, **kwargs)

    @staticmethod
    def _allowed(event, filters):
        return (event.get("trip_id") not in filters.get("excluded_trip_ids", ())
                and event["id"] not in filters.get("excluded_event_ids", ())
                and (not filters.get("trip_id") or event.get("trip_id") == filters["trip_id"]))

    def _current(self, owner, event, trips):
        current = self.repository.get_event(owner, event["id"])
        if not current or _fingerprint({key: current.get(key) for key in event}) != _fingerprint(event):
            return False
        tid = event.get("trip_id")
        if not tid:
            return True
        trip = self.repository.get_trip(owner, tid)
        return trip is not None and all(trip.get(k) == trips[tid].get(k) for k in ("version", "name"))

    @staticmethod
    def _scope_current(packet, response, fresh):
        scope, value = response.collection_scope, response.scope_value
        if scope == "day":
            fresh = {eid: e for eid, e in fresh.items() if _date_matches(e["date"], value)}
        elif scope == "trip":
            fresh = {eid: e for eid, e in fresh.items() if e.get("trip_id") == value}
        ids = packet.scope(scope, value)
        return ids == fresh.keys() and all(_fingerprint(fresh[eid]) == _fingerprint(packet.events[eid]) for eid in ids)

    def _path(self, detail, event, reference, kind):
        if not detail:
            return None
        delta = event["position"] - reference["position"]
        if not {"after": delta > 0, "before": delta < 0, "next": delta == 1, "previous": delta == -1}[kind]:
            return None
        lo, hi = sorted((event["position"], reference["position"]))
        step = 1 if delta > 0 else -1
        path = sorted((e for e in detail["events"] if lo <= e["position"] <= hi),
                      key=lambda e: step * e["position"])
        if (len(path) != abs(delta) + 1 or path[0]["id"] != reference["id"] or path[-1]["id"] != event["id"]
                or path[0]["version"] != reference["version"] or path[-1]["version"] != event["version"]
                or not _path_is_contiguous(path, step)):
            return None
        direction = "next" if step > 0 else "prev"
        if self.retrieval.graph_available:
            valid = _has_edges(detail, path, direction)
        else:
            edges = {(edge["from_id"], edge["to_id"]) for edge in detail["next_edges"]}
            forward = path if step > 0 else path[::-1]
            valid = all((a["id"], b["id"]) in edges for a, b in pairwise(forward))
        return _evidence(detail, path, direction, graph_available=self.retrieval.graph_available) if valid else None
