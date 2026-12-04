"""Interpret questions that explicitly ask for the order of recorded visits."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Literal

_QUOTED = re.compile(r'「[^」]*」|『[^』]*』|“[^”]*”|"[^"]*"')
_ZH_IMMEDIATE = re.compile(
    r"(?P<prev>(?:之前|以前|前面)\s*[,，]?\s*(?:我)?(?:緊接著|緊鄰|剛從|直接從|最近的一站)"
    r"|上一(?:站|處|個(?:地[方點])?|家(?:店)?)|前一(?:站|處|個(?:地[方點])?)|緊接在前)"
    r"|(?P<next>(?:之後|以後|離開(?:那裡)?後)\s*[,，]?\s*(?:我)?(?:馬上|立刻|立即)"
    r"|下一(?:站|處|個(?:地[方點])?|家(?:店)?)|下[個一]個?地[方點]|緊接(?:著|在後)?|接下來)"
)
_ZH_BROAD = re.compile(
    r"(?P<next>之後|以後|後來|(?<=離開)後|(?<=完)後|(?<=廟)後|(?<=店)後|(?<=寺)後|"
    r"(?<=那)後|(?<=行程)後|(?<=裡)後|(?<=館)後|(?<=站)後|然後|接著)"
    r"|(?P<prev>之前|以前|先前)"
)
_ZH_EXPLICIT_GO = re.compile(r"(?:走完|看完|拜完|逛完|吃完|離開)(?:那裡)?就(?=去哪|去什麼)")
_ZH_REQUEST = re.compile(
    r"^(?:(?:所以|那(?:我)?|我|還|又|再|當時|當天|後來|究竟|到底|有|是|的|"
    r"到訪|抵達|造訪|經過|停留|停在|去了?|吃了?|喝了?|買了?|看了?|住了?|玩了?|到|在|從|先|了|過|\s))*"
    r"(?P<ask>哪(?:邊|裏|裡|兒|[個一家處座筆趟天])?|什麼|何處|何地)"
)
_EN_REQUEST = re.compile(
    r"^(?P<ask>where|which|what)(?P<target>.*?)\s+"
    r"(?:did\s+(?:i|we)\s+(?:visit|go(?:\s+to)?|eat|see|stay)|came|happened|was)\s+"
    r"(?P<order>(?:immediately\s+)?(?:after|before))(?P<anchor>\s+.+)?$",
    re.IGNORECASE,
)
_EN_STOP = re.compile(
    r"^(?:and\s+)?(?:(?:what|where)\s+(?:was|is)\s+(?:the\s+)?)?"
    r"(?P<order>(?:next|previous|prior)\s+(?:stop|place))"
    r"(?:\s+(?:after|before|from)\s+(?P<anchor>.+))?$",
    re.IGNORECASE,
)
_EN_PREFIX = re.compile(
    r"^(?P<order>(?:immediately\s+)?(?:after|before))\s+(?P<anchor>[^,]+)"
    r"(?:,\s*(?P<question>(?:what|which|where)\b.+))?$",
    re.IGNORECASE,
)
_CONTEXT_REFERENCE = re.compile(
    r"^(?:that(?: place| stop)?|there|it|這裡|那裡|那邊|這一站|那一站|那個地方|該地點)$",
    re.IGNORECASE,
)
_ISO_DATE = re.compile(r"(?<!\d)(\d{4})[-年/](\d{1,2})[-月/](\d{1,2})日?(?!\d)")


@dataclass(frozen=True)
class RetrievalOptions:
    """Independent development ablations for the opt-in NEXT pipeline."""

    intent_gate: bool = True
    decompose_query: bool = True
    anchor_limit: int = 10
    rerank_anchors: bool = True
    use_edges: bool = True

    def __post_init__(self):
        if self.anchor_limit not in (5, 10, 20):
            raise ValueError("Anchor limit must be 5, 10, or 20")


@dataclass(frozen=True)
class RecallIntent:
    kind: Literal["semantic", "explicit_relation", "broad_relation"]
    direction: Literal["next", "prev"] | None = None
    anchor_query: str = ""
    target_query: str = ""
    language: Literal["zh", "en"] = "zh"


def normalize_hint(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold().replace("臺", "台").strip()


def explicit_date(value: str) -> str | None:
    """Recognize an event's stated full date; partial/approximate dates remain search cues."""
    matches = list(_ISO_DATE.finditer(value))
    if len(matches) != 1:
        return None
    match = matches[0]
    if re.search(r"左右|附近|前後|大概|大約|可能|好像|那趟|around|about", value, re.IGNORECASE):
        return None
    try:
        return date(*(int(part) for part in match.groups())).isoformat()
    except ValueError:
        return None


def mentions_anchor_name(anchor: str, name: str) -> bool:
    anchor = normalize_hint(anchor)
    name = normalize_hint(name)
    if len(name) < 2:
        return bool(name) and anchor == name
    if name.isascii():
        return bool(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", anchor))
    return name in anchor


def _anchor_text(text: str) -> str:
    return re.sub(
        r"[,，。…；;]+\s*(?:還沒到那裡(?:時|以前)?|在那(?:裡|邊)之前|"
        r"(?:到|抵達|離開)?那(?:裡|邊|次|家)?)[,，]?\s*(?:我|那我)?$",
        "",
        text,
    ).strip(" ，,。.?!！…")


def _target_text(text: str, request: re.Match | None) -> str:
    if not request:
        return ""
    tail = text[request.end() :].strip()
    return re.sub(r"(?:地點|地方|行程|景點|的店)?(?:啊|呀|嗎|呢|啦)?$", "", tail).strip()


def _english_intent(question: str, has_anchor: bool) -> RecallIntent | None:
    match = _EN_REQUEST.fullmatch(question) or _EN_STOP.fullmatch(question)
    if match is None:
        match = _EN_PREFIX.fullmatch(question)
        if match is not None and not match["question"] and not (has_anchor and _CONTEXT_REFERENCE.fullmatch(match["anchor"])):
            return None
    if match is None:
        return None
    groups = match.groupdict()
    order = match["order"].casefold()
    anchor = (groups.get("anchor") or "").strip()
    if has_anchor and _CONTEXT_REFERENCE.fullmatch(anchor):
        anchor = ""
    target = (groups.get("target") or "").strip()
    if target.casefold() in {"place", "spot", "attraction", "site", "did i go"}:
        target = ""
    direction = "prev" if any(word in order for word in ("before", "previous", "prior")) else "next"
    return RecallIntent("broad_relation" if order in {"after", "before"} else "explicit_relation",
                        direction, anchor, target, "en")


def _zh_intent(text: str, masked: str, has_anchor: bool) -> RecallIntent | None:
    # The words on their own may be diary prose. Require a question about the
    # destination in that clause or the short form ending in "next/last stop".
    matches = sorted(
        (
            (match.start(), match.end(), kind, direction)
            for pattern, kind in (
                (_ZH_IMMEDIATE, "explicit_relation"),
                (_ZH_EXPLICIT_GO, "explicit_relation"),
                (_ZH_BROAD, "broad_relation"),
            )
            for match in pattern.finditer(masked)
            for direction in ([match.lastgroup] if match.lastgroup else ["next"])
        ),
        key=lambda item: (item[2] != "explicit_relation", -item[0]),
    )
    for start, end, kind, direction in matches:
        remaining = masked[end:].lstrip(" ，,")
        tail = re.split(r"[,，。;；?!]", remaining, maxsplit=1)[0].strip()
        request = _ZH_REQUEST.match(tail)
        short_form = kind == "explicit_relation" and not remaining.strip(" ?!。")
        if not request and not short_form:
            continue
        anchor = _anchor_text(text[:start])
        if has_anchor and _CONTEXT_REFERENCE.fullmatch(anchor):
            anchor = ""
        if not anchor and not has_anchor and kind == "broad_relation":
            continue
        return RecallIntent(kind, direction, anchor, _target_text(tail, request))
    return None


def classify_recall_intent(query: str, *, has_anchor: bool = False) -> RecallIntent:
    """Classify the requested relationship, ignoring order words quoted as diary evidence."""
    text = unicodedata.normalize("NFKC", query).strip()
    masked = _QUOTED.sub(lambda match: " " * len(match[0]), text)
    return (
        _english_intent(masked.rstrip("?! ."), has_anchor)
        or _zh_intent(text, masked, has_anchor)
        or RecallIntent("semantic")
    )
