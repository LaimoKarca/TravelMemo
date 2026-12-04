"""Evidence checks for the candidate assistant path."""

import datetime
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

from backend.travel.locations import location_reference

_DATE = re.compile(
    r"(?<!\d)(?:(?P<iso_year>20\d{2})[-/](?P<iso_month>\d{1,2})[-/](?P<iso_day>\d{1,2})"
    r"|(?:(?P<year>20\d{2})年\s*)?(?P<month>\d{1,2})月\s*(?P<day>\d{1,2})[日號])(?!\d)"
)
_TIME = re.compile(
    r"(?<!\d)(?P<clock>[01]?\d|2[0-3]):(?P<minute>[0-5]\d)(?!\d)"
    r"|(?P<period>上午|下午|凌晨|傍晚|晚上|中午)?\s*"
    r"(?P<hour>[01]?\d|2[0-3])點(?:(?P<half>半)|(?P<minutes>[0-5]?\d)分)?(?![鐘到\d])"
)
_CITY = re.compile(
    "台北|新北|台中|台南|高雄|基隆|桃園|新竹|苗栗|彰化|南投|雲林|嘉義|屏東|"
    "宜蘭|花蓮|台東|澎湖|金門|連江|東京|大阪|京都|福岡|沖繩"
)
_CITY_CONSTRAINT = re.compile(rf"(?:在|去過|到過|到|從|位於)\s*({_CITY.pattern})")
_CITY_CLAIM = re.compile(rf"(?:在|前往|位於|到了|去的是|located in)\s*({_CITY.pattern})")
_SINGLE_PLACE = re.compile(r"(?:哪(?:一)?[個座家間裡站兒邊]|何處|where did|which (?:place|stop|shop))", re.IGNORECASE)
_MULTIPLE = re.compile(r"(?:哪些|列出|所有|幾[個間家座]|which places|all (?:the |my )?)", re.IGNORECASE)
_ADDRESS = re.compile(r"(?:地址(?:是|呢|？|\?|$)|Google Maps|map link|what is (?:the )?address)", re.IGNORECASE)
_DATE_ASK = re.compile(r"(?:哪(?:一)?[日天]|日期|什麼時候|what date|which day|when did)", re.IGNORECASE)
_TIME_ASK = re.compile(r"(?:幾點|什麼時間|what time)", re.IGNORECASE)
_TOPICS = (
    (re.compile(r"廟|拜拜|求姻緣|月老|寺"), re.compile(r"廟|拜拜|求姻緣|月老|寺|宗教")),
    (re.compile(r"咖啡|手沖|冷萃"), re.compile(r"咖啡|手沖|冷萃|拿鐵")),
    (re.compile(r"火鍋|涮肉"), re.compile(r"火鍋|涮肉|鍋物|涮鍋")),
)


def normalized(text) -> str:
    return unicodedata.normalize("NFKC", str(text or "")).casefold().replace("臺", "台")


def _dates(text: str) -> set[tuple[int | None, int, int]]:
    dates = set()
    for date in _DATE.finditer(normalized(text)):
        year = date["iso_year"] or date["year"]
        month = int(date["iso_month"] or date["month"])
        day = int(date["iso_day"] or date["day"])
        try:
            datetime.date(int(year or "2000"), month, day)
        except ValueError:
            continue
        dates.add((int(year) if year else None, month, day))
    return dates


def _matches_date(requested: tuple[int | None, int, int], observed: tuple[int | None, int, int]) -> bool:
    return requested[1:] == observed[1:] and (requested[0] is None or requested[0] == observed[0])


def _times(text: str) -> set[tuple[int, int]]:
    values = set()
    for match in _TIME.finditer(normalized(text)):
        hour = int(match["clock"] or match["hour"])
        if match["period"] in {"下午", "傍晚", "晚上", "中午"} and hour < 12:
            hour += 12
        if match["period"] in {"凌晨", "上午"} and hour == 12:
            hour = 0
        minute = 30 if match["half"] else int(match["minute"] or match["minutes"] or 0)
        values.add((hour, minute))
    return values


def _explicit_constraint(question: str, events: tuple[dict, ...]) -> tuple[str, tuple[int | None, int, int] | None]:
    cities = set(_CITY_CONSTRAINT.findall(question))
    city = next(iter(cities)) if len(cities) == 1 else ""
    dates = _dates(question)
    if not cities:
        # Also recognize literal journal locality names outside the usual Taiwan/Japan list.
        existing = sorted(
            {normalized(event.get("city")) for event in events} - {""}, key=lambda value: (-len(value), value)
        )
        city = next((value for value in existing if len(value) >= 2 and f"在{value}" in question), "")
    return city, next(iter(dates)) if len(dates) == 1 else None


def _is_named(question: str, event: dict) -> bool:
    place = normalized(event.get("place_name")).strip()
    return len(place) >= 2 and place in question


def _required_field(question: str) -> str:
    if _ADDRESS.search(question):
        return "address"
    if _TIME_ASK.search(question):
        return "time"
    return "date" if _DATE_ASK.search(question) else ""


def _has_field(event: dict, field: str) -> bool:
    if not field:
        return True
    if field == "address":
        location = location_reference(event)
        return bool(location["address"] or location["map_url"])
    return bool(event.get(field))


def has_requested_field(question: str, event: dict) -> bool:
    return _has_field(event, _required_field(normalized(question)))


@dataclass(frozen=True)
class EvidenceSelection:
    ids: frozenset[str]
    reason: str | None = None
    correction_id: str | None = None


def select_factual_candidates(question: str, events: Iterable[dict]) -> EvidenceSelection:
    """Respect explicit fields and keep uncertainty distinct from an empty evidence set."""
    q = normalized(question)
    records = tuple(events)
    city, requested_date = _explicit_constraint(q, records)
    named = tuple(record for record in records if _is_named(q, record))
    eligible = tuple(
        record for record in named or records
        if (not city or city in normalized(record.get("city")))
        and (not requested_date or any(
            _matches_date(requested_date, date) for date in _dates(str(record.get("date", "")))
        ))
    )
    if not eligible:
        # A recorded date/city can refute an exact, uniquely identified premise.
        # Absence on its own is not proof that a visit did not occur.
        if len(named) == 1:
            record = named[0]
            observed_dates = _dates(str(record.get("date") or ""))
            observed_city = normalized(record.get("city"))
            conflicting_city = city and observed_city and city not in observed_city
            conflicting_date = requested_date and observed_dates and not any(
                _matches_date(requested_date, date) for date in observed_dates
            )
            if conflicting_city or conflicting_date:
                return EvidenceSelection(frozenset({record["id"]}), "corrected_premise", record["id"])
        return EvidenceSelection(frozenset(), "missing_explicit_constraints")

    if not _MULTIPLE.search(q) and (_SINGLE_PLACE.search(q) or named):
        plausible = named
        if not plausible:
            compatible = next((pattern for cue, pattern in _TOPICS if cue.search(q)), None)
            if compatible and (city or requested_date):
                plausible = tuple(
                    record for record in eligible
                    if compatible.search(normalized(" ".join(
                        str(record.get(field) or "") for field in ("place_name", "category", "notes")
                    )))
                )
                # If an expressed qualifier is recorded, use it to distinguish
                # the matching visits before asking the user for more detail.
                for clue in ("月老", "求姻緣", "平安", "冷萃", "拿鐵"):
                    if clue in q:
                        matching = tuple(
                            event for event in plausible
                            if clue in normalized(f"{event.get('place_name')} {event.get('notes')}")
                        )
                        plausible = matching or plausible
        if len({record["id"] for record in plausible} & {record["id"] for record in eligible}) > 1:
            return EvidenceSelection(frozenset(), "multiple_matching_visits")

    required_field = _required_field(q)
    filled = frozenset(record["id"] for record in eligible if _has_field(record, required_field))
    return EvidenceSelection(filled, None if filled else "missing_required_field")


def reported_values_supported(
    question: str, content: str, events: Iterable[dict], supplied_evidence: Iterable[str],
) -> bool:
    """Validate literal date, time, and city claims that can be mechanically matched."""
    q = normalized(question)
    answer = normalized(content)
    records = tuple(events)
    supported = "\n".join(supplied_evidence)
    answer_dates = _dates(answer)
    supported_dates = _dates(supported)
    if any(
        not any(_matches_date(value, source) for source in supported_dates)
        for value in answer_dates
    ):
        return False
    if _TIME_ASK.search(q) and not _times(answer):
        return False
    if _DATE_ASK.search(q) and not answer_dates:
        return False
    if _times(answer) - _times(supported):
        return False
    answer_cities = set(_CITY_CLAIM.findall(answer))
    if answer_cities and any(city not in normalized(supported) for city in answer_cities):
        return False
    if _SINGLE_PLACE.search(q) and not _MULTIPLE.search(q):
        return any(_is_named(answer, record) for record in records)
    return True


def reported_relation_supported(content: str, anchor: dict, target: dict, direction: str) -> bool:
    """Reject explicit reversed or incompatible date-relationship claims."""
    answer = normalized(content)
    target_name = normalized(target.get("place_name"))
    anchor_name = normalized(anchor.get("place_name"))
    if not target_name or not anchor_name:
        return False
    t, a = re.escape(target_name), re.escape(anchor_name)
    opposite_stop = r"上一站|前一站|previous stop" if direction == "next" else r"下一站|next stop"
    opposite_time = r"之前|以前|before" if direction == "next" else r"之後|以後|after"
    if re.search(rf"(?:{opposite_stop})[\s是為：:]+{t}|{t}[^。!?]{{0,12}}(?:在\s*{a}\s*(?:{opposite_time})|{a}的(?:{opposite_stop}))", answer):
        return False
    if re.search(rf"{t}[^.!?]{{0,12}}(?:{opposite_time})\s+{a}", answer):
        return False

    anchor_date = _dates(str(anchor.get("date") or ""))
    target_date = _dates(str(target.get("date") or ""))
    if len(anchor_date) != 1 or len(target_date) != 1:
        return True
    a_date, t_date = next(iter(anchor_date)), next(iter(target_date))
    if a_date[0] is None or t_date[0] is None:
        return True
    days = (datetime.date(*t_date) - datetime.date(*a_date)).days
    for term, expected in ((r"同一天|同日|same day", 0), (r"隔天|翌日|the next day", 1), (r"前一天|the day before", -1)):
        if re.search(term, answer) and days != expected:
            return False
    return True
