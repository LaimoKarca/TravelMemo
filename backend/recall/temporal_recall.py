"""Owner-scoped temporal recall shared by search and conversation."""

import logging
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal
from itertools import pairwise
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.retrieval.directional_retrieval import mentions_anchor_name, normalize_hint
from backend.retrieval.embedding import event_to_passage_text
from backend.recall.recall_expansion import fuse_rankings
from backend.retrieval.service import compute_rrf
from backend.retrieval.store import BM25Index, mixed_language_tokenize, passes_filters
from backend.travel.store import Neo4jTravelRepository

HOP_LIMIT = 8
logger = logging.getLogger(__name__)
_QUOTES = re.compile(r'「[^」]*」|『[^』]*』|“[^”]*”|"[^"]*"')
_DATE = re.compile(r"(?<!\d)(\d{4})\s*[-/年]\s*(\d{1,2})\s*[-/月]\s*(\d{1,2})(?:\s*日)?(?!\d)")
_TIME = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)")
_SPOKEN_CLOCK = re.compile(
    r"(?P<left_period>凌晨|上午|早上|下午|晚上)?\s*(?P<left>[一二兩三四五六七八九十\d]+)\s*點(?P<left_half>半)?"
    r"\s*(?:到|至|~|–)\s*(?P<right_period>凌晨|上午|早上|下午|晚上)?\s*(?P<right>[一二兩三四五六七八九十\d]+)\s*點(?P<right_half>半)?"
)
_REL = re.compile(
    r"之後|以後|之前|以前|後來|後面(?=\s*第)|(?<=離開)後|(?<=完)後|(?<=[廟店寺處站館])後"
    r"|(?<![午最前今])後(?=\s*(?:[,，的我第哪還緊去才有吃看]|好像))"
    r"|(?<=[廟宮店寺處站館海山展道])前(?=\s*[,，的我第哪還緊去才有吃看])|\b(?:after|before)\b",
    re.IGNORECASE,
)
_NEAR = re.compile(r"下一站|下一處|上一站|上一處|前一站|緊接(?:著|在後|在前)?|\b(?:next|previous) (?:stop|visit)\b", re.IGNORECASE)
_ORDINAL = re.compile(r"第\s*([一二兩三四五六七八九十\d]+)\s*(?:站|處|個足跡|筆足跡)|\b(\d+)(?:st|nd|rd|th) (?:stop|visit)\b|再(?:往後)?(?:走|數)\s*([一二兩三四五六七八九十\d]+)\s*站", re.IGNORECASE)
_FIRST = re.compile(r"第[一1](?:次|筆|家|間|個)|最早一|最近一(?:次|家|間|筆)|\b(?:first|nearest)\b", re.IGNORECASE)
_ALL = re.compile(r"哪些|哪幾|幾個地方|全部|所有|每一[家間筆]|\b(?:all|which places|which restaurants)\b", re.IGNORECASE)
_DAY = re.compile(r"那[一]?天|當[日天晚]|那晚|同[一]?[日天]|\b(?:that|same) day\b", re.IGNORECASE)
_OTHER = re.compile(r"另[外一]*[趟次]|其他旅程|其他[本趟]手記|別的旅程|不同旅程|跨旅程|\b(?:another|other|different) trip\b", re.IGNORECASE)
_SIMILAR = re.compile(r"類似|相似|同款|一樣|\b(?:similar|same)\b", re.IGNORECASE)
_REVISIT = re.compile(r"同一[家間處]|又去|再去|還去過|也(?:有)?去過|重訪|\b(?:same place|same venue|revisit)\b", re.IGNORECASE)
_AGGREGATE = re.compile(r"統計|分組|分別幾|各有幾|(?:有|共|了|是)幾(?:站|筆|次|家|個)|幾(?:家|間|筆)(?:餐廳|咖啡|足跡)|最(?:貴|便宜)|比較|加總|平均|\b(?:how many|count|compare|cheapest|most expensive)\b", re.IGNORECASE)
_CONTEXT = re.compile(
    r"(?:去完|拜完|逛完|走完|看完|吃完|離開)?(?:那|那天|那裡|那邊|那次|那一站|那個地方|這裡|該地點"
    r"|那(?:一)?[間座家處](?:寺廟|寺院|廟|店|餐廳|餐館|咖啡廳|店家|地方|碼頭)|that|there|it)",
    re.IGNORECASE,
)
_MEAL_SPECIALTY = re.compile(r"火鍋|拉麵")
_RELATIVE_WINDOW = re.compile(
    r"\d+\s*(?:小時|天|週|個月)(?:內|以[內前後])|[一二兩三四五六七八九十]+(?:小時|天|週|個月)(?:內|以[內前後])"
    r"|\bwithin\s+\w+\s+(?:hours?|days?|weeks?|months?)\b",
    re.IGNORECASE,
)
_ANCHOR_OFFSET = re.compile(r"(?:\d+|[一二兩三四五六七八九十半]+)\s*(?:分鐘|小時|天|週|個月)\s*$")
_PAST_PREFIX = re.compile(r"^(?:我(?:們)?(?:記得|好像)?|印象中?)?\s*(?:以前|先前|之前)[,，\s]*")
_CONDITIONS = {
    "meal": ((r"吃飯|用餐|吃(?:了|過|到)?(?:什麼|東西|哪些(?:東西|菜)|[哪幾]+[家間])|吃[早午晚]餐"
             r"|正餐|吃(?:了)?一餐|點了什麼|火鍋|拉麵|餐廳|餐館|小吃|早餐|午餐|晚餐|美食"
             r"|\b(?:meal|restaurant|dinner|lunch|breakfast|eat)\b"),
             {"美食", "餐廳", "餐飲", "用餐", "小吃", "美食餐飲", "飲食", "food", "meal", "restaurant"}),
    "coffee": (r"咖啡|\b(?:coffee|caf[eé])\b", {"咖啡", "咖啡廳", "coffee", "cafe"}),
    "shopping": (r"購物|買(?:東西|伴手禮)|逛街|\bshopping\b", {"購物", "血拼", "shopping"}),
    "culture": (r"展覽|美術館|博物館|藝文|文化|\b(?:museum|exhibition)\b", {"文化", "藝文", "博物館", "culture", "museum"}),
}
_AMOUNT = re.compile(r"(?P<unit>每人|每份|總計|共)\s*[:：]?\s*(?P<currency>NT\$|TWD|USD|US\$|JPY)\s*(?P<amount>\d+(?:,\d{3})*(?:\.\d+)?)", re.IGNORECASE)
_ASK_DISH = re.compile(r"(?<!要)(?:吃|點)(?:了|過|到)?(?:什麼|哪些(?:東西|菜))|(?:有|吃到|點到)哪幾道菜")
_ASK_PRICE = re.compile(r"多少錢|(?:花了?|結帳|付了?)多少|(?:金額|價格|價錢)(?:是)?多少|多少元")
_DISH_NOTE = re.compile(
    r"(?:^|[。；！？;!?\n])\s*(?:[早午晚]餐[，,:：\s]*)?(?:我(?:們)?\s*)?"
    r"(?:先|只|還|也)?(?:點|吃|喝)了"
    r"(?!\s*(?:一些(?:東西|食物)|東西|不少|一頓|一餐|幾樣(?:東西|食物)|什麼))[^。；！？;!?\n]{2,100}"
    r"(?=$|[。；！？;!?\n])"
)
_DISH_UNCERTAIN = re.compile(r"沒(?:有)?(?:點|吃|上菜|送上)|不確定|不知道|售罄|賣完|點不到")
_MONEY = (
    r"(?:\d+(?:,\d{3})*(?:\.\d+)?\s*(?:元|日圓|日元|美元|歐元)"
    r"|(?:NT\$|TWD|USD|US\$|JPY)\s*\d+(?:,\d{3})*(?:\.\d+)?)"
)
_PRICE_NOTE = re.compile(
    r"(?:^|[。；！？;!?\n])\s*(?P<statement>(?:我(?:們)?|[一二兩三四五]人)?\s*(?:吃完|最後|離開前)?\s*"
    rf"(?:花了|結帳|總共|付了|一碗|每碗|每人|每份)\s*[:：]?\s*{_MONEY}[^。；！？;!?\n]{{0,100}})"
    r"(?=$|[。；！？;!?\n])",
    re.IGNORECASE,
)
_CITY = re.compile(r"(?<![市縣])(台北|新北|基隆|桃園|新竹|苗栗|台中|彰化|南投|雲林|嘉義|台南|高雄|屏東|宜蘭|花蓮|台東|澎湖|金門|連江)(?:市|縣)?")
_CONFIRM = re.compile(r"是不是|是否|有沒有|對嗎|嗎[？?]?$")
_UNCERTAIN_PREMISE = re.compile(r"我以為|印象中是|好像(?:是|在)|記得好像")
_HEDGED_CITY = re.compile(r"(?:好像|可能|應該|印象中)[是有在去過 ]{0,5}$")
_ASK_PLACE = re.compile(r"哪[裡裏邊]|哪(?:一)?[家間座個片處]|(?:叫|是)什麼(?:名字)?")
_CUE_PREFIX = re.compile(r"^(?:我(?:們)?|記得|好像|當時|那天|那次|有次|有一回|曾(?:經)?|還(?:有)?|\s)+")
_ACTIVITIES = {"求姻緣": r"拜(?:完|過|了)?月老|求(?:過|了)?姻緣|求紅線|姻緣|月老",
               "海岸觀察": r"(?:海邊|海岸|沿岸|濕地|潮間帶).{0,12}(?:觀察|看鳥|賞鳥)|觀察海鳥|海邊觀察",
               "回程": r"回程|返程|回(?:到)?[^。；，]{0,10}車站"}
_ACTIVITY_EVIDENCE = {
    "海岸觀察": re.compile(r"(?:潮間帶|濕地|岸邊).{0,30}(?:海鳥|白鷺|看鳥|賞鳥)|(?:白鷺|海鳥).{0,20}(?:潮間帶|掠過)"),
    "回程": re.compile(r"搭(?:車|火車|巴士|公車)回|返抵|返回市區"),
}
_AFTER_END = re.compile(
    r"^(?P<lower>.+?)(?:之後|以後|後)[、，,；;]\s*(?:在|到|去)?(?P<upper>[^，,；;。]{2,65}?)"
    r"(?:之前|以前|前)(?:[、，,；;]\s*|\s+)(?P<target>.+)$"
)
_BEFORE_END = re.compile(
    r"^(?:在)?(?P<lower>[^，,。；;]+?)[、，,；;]\s*(?:還沒(?:有)?|尚未|還未)(?:到|去)?"
    r"(?P<upper>[^，,；;。]{2,65}?)(?:之前|以前|時)?[、，,；;]\s*(?P<target>.+)$"
)
_BETWEEN = re.compile(
    r"^(?:我(?:記得)?\s*)?在(?P<lower>[^，,。；;]+?)(?:和|與|到)(?P<upper>[^，,。；;]+?)之間[，,、\s]*(?P<target>.+)$"
)
_NESTED_RANGE = re.compile(r"^\s*從[^，,。；;]{2,45}(?:到|至)[^，,。；;]{2,45}[，,、]")
_COMPOUND_REVISIT = re.compile(r"[？?。；;]\s*(?:如果|若|另外)(?:有)?(?:再回|又回|重訪|再去).*(?:哪|想知道)")
_CULTURE_VENUE = re.compile(r"文化館|文物館|資料館|展館|美術館|博物館|藝文館|文物室|地方文化")
_TEMPLE = re.compile(r"[廟寺宮庵]|祠堂|神社")
_PARTIAL_ANCHOR_DAY = re.compile(r"([一二兩三四五六七八九十\d]{1,3})月([一二兩三四五六七八九十\d]{1,3})(?:日|號)")
_TRIP_DAY = re.compile(r"第([一二兩三四五六七八九十\d]{1,3})天")
_GENERIC_TOKENS = {
    "哪裡", "哪間", "哪家", "哪個", "什麼", "足跡", "記得", "好像", "在哪", "現在", "我們", "後來",
    "當時", "那天", "是哪", "去了", "第一次", "之後", "之前", "麻煩", "地方", "一間", "一個", "這間",
    "可以", "想起", "景點",
}
_IDENTITY_CLAUSE = re.compile(
    r"(?:你知道|想不起|忘了|是哪)[^。！？?]{0,36}(?:哪[一家間座個條處段裡]|叫什麼|在哪)"
    r"|(?:那|這)(?:[一間家座條段個張]|[個座段][^，,]{0,8})[^，,。]{0,28}(?:叫什麼|是在哪|是哪)",
)
_CLUE_PATTERNS = (
    r"火鍋|涮涮鍋", r"很貴|偏高|不划算|不太值得",
    r"普通|一般般|平平|失望", r"下雨|雨勢|躲雨|雨天|大雨",
    r"寺廟|廟宇|廟|宮廟", r"海景|海邊|海岸",
)
_HOT_DRINK = re.compile(r"熱(?:飲|茶|紅茶|綠茶|烏龍茶|咖啡|可可|奶茶|薑茶|拿鐵)")
_STRUCTURED_CONDITIONS = {
    "hot_drink": (rf"喝[^，。]{{0,5}}(?:{_HOT_DRINK.pattern})", set()),
    "rest": (r"歇腳|找.{0,8}地方休息|坐下來休息", set()),
}
_ASK_FOLLOWING = re.compile(r"還(?:有)?(?:去|做|參觀)|去(?:了|過)?哪(?:裡|裏|邊)")
_FOLLOWING_FIRST = re.compile(r"接著\s*先去|之後\s*先去|後來\s*先去")
_ANCHOR_ACTIONS = tuple(map(re.compile, (
    r"寄(?:放|存|物)|行李寄存", r"泡(?:過)?湯|泡(?:了)?溫泉", r"露營|營地",
    r"散步|步行|走步道", r"看(?:過|了)?展|參觀.{0,8}展覽",
)))
_NEGATED_ACTION = re.compile(r"沒(?:有)?|未能|尚未|取消|沒去成|不確定|不知道")
_FUZZY_QUESTION = re.compile(r"好像|記得|印象中|忘了|似乎|哪[間家個座]|哪[裡裏]")
_STRUCTURED_ATTRIBUTES = {
    "date": r"哪一天|哪一晚|哪(?:個|天的)日期|幾月幾日",
    "city": r"哪(?:一)?[座個]城市|哪[個]縣市",
    "activity": r"在做什麼|哪種活動",
    "volume": r"多大杯|多少(?:毫升|容量)|(?:多大|多少)的?容量|容量(?:多大|多少)",
    "drink": (r"喝(?:了|的|的是|過)?什麼|(?:哪種|什麼)(?:飲品|飲料|茶)"
              r"|(?:茶|飲品|飲料|咖啡)[^。？?，,]{0,10}(?:什麼種類|哪(?:一)?種)|喝了?哪(?:一)?種"),
    "experience": r"哪個片段|有哪些細節",
}
_ATTRIBUTE_LABELS = {
    "dish": "餐點", "price": "金額", "date": "日期", "city": "城市", "activity": "活動類別",
    "volume": "容量", "drink": "飲品種類", "experience": "心得",
}
_DRINK_SOURCE = re.compile(
    r"(?:點|喝)(?:了|的是|過|一杯)[^，,。；！？;!?\n]{0,36}"
    r"(?:烏龍|紅茶|綠茶|青草茶|花茶|普洱|拿鐵|咖啡|奶茶|可可|果汁|氣泡水|豆漿|酸梅湯|熱飲|熱茶)"
)
_DRINK_NEGATIVE = re.compile(r"(?:沒有?|未能?|本想|想要|差點|不想|拒絕)[^，,。；]{0,4}(?:喝|點)|售罄|點不到|不確定|不知道")
_VOLUME_SOURCE = re.compile(r"(?<!\d)\d+\s*(?:毫升|mL|ml)(?!\w)|[大中小]杯")
_SECOND_BOUNDARY = re.compile(r"[^，。]{2,30}(?:之前|以前|前)的?第[一二兩三四五六七八九十\d]+\s*(?:站|處|筆)")
_SUBJECTIVE_RANGE = re.compile(r"(?:能|會)?讓[^。？?]{0,28}(?:放慢步調|不匆忙|慢下來|更放鬆|以[^。？?]{1,12}的節奏)")


class TemporalStep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str
    place_name: str
    date: str
    position: int
    version: int


class TemporalEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["position", "NEXT"]
    anchor_id: str
    trip_id: str
    trip_version: int
    hops: int
    direction: Literal["next", "prev"]
    steps: list[TemporalStep]
    end_steps: list[TemporalStep] | None = Field(default=None, exclude_if=lambda value: value is None)


@dataclass
class RecallResult:
    task: str
    status: str
    message: str
    items: list[dict] = field(default_factory=list)
    complete: bool | None = None
    total_matches: int | None = None
    vector_status: str = "disabled"
    corrected_premise: bool = False
    candidates: list[dict] = field(default_factory=list)
    candidate_role: Literal["anchor", "target"] = "target"
    anchor_side: Literal["start", "end"] = "start"
    branch_evidence: dict[str, list[dict]] = field(default_factory=dict)

    def as_search(self):
        return {
            "items": self.items,
            "clarification": self.message if self.status == "needs_clarification" else None,
            "vector_status": self.vector_status,
            "recall_status": self.status,
            "recall_summary": self.message,
            "range_complete": self.complete,
            "total_matches": self.total_matches,
        }


@dataclass(frozen=True)
class Intent:
    task: str
    anchor: str = ""
    target: str = ""
    direction: Literal["next", "prev"] = "next"
    hop: int | None = None
    condition: str | None = None
    same_day: bool = False
    date_from: str | None = None
    date_to: str | None = None
    time_from: str | None = None
    time_to: str | None = None
    reason: str = ""
    attribute: Literal["dish", "price", "date", "city", "activity", "volume", "drink", "experience"] | None = None
    relative: bool = False
    anchor_activity: str | None = None
    anchor_city: str | None = None
    target_city: str | None = None
    anchor_city_hedged: bool = False
    target_city_hedged: bool = False
    end_anchor: str = ""
    target_venues: tuple[str, ...] = ()
    include_revisits: bool = False
    place_identity: bool = False
    alternatives: tuple["Intent", ...] = ()

    @property
    def scope(self):
        if self.task == "associative":
            return "cross_trip"
        if self.same_day:
            return "same_day"
        return "same_trip" if self.relative or self.hop or self.anchor else "unspecified"


def _split(text: str, masked: str):
    prefix = _PAST_PREFIX.match(masked)
    relation = _REL.search(masked, prefix.end() if prefix else 0)
    adjacent = _NEAR.search(masked)
    if relation and (not adjacent or relation.start() < adjacent.start()):
        word = relation.group().casefold()
        direction = "prev" if word in ("前", "之前", "以前", "before") else "next"
        if word in ("after", "before"):
            if relation.start() == 0 and "," in text[relation.end():]:
                anchor, _, target = text[relation.end():].partition(",")
                return anchor, target, direction, True
            return text[relation.end():], text[:relation.start()], direction, True
        return text[:relation.start()], text[relation.end():], direction, True
    if adjacent:
        direction = "prev" if adjacent.group().casefold().startswith(("上", "前", "緊接在前", "previous")) else "next"
        return text[:adjacent.start()], text[adjacent.start():], direction, False
    ordinal = _ORDINAL.search(masked)
    if ordinal and ordinal.group(3):
        return text[:ordinal.start()], text[ordinal.start():], "next", False
    return "", text, "next", False


def _number(text):
    if text.isdigit():
        return int(text)
    digits = dict(zip("一二兩三四五六七八九", (1, 2, 2, 3, 4, 5, 6, 7, 8, 9), strict=True))
    if match := re.fullmatch(r"([一二兩三四五六七八九]?)十([一二三四五六七八九]?)", text):
        return 10 * digits.get(match[1], 1) + digits.get(match[2], 0)
    return digits.get(text, 0)


def _spoken_times(match):
    left_period, right_period = match["left_period"], match["right_period"]
    values = []
    for side, period in (("left", left_period), ("right", right_period or left_period)):
        hour = _number(match[side])
        if not 1 <= hour <= 23 or (not period and hour <= 12) or (period and hour > 12):
            raise ValueError("ambiguous hour")
        if period:
            hour = hour % 12 + (12 if period in ("下午", "晚上") else 0)
        values.append(f"{hour:02}:{30 if match[f'{side}_half'] else 0:02}")
    if values[0] > values[1]:
        raise ValueError("time range")
    return values


def _bounds(text, filters):
    def parse_dates():
        dates = list(_DATE.finditer(text))
        if len(dates) == 2 and not re.fullmatch(r"\s*(?:到|至|~|–|to)\s*", text[dates[0].end():dates[1].start()], re.IGNORECASE):
            raise ValueError("date list")
        if len(dates) > 2:
            raise ValueError("date list")
        return [date(*(int(part) for part in match.groups())).isoformat() for match in dates]

    dates = parse_dates()
    if (not dates and re.search(r"\d{1,2}月\d{1,2}日", text)
            and not (filters.get("date_from") or filters.get("date_to"))):
        raise ValueError("partial date")
    start = max((value for value in (dates[0] if dates else None, filters.get("date_from")) if value), default=None)
    end = min((value for value in (dates[-1] if dates else None, filters.get("date_to")) if value), default=None)
    clock = list(_TIME.finditer(text))
    if clock:
        if len(clock) != 2 or not re.fullmatch(r"\s*(?:到|至|~|–|to|-)\s*", text[clock[0].end():clock[1].start()], re.IGNORECASE):
            raise ValueError("time range")
        times = [f"{int(m.group(1)):02}:{m.group(2)}" for m in clock]
        if any(int(value[:2]) >= 24 or int(value[-2:]) >= 60 for value in times) or times[0] > times[1]:
            raise ValueError("time range")
        for match, value in zip(clock, times, strict=True):
            prefix = text[:match.start()].rstrip()
            if (prefix.endswith("下午") and value < "12:00") or (prefix.endswith("上午") and value >= "12:00"):
                raise ValueError("time range needs unambiguous 24-hour values")
    elif match := _SPOKEN_CLOCK.search(text):
        times = _spoken_times(match)
    else:
        if re.search(r"上午|下午|清晨|中午|傍晚|晚上|下半天|上半天", text) and _ALL.search(text):
            raise ValueError("partial time")
        times = (None, None)
    if start and end and start > end:
        raise ValueError("date intersection")
    return {"date_from": start, "date_to": end, "time_from": times[0], "time_to": times[1]}


def _question_focus(text):
    """Keep narrated chronology out of a later, explicit relational question."""
    sentences = [part.strip() for part in re.split(r"[。！？!?；;\n]", text) if part.strip()]
    if len(sentences) < 2 or _COMPOUND_REVISIT.search(text):
        return text
    final = sentences[-1]
    if not _REL.search(final) or not (_ASK_PLACE.search(final) or _ALL.search(final) or _ASK_FOLLOWING.search(final)):
        return text
    # An abbreviated「看完展後」can refer to a fuller description in the previous sentence.
    short = re.match(r"^看完展(?:覽)?(?:之)?後[,，、\s]+", final)
    if short and (reference := re.search(r"看(?P<place>[^，、。？?]{0,24}展覽)", sentences[-2])):
        final = f"看完{reference['place']}後，{final[short.end():]}"
    dates = list(_DATE.finditer("。".join(sentences[:-1])))
    if len(dates) == 1 and _DAY.search(final) and not _DATE.search(final):
        final = f"{dates[0][0]}，{final}"
    return final


def classify_temporal_recall(question, filters=None, *, structured=False):
    """Classify user wording only. Photo captions, labels and ranks never enter this step."""
    original = normalize_hint(question)
    text = _question_focus(original) if structured else original
    masked = _QUOTES.sub(lambda match: " " * len(match[0]), text)
    filters = filters or {}
    paired = _AFTER_END.match(masked) or _BEFORE_END.match(masked) or _BETWEEN.match(masked)
    # Earlier chronology can be a clue for a final place-name question. Only
    # classify it as temporal when the question itself asks about the order.
    clauses = [clause.strip() for clause in re.split(r"[,，。！？?]", masked) if clause.strip()]
    if not paired and len(clauses) >= 3 and _IDENTITY_CLAUSE.search(clauses[-1]) and not (
        _NEAR.search(masked) or _ORDINAL.search(masked) or _ASK_DISH.search(clauses[-1]) or
        _ASK_PRICE.search(clauses[-1]) or _ALL.search(clauses[-1]) or
        _REL.search("，".join(clauses[-2:])) or
        re.search(r"之後|之前|才|後來|先去|緊接|中間|第[一1]次", clauses[-1]) or
        re.search(r"之前[，,]\s*[^，,]*是在哪|之後[，,]\s*[^，,]*是在哪", masked) or
        _OTHER.search(masked)
    ):
        return Intent("direct", target=text)
    if _OTHER.search(masked) and (_SIMILAR.search(masked) or _REVISIT.search(masked)):
        return Intent("associative", target=text)
    if paired:
        anchor, target = (text[paired.start(key):paired.end(key)] for key in ("lower", "target"))
        end_anchor = text[paired.start("upper"):paired.end("upper")]
        direction, has_relation = "next", True
    else:
        anchor, target, direction, has_relation = _split(text, masked)
        end_anchor = ""
    if structured and not paired and (issue := _unresolved_constraint(target, has_relation)):
        return Intent("clarify", reason=issue)
    if has_relation and anchor and not paired and _NESTED_RANGE.search(target.lstrip(" ，,、")):
        return Intent("clarify", reason="你想查前一筆足跡之後的行程，還是只查「從…到…」的路段？請確認起訖足跡。")
    # Some questions name the start as「從…開始，後來」and use 那天 in the lead-in.
    anchor = re.sub(r"(?:[,，、]\s*)?從(?=.{2,36}開始\s*[,，、]?$)", "，", anchor)
    anchor = re.sub(r"開始\s*[,，、]?$", "", anchor)
    revisit = _COMPOUND_REVISIT.search(target)
    if revisit:
        target = target[:revisit.start()]
    target_masked = _QUOTES.sub(lambda match: " " * len(match[0]), target)
    activity = next((value for value, pattern in _ACTIVITIES.items() if re.search(pattern, anchor)), None)
    anchor_city = _CITY.search(anchor)
    target_city = _CITY.search(target_masked)
    anchor_city_hedged = bool(anchor_city and _HEDGED_CITY.search(anchor[:anchor_city.start()]))
    target_city_hedged = bool(target_city and _HEDGED_CITY.search(target_masked[:target_city.start()]))
    anchor = _clean_anchor(anchor)
    condition_keys = [key for key, (pattern, _) in _CONDITIONS.items() if re.search(pattern, target_masked, re.IGNORECASE)]
    if structured:
        if re.search(_STRUCTURED_CONDITIONS["hot_drink"][0], target_masked):
            condition_keys = ["hot_drink"]
        elif not condition_keys and re.search(_STRUCTURED_CONDITIONS["rest"][0], target_masked):
            condition_keys = ["rest"]
    condition = condition_keys[0] if len(condition_keys) == 1 else None
    same_day = bool(_DAY.search(target_masked) or (
        has_relation and re.search(r"(?:\d|[日號])[^，,]{0,16}那天", anchor)
    ))
    ordinal = _ORDINAL.search(target_masked)
    adjacent = _NEAR.search(target_masked)
    first = _FIRST.search(target_masked)
    attribute = "price" if _ASK_PRICE.search(target_masked) else "dish" if _ASK_DISH.search(target_masked) else None
    if structured and not attribute:
        attribute = next((key for key, pattern in _STRUCTURED_ATTRIBUTES.items()
                          if re.search(pattern, target_masked)), None)
    explicit_window = same_day or _DATE.search(target_masked) or _TIME.search(target_masked) or _SPOKEN_CLOCK.search(target_masked)
    wants_range = bool((_ALL.search(target_masked) and (has_relation or anchor or explicit_window))
                       or (explicit_window and re.search(r"去[了過]?哪|visited", target_masked)))
    if structured and has_relation and same_day and not condition and _ASK_FOLLOWING.search(target_masked):
        wants_range = True
    if not (has_relation or anchor or ordinal or adjacent or first):
        if _AGGREGATE.search(target_masked):
            try:
                return Intent("comparison", target=target, condition=condition, **_bounds(target_masked, filters))
            except ValueError:
                return Intent("clarify", reason="請提供要比較的明確日期或時間範圍。")
        if not wants_range:
            if attribute:
                return Intent("attribute_query", target=text, attribute=attribute)
            if (_CITY.search(masked) or _DATE.search(masked)) and (
                _CONFIRM.search(masked) or (_UNCERTAIN_PREMISE.search(masked) and _ASK_PLACE.search(masked))
            ):
                return Intent("premise", target=text)
            return Intent("direct", target=original,
                          place_identity=bool(structured and _ASK_PLACE.search(original)))
    if len(condition_keys) > 1 or (condition and re.search(r"除了|排除|不要|不(?:是|含)", target_masked)):
        return Intent("clarify", reason="請先確認要找哪一類足跡。")
    if _RELATIVE_WINDOW.search(target_masked) or (has_relation and _ANCHOR_OFFSET.search(anchor)):
        return Intent("clarify", reason="請提供確切的起訖日期或時間。")
    try:
        bounds = _bounds(target_masked, filters)
        if structured and same_day and not _DATE.search(target_masked) and len(list(_DATE.finditer(anchor))) == 1:
            anchor_bounds = _bounds(_DATE.search(anchor)[0], filters)
            bounds.update({key: anchor_bounds[key] for key in ("date_from", "date_to")})
    except ValueError:
        return Intent("clarify", reason="請提供有效的日期，或用 09:00 至 12:00 指定時間範圍。")
    if same_day and not bounds["time_from"] and re.search(r"當晚|那晚", target_masked):
        bounds.update(time_from="18:00", time_to="23:59")
    args = dict(anchor=anchor, target=target, direction=direction, condition=condition, same_day=same_day,
                attribute=attribute, relative=has_relation, anchor_activity=activity,
                anchor_city=anchor_city.group(1) if anchor_city else None,
                target_city=target_city.group(1) if target_city else None,
                anchor_city_hedged=anchor_city_hedged, target_city_hedged=target_city_hedged,
                end_anchor=_clean_anchor(end_anchor), **bounds)
    if structured:
        args["place_identity"] = bool(
            attribute is None and not wants_range and _ASK_PLACE.search(target_masked)
            and not re.search(r"哪(?:一)?次|哪一天|哪[趟本]|是(?:在)?什麼時候", target_masked)
        )
    if wants_range and (revisit or re.search(r"哪些廟|哪幾(?:間|座)廟", target_masked)):
        venues = tuple(key for key, pattern in (("temple", r"廟|神社"), ("culture", _CULTURE_VENUE))
                       if re.search(pattern, target_masked))
        args.update(target_venues=venues, include_revisits=bool(revisit))
    if paired and not (ordinal or adjacent or first):
        return Intent("temporal_range" if wants_range else "temporal_match", **args)
    if ordinal:
        hop = _number(ordinal.group(1) or ordinal.group(2) or ordinal.group(3))
        if not 1 <= hop <= HOP_LIMIT:
            return Intent("clarify", reason=f"目前可查詢 1 至 {HOP_LIMIT} 站，請指定較近的站數。")
        return Intent("exact_hop", hop=hop, **args)
    if adjacent:
        word = adjacent.group().casefold()
        if anchor and word.startswith(("前", "上", "previous")) and direction == "next":
            return Intent("clarify", reason="你想找這筆足跡之前或之後的哪一站？")
        return Intent("adjacent", hop=1, **args)
    if structured and has_relation and condition and _FOLLOWING_FIRST.search(target_masked):
        return Intent("first_matching", alternatives=(Intent("adjacent", hop=1, **args),), **args)
    if first:
        if direction == "prev" and re.search(r"第[一1]次|最早|\bfirst\b", first.group(), re.IGNORECASE):
            return Intent("clarify", reason="你想找錨點之前最近一筆，還是指定日期內最早一筆？")
        if not condition:
            return Intent("clarify", reason="你想找第一筆符合什麼條件的足跡？")
        return Intent("first_matching", **args)
    if wants_range:
        return Intent("temporal_range", **args)
    if has_relation and condition and (_ASK_PLACE.search(target_masked) or attribute):
        return Intent("temporal_match", **args)
    return Intent("clarify", reason="你想找緊接的那一站、第一筆符合的足跡，還是指定日期內的所有足跡？")


def _clean_anchor(anchor):
    return re.sub(
        r"^(?:(?:我(?:們)?(?:記得|好像)?|印象中|離開|拜完|逛完|走完|看完|吃完|到|從|在)\s*)+",
        "", anchor,
    ).strip(" ,，、。?？!！的")


def _unresolved_constraint(target, relative):
    if relative and _SECOND_BOUNDARY.search(target):
        return "這個站數要從最初的參照足跡往後算，還是從後面提到的足跡往前算？"
    if relative and _ALL.search(target) and _SUBJECTIVE_RANGE.search(target):
        return "你想列出這段時間的所有停留，還是只找手記有描述當時感受的停留？"
    return ""


def _anchor_search_text(intent):
    # Exact dates and trip-day offsets already constrain the candidate pool.
    # Keep the remembered activity or description in the retrieval text.
    text = _TRIP_DAY.sub(" ", _DATE.sub(" ", intent.anchor))
    text = _PARTIAL_ANCHOR_DAY.sub(" ", text)
    clauses = [piece.strip() for piece in re.split(r"[,，、；;]", text) if piece.strip()]
    terms = [_CUE_PREFIX.sub("", piece).strip() for piece in clauses]
    return " ".join(filter(None, (*terms, intent.anchor_activity))) or intent.anchor


def _event_item(event, evidence=None):
    item = {"event": event, "score": 1.0, "reasons": ["旅程足跡紀錄"], "relation": None}
    if evidence is not None:
        item["temporal_evidence"] = evidence.model_dump()
    return item


def _visit_text(event):
    return normalize_hint(" ".join(str(event.get(field) or "") for field in (
        "place_name", "notes", "category", "city", "date",
    )))


def _clue_matches(clue, event):
    text = _visit_text(event)
    patterns = [pattern for pattern in _CLUE_PATTERNS if re.search(pattern, clue)]
    return ((bool(clue) and clue in text) or mentions_anchor_name(clue, event["place_name"])
            or (bool(patterns) and all(re.search(pattern, text) for pattern in patterns)))


def _soft_clue_score(clues, event, trip_name=""):
    score = 0
    for clue in clues:
        negative = clue.startswith("不是")
        cue = clue.removeprefix("不是").strip()
        if re.fullmatch(r"在[^ ]{2,12}", cue):
            cue = cue.removeprefix("在")
        if cue and (_clue_matches(cue, event) or mentions_anchor_name(cue, trip_name)):
            score += -1 if negative else 1
    return score


def _has_recall_overlap(question, event):
    terms = set(mixed_language_tokenize(question)) - _GENERIC_TOKENS
    name = set(mixed_language_tokenize(normalize_hint(event["place_name"])))
    notes = set(mixed_language_tokenize(normalize_hint(event["notes"])))
    return any(len(term) >= 2 and not term.isdigit() and (term in name or (len(term) >= 3 and term in notes))
               for term in terms)


def _excluded(event, filters, *, anchor=False):
    event_filter = "excluded_anchor_ids" if anchor else "excluded_event_ids"
    return (event["id"] in filters.get(event_filter, ()) or
            event.get("trip_id") in filters.get("excluded_trip_ids", ()))


def _attribute_evidence(attribute, notes):
    if attribute == "dish":
        details = [match[0].lstrip("。；！？;!?\n ").strip() for match in _DISH_NOTE.finditer(notes)
                   if not _DISH_UNCERTAIN.search(match[0])]
        return "。".join(dict.fromkeys(details))
    if len(re.findall(_MONEY, notes, re.IGNORECASE)) == 1 and (match := _PRICE_NOTE.search(notes)):
        return match["statement"].strip()
    return ""


def _record_attribute(attribute, event):
    if attribute in {"date", "city", "activity"}:
        value = event.get("category" if attribute == "activity" else attribute)
        return value if value and value not in {"未分類", "其他", "uncategorized", "other"} else ""
    if attribute == "experience":
        return event["notes"].strip()[:500]
    if attribute in {"drink", "volume"}:
        matches = [part for part in _recorded_drinks(event["notes"])
                   if attribute == "drink" or len(_VOLUME_SOURCE.findall(part)) == 1]
        return matches[0] if len(matches) == 1 else ""
    return _attribute_evidence(attribute, event["notes"])


def _recorded_drinks(notes):
    return [part for raw in re.split(r"[，,。；！？;!?\n]", notes)
            if (part := raw.strip()) and _DRINK_SOURCE.search(part) and not _DRINK_NEGATIVE.search(part)]


def _related_visits(question, events, *, require_two_cues=False):
    """Look for explicit visit evidence without treating retrieval rank as a factual match."""
    events = list(events)
    named = [event for event in events if mentions_anchor_name(question, event["place_name"])]
    if named:
        longest = max(len(normalize_hint(event["place_name"])) for event in named)
        return [event for event in named if len(normalize_hint(event["place_name"])) == longest], True
    if not require_two_cues:
        return [], False
    cues = {
        _CUE_PREFIX.sub("", clause.strip()) for clause in re.split(r"[,，。!?！？；;]", question)
        if not (_CITY.search(clause) or _DATE.search(clause) or _ASK_PLACE.search(clause) or _ASK_PRICE.search(clause))
    }
    cues = {clue for clue in cues if len(clue) >= 4 and not any(clue in other for other in cues if clue != other)}
    if len(cues) < 2:
        return [], False
    matching = []
    for event in events:
        details = {_CUE_PREFIX.sub("", piece.strip()) for piece in re.split(
            r"[,，。!?！？；;]", normalize_hint(event["notes"]),
        )}
        if len(cues & details) >= 2:
            matching.append(event)
    return matching, False


def _repeat_anchor_is_unambiguous(anchor_text, best, eligible_events):
    place = normalize_hint(best["place_name"])
    visits = [event for event in eligible_events if normalize_hint(event["place_name"]) == place]
    if len(visits) <= 1:
        return True
    identified, _ = _related_visits(anchor_text, visits, require_two_cues=True)
    return len(identified) == 1 and identified[0]["id"] == best["id"]


def _same_named_venue(left, right):
    if left.get("place_id") and left["place_id"] == right.get("place_id"):
        return True
    left_address, right_address = (normalize_hint(event.get("address") or "") for event in (left, right))
    return (
        normalize_hint(left["place_name"]) == normalize_hint(right["place_name"])
        and normalize_hint(left.get("city") or "") == normalize_hint(right.get("city") or "")
        and (not (left_address and right_address) or left_address == right_address)
    )


def _verified_same_place(left, right):
    if left.get("place_id") and left["place_id"] == right.get("place_id"):
        return True
    return bool(left.get("address") and right.get("address") and left.get("city") and _same_named_venue(left, right))


def _path_is_contiguous(path, delta):
    return all(
        target["position"] - anchor["position"] == delta
        and (target["date"] >= anchor["date"] if delta == 1 else target["date"] <= anchor["date"])
        for anchor, target in pairwise(path)
    )


def _has_edges(detail, path, direction):
    consecutive = list(pairwise(path))
    if direction == "prev":
        consecutive = [(later, earlier) for earlier, later in consecutive]
    edges = [(edge["from_id"], edge["to_id"]) for edge in detail["next_edges"]]
    out = Counter(start for start, _ in edges)
    incoming = Counter(end for _, end in edges)
    total = detail.get("next_degrees", {})
    return all(
        (left["id"], right["id"]) in edges and out[left["id"]] == incoming[right["id"]] == 1
        and total.get(left["id"], {}).get("outgoing") == 1 and total.get(right["id"], {}).get("incoming") == 1
        for left, right in consecutive
    )


def _evidence(detail, path, direction, *, graph_available, end_path=None):
    trip = detail["trip"]

    def steps(events):
        return [
            TemporalStep(event_id=event["id"], place_name=event["place_name"], date=event["date"],
                         position=event["position"], version=event["version"])
            for event in events
        ]

    verified = graph_available and _has_edges(detail, path, direction) and (
        not end_path or _has_edges(detail, end_path, direction)
    )
    return TemporalEvidence(
        source="NEXT" if verified else "position",
        anchor_id=path[0]["id"],
        trip_id=trip["id"],
        trip_version=trip["version"],
        hops=len(path) - 1,
        direction=direction,
        steps=steps(path),
        end_steps=steps(end_path) if end_path else None,
    )


@dataclass
class AnchorProbe:
    query: str = ""
    retrieved: list[str] = field(default_factory=list)
    plausible: list[tuple[dict, dict]] = field(default_factory=list)
    confirmed: str | None = None
    source: str = ""
    explorable: list[tuple[dict, dict]] = field(default_factory=list)
    corroborated: set[str] = field(default_factory=set)

    def branches(self):
        known = {event["id"] for event, _ in self.plausible}
        return [*self.plausible, *(row for row in self.explorable if row[0]["id"] not in known)]

    def supports(self, event):
        return event["id"] in self.corroborated or any(
            known["id"] == event["id"] for known, _ in self.plausible
        )

    def retain(self, events, details, source, *, confirmed=False, clues=()):
        ranks = {id_: place for place, id_ in enumerate(self.retrieved)}
        ordered = sorted(events, key=lambda event: (
            -_soft_clue_score(clues, event, details[event["trip_id"]]["trip"]["name"]),
            ranks.get(event["id"], len(ranks)),
            event["date"], event["position"], event["id"],
        ))
        self.plausible = [(event, details[event["trip_id"]]) for event in ordered]
        if not self.retrieved:
            self.retrieved = [event["id"] for event in ordered]
        self.confirmed = ordered[0]["id"] if confirmed and len(ordered) == 1 else None
        self.source = source


class TemporalRecall:
    def __init__(self, search_service, *, anchor_limit=None, structured=False, two_stage=False,
                 expansion=None, temporal_enabled=True):
        self.search = search_service
        self.repository = search_service.repository
        self.graph_available = isinstance(self.repository, Neo4jTravelRepository)
        self.anchor_limit = (anchor_limit or 5) if two_stage else anchor_limit
        self.structured = structured
        self.two_stage = two_stage
        self.expansion = expansion
        self.temporal_enabled = temporal_enabled

    def classify(self, question, filters=None):
        return classify_temporal_recall(question, filters, structured=self.structured)

    def _expansion_request(self, owner, question, filters, context=None):
        if not self.expansion:
            return None
        current = self._context(owner, context) if context else None
        scope = tuple((key, str(filters[key])) for key in sorted(filters)
                      if filters[key] and not key.startswith("_"))
        if current:
            scope += tuple(str(value) for value in (
                current[0]["id"], current[0]["version"], current[1]["trip"]["version"],
            ))
        clues = tuple((name, clue[:80]) for name in (
            "soft_anchor_clues", "soft_end_anchor_clues", "soft_target_clues",
            "anchor_clues", "end_anchor_clues", "target_clues",
        ) for clue in filters.get(name, ())[-2:]
                      if not clue.startswith(("不是", "trip:")))
        return self.expansion.request(owner, question, scope=scope, clues=clues)

    def _assisted_intent(self, question, filters, request):
        intent = self.classify(question, filters)
        if not (request and self.temporal_enabled and intent.task == "clarify"):
            return intent
        focus = normalize_hint(question)
        if not _REL.search(focus) or not (output := request.get()):
            return intent
        if _BETWEEN.match(focus) or _AFTER_END.match(focus) or _BEFORE_END.match(focus) or _RELATIVE_WINDOW.search(focus):
            return intent
        anchor = normalize_hint(output.anchor_text or "")
        target = normalize_hint(output.target_text or "")
        if len(anchor) < 2 or len(target) < 2 or anchor not in focus or not focus.rstrip(" ?!。").endswith(
            target.rstrip(" ?!。")
        ):
            return intent
        # Adopt a model-suggested split only when the user's literal relation and all
        # explicit constraints remain in the selected span.
        selected = focus[focus.rfind(anchor, 0, len(focus) - len(target)):]
        if not selected.startswith(anchor) or not _REL.search(selected[:len(selected) - len(target)]):
            return intent
        omitted = focus[:len(focus) - len(selected)]
        if any(pattern.search(omitted) for pattern in (
            _DATE, _PARTIAL_ANCHOR_DAY, _TIME, _TRIP_DAY, _CITY, _NEAR, _ORDINAL, _ASK_DISH, _ASK_PRICE,
        )):
            return intent
        alternative = classify_temporal_recall(selected, filters, structured=True)
        return alternative if alternative.anchor and alternative.task != "clarify" else intent

    def _path_detail(self, owner_id, trip_id):
        if self.graph_available:
            return self.repository.get_trip_detail(owner_id, trip_id, verify_next=True)
        return self.repository.get_trip_detail(owner_id, trip_id)

    def _details(self, owner_id, filters, *, excluded_trip=None):
        trip_ids = [filters["trip_id"]] if filters.get("trip_id") else [
            trip["id"] for trip in self.repository.get_trips(owner_id)
        ]
        for trip_id in trip_ids:
            if trip_id != excluded_trip and trip_id not in filters.get("excluded_trip_ids", ()):
                detail = self.repository.get_trip_detail(owner_id, trip_id)
                if detail:
                    yield detail

    def _events(self, owner_id, filters, *, excluded_trip=None):
        if filters.get("record_scope") != "standalone":
            for detail in self._details(owner_id, filters, excluded_trip=excluded_trip):
                yield from (event for event in detail["events"] if passes_filters(event, filters) and not _excluded(event, filters))
        if not (filters.get("trip_id") or excluded_trip or filters.get("record_scope") == "trip"):
            page = self.repository.list_standalone_events(owner_id, limit=100)
            yield from (event for event in page["items"] if passes_filters(event, filters) and not _excluded(event, filters))
            while page["next_offset"] is not None:
                page = self.repository.list_standalone_events(owner_id, limit=100, offset=page["next_offset"])
                yield from (event for event in page["items"] if passes_filters(event, filters) and not _excluded(event, filters))

    def _hybrid(self, owner_id, text, events, *, filters=None, omitted=None, depth=None):
        """Filter candidates before ranking, including the ANN input for each eligible trip."""
        if not events:
            return [], [], [], "disabled"
        pool = {event["id"]: event for event in events}
        index = BM25Index()
        index.fit(events, [event_to_passage_text(event) for event in events])
        top_k = depth if depth is not None else getattr(self.search, "top_k", 50)
        lexical = index.score(text, include_zero_scores=depth is not None)[:top_k]
        dense = []
        status = "ready"
        values = sorted({(event["trip_id"] or "") for event in events})
        try:
            vector = self.search.embedder.encode_query(text)
        except Exception as exc:  # noqa: BLE001 - retain the same lexical fallback as the existing search service
            logger.warning("Temporal vector encoding unavailable: %s", type(exc).__name__)
            return compute_rrf(lexical, [], k=getattr(self.search, "rrf_k", 60)), lexical, dense, "degraded"
        for trip_id in values:
            ranked = self.search.store.query_vector(owner_id, vector, {
                **{key: value for key, value in (filters or {}).items() if not key.startswith("_")},
                **({"trip_id": trip_id, "record_scope": "trip"} if trip_id else {"record_scope": "standalone"}),
            }, limit=top_k + (omitted or {}).get(trip_id, 0) + len((filters or {}).get("excluded_event_ids", ())))
            dense.extend((pool[event["id"]], score) for event, score in ranked if event["id"] in pool)
        dense = sorted(dense, key=lambda pair: (-pair[1], pair[0]["id"]))[:top_k]
        return compute_rrf(lexical, dense, k=getattr(self.search, "rrf_k", 60)), lexical, dense, status

    def _expanded_ranks(self, owner, original, events, filters, request, role, text, *, omitted=None):
        if not request:
            return original
        terms = request.terms(role, text)
        variants = [self._hybrid(owner, term, events, filters=filters, omitted=omitted)[0] for term in terms]
        if not any(variants):
            return original
        fused = fuse_rankings(original, variants, key=lambda row: row[0]["id"], k=getattr(self.search, "rrf_k", 60))
        return [(event, score, reasons) for (event, _, reasons), score in fused]

    def expanded_search(self, owner_id, question, *, filters=None, limit=10, retrieval_query=None):
        """Rank direct search results using the same expansion policy as conversational recall."""
        filters = filters or {}

        def search(query, depth):
            return self.search.search(owner_id=owner_id, query=query, filters=filters, limit=depth, method="rrf")

        base = search(retrieval_query or question, limit)
        if not self.expansion or not _FUZZY_QUESTION.search(question):
            return base
        if any(mentions_anchor_name(question, row["event"]["place_name"]) for row in base["items"]):
            return base
        request = self._expansion_request(owner_id, question, filters)
        terms = request.terms("target", question)
        if not terms:
            return base
        depth = min(50, max(limit, 10))
        if depth > limit:
            base = search(retrieval_query or question, depth)
        variants = [search(term, depth)["items"] for term in terms]
        if not any(variants):
            return {**base, "items": base["items"][:limit]}
        fused = fuse_rankings(base["items"], variants, key=lambda item: item["event"]["id"],
                              k=getattr(self.search, "rrf_k", 60))
        return {**base, "items": [{**item, "score": round(score, 6)} for item, score in fused[:limit]]}

    def _context(self, owner_id, context):
        if not context or not context.get("trip_id") or "version" not in context:
            return None
        event_id = context.get("event_id") or context.get("id")
        detail = self.repository.get_trip_detail(owner_id, context["trip_id"])
        if detail and context.get("trip_version", detail["trip"]["version"]) == detail["trip"]["version"]:
            for event in detail["events"]:
                if event["id"] == event_id and event["version"] == context["version"]:
                    return event, detail
        return None

    @staticmethod
    def _clarify(intent, reason, candidates=(), *, role="target"):
        return RecallResult(intent.task, "needs_clarification", reason, candidates=list(candidates), candidate_role=role)

    def _anchor(self, owner_id, intent, filters, context, *, probe=None, trip_detail=None, query_override=None):
        clues = filters.get("anchor_clues", ())
        soft_clues = filters.get("soft_anchor_clues", ())
        anchor_city = intent.anchor_city
        if probe is not None and anchor_city and intent.anchor_city_hedged:
            soft_clues = (*soft_clues, anchor_city)
            anchor_city = None
        if context and context.get("recall_selected"):
            anchored = self._context(owner_id, context)
            if (anchored and not _excluded(anchored[0], filters, anchor=True) and
                    (not filters.get("trip_id") or anchored[0]["trip_id"] == filters["trip_id"])):
                if probe is not None:
                    probe.retain([anchored[0]], {anchored[0]["trip_id"]: anchored[1]}, "user", confirmed=True)
                return anchored
            return self._clarify(intent, "先前選定的足跡已更新，請重新確認。", role="anchor")
        if not intent.anchor or _CONTEXT.fullmatch(intent.anchor):
            anchored = self._context(owner_id, context)
            if (anchored and not _excluded(anchored[0], filters, anchor=True) and
                    (not filters.get("trip_id") or anchored[1]["trip"]["id"] == filters["trip_id"])):
                if probe is not None:
                    probe.retain([anchored[0]], {anchored[0]["trip_id"]: anchored[1]}, "context", confirmed=True)
                return anchored
            return self._clarify(intent, "請提供錨點所在的手記或約略日期，才能確認你指的是哪次到訪。", role="anchor")
        details = [trip_detail] if trip_detail is not None else list(self._details(owner_id, filters))
        by_trip = {detail["trip"]["id"]: detail for detail in details}
        base = [event for detail in details for event in detail["events"] if not _excluded(event, filters, anchor=True)]
        events = [event for event in base if (not anchor_city or anchor_city in normalize_hint(event["city"]))
                  and all(_clue_matches(clue, event) for clue in clues)]
        if day := _TRIP_DAY.search(intent.anchor):
            offset = _number(day[1]) - 1
            events = [event for event in events if date.fromisoformat(event["date"]) ==
                      date.fromisoformat(by_trip[event["trip_id"]]["trip"]["start_date"]) + timedelta(days=offset)]
        exact = [event for event in events if any(mentions_anchor_name(intent.anchor, name)
                 for name in (event["place_name"], *event.get("aliases", [])))]
        # An exact longer full name takes precedence over a shorter matching substring.
        if exact:
            max_length = max(len(normalize_hint(event["place_name"])) for event in exact)
            exact = [event for event in exact if len(normalize_hint(event["place_name"])) == max_length]
        dates = list(_DATE.finditer(intent.anchor))
        if len(dates) == 1:
            try:
                anchor_day = date(*(int(part) for part in dates[0].groups())).isoformat()
            except ValueError:
                return self._clarify(intent, "請確認錨點的日期。", role="anchor")
            events = [event for event in events if event["date"] == anchor_day]
            dated = [event for event in exact if event["date"] == anchor_day]
            if exact and not dated:
                return self._clarify(intent, "該地點的紀錄與你指定的日期不符，請確認是哪次到訪。", role="anchor")
            exact = dated
        elif partial := _PARTIAL_ANCHOR_DAY.search(intent.anchor):
            suffix = f"-{_number(partial[1]):02}-{_number(partial[2]):02}"
            events = [event for event in events if event["date"].endswith(suffix)]
            exact = [event for event in exact if event["date"].endswith(suffix)]
        named_city = [event for event in (exact or events) if mentions_anchor_name(intent.anchor, event["city"])]
        if probe is not None and intent.anchor_city and anchor_city is None:
            named_city = []
        if named_city:
            if exact:
                exact = named_city
            else:
                events = named_city
        if exact and probe is not None:
            probe.retain(exact, by_trip, "name", confirmed=True, clues=soft_clues)
        if len(exact) == 1:
            return exact[0], by_trip[exact[0]["trip_id"]]
        if len(exact) > 1:
            return self._clarify(intent, "有多次同名到訪。你指的是哪一天、哪個城市或哪一本手記？",
                                 map(_event_item, exact), role="anchor")
        omitted = Counter(event["trip_id"] or "" for event in base)
        omitted.subtract(event["trip_id"] or "" for event in events)
        rank_filters = {key: value for key, value in filters.items()
                        if key not in {"city", "category", "date_from", "date_to"} and not key.startswith("_")}
        if self.two_stage:
            rank_filters.pop("excluded_event_ids", None)
        if rank_filters.get("excluded_anchor_ids"):
            rank_filters["excluded_event_ids"] = rank_filters["excluded_anchor_ids"]
        lexical_query = query_override or (_anchor_search_text(intent) if probe is not None
                                           else f"{intent.anchor} {intent.anchor_activity or ''}".strip())
        if probe is not None:
            # Positive clues can improve retrieval; negative clues only influence the preference ordering.
            lexical_query = " ".join((lexical_query, *(c for c in soft_clues if not c.startswith("不是")))).strip()
        search_options = {"filters": rank_filters, "omitted": omitted} if rank_filters or any(omitted.values()) else {}
        ranked, lexical, dense, _ = self._hybrid(owner_id, lexical_query, events, **search_options)
        if probe is not None:
            probe.query = lexical_query
            probe.retrieved = [event["id"] for event, *_ in ranked]
            if self.two_stage:
                probe.explorable = [(event, by_trip[event["trip_id"]]) for event, *_ in ranked]
                # An independently constrained day and a recorded activity describe a visit.
                # A rank or a broad activity with no day never constitutes that evidence.
                if len(dates) == 1 or _PARTIAL_ANCHOR_DAY.search(intent.anchor) or _TRIP_DAY.search(intent.anchor):
                    actions = [pattern for pattern in _ANCHOR_ACTIONS if pattern.search(intent.anchor)]
                    if actions:
                        for event in events:
                            evidence = _visit_text(event)
                            if not _NEGATED_ACTION.search(evidence) and all(
                                pattern.search(evidence) for pattern in actions
                            ):
                                probe.corroborated.add(event["id"])
        if intent.anchor_activity:
            pattern = _ACTIVITIES[intent.anchor_activity]
            activities = [event for event in events if re.search(pattern, _visit_text(event)) or (
                (extra := _ACTIVITY_EVIDENCE.get(intent.anchor_activity)) and extra.search(_visit_text(event))
                and (intent.anchor_activity != "回程" or normalize_hint(event["category"]) in {"交通", "transport"})
            )]
            if activities and probe is not None:
                probe.retain(activities, by_trip, "activity", clues=soft_clues)
            if len(activities) == 1:
                return activities[0], by_trip[activities[0]["trip_id"]]
            if activities:
                return self._clarify(intent, "有幾次符合這段活動。記得是哪趟旅程或哪一天嗎？",
                                     map(_event_item, activities), role="anchor")
        corroborated, _ = _related_visits(intent.anchor, events, require_two_cues=True)
        if soft_clues and probe is not None:
            corroborated_ids = {event["id"] for event in corroborated}
            corroborated = [event for event in events if event["id"] in corroborated_ids or (
                _has_recall_overlap(intent.anchor, event) and
                _soft_clue_score(soft_clues, event) > 0
            )]
        if corroborated and probe is not None:
            probe.retain(corroborated, by_trip, "corroborated", clues=soft_clues)
        if len(corroborated) == 1:
            best = corroborated[0]
            return best, by_trip[best["trip_id"]]
        if corroborated:
            return self._clarify(intent, "有多筆符合這些線索。記得當時的日期或旅程嗎？",
                                 map(_event_item, corroborated), role="anchor")
        if ranked:
            best = ranked[0][0]
            # Require a meaningful score gap; deterministic ID ordering is only for display.
            lexical_clear = bool(
                lexical and lexical[0][0]["id"] == best["id"] and lexical[0][1] > 0
                and (len(lexical) == 1 or lexical[0][1] > 1.4 * max(0, lexical[1][1]))
            )
            dense_clear = bool(
                dense and dense[0][0]["id"] == best["id"] and dense[0][1] >= .86
                and (len(dense) == 1 or dense[0][1] - dense[1][1] >= .05)
            )
            # An explicit anchor day adds an independent constraint to a strong lexical match.
            if probe is None and lexical_clear and (dense_clear or bool(dates)) and not intent.anchor_activity:
                if not _repeat_anchor_is_unambiguous(intent.anchor, best, events):
                    return self._clarify(intent, "同名地點有多次到訪。記得是哪天、哪個城市或哪趟旅程嗎？")
                return best, by_trip[best["trip_id"]]
        augmented = self._expanded_ranks(owner_id, ranked, events, rank_filters, filters.get("_expansion"),
                                         filters.get("_anchor_role", "anchor"), intent.anchor, omitted=omitted)
        if probe is not None and augmented is not ranked:
            probe.retrieved = [event["id"] for event, *_ in augmented]
            if self.two_stage:
                probe.explorable = [(event, by_trip[event["trip_id"]]) for event, *_ in augmented]
        plausible = [_event_item(event) for event, *_ in augmented
                     if augmented is not ranked or _has_recall_overlap(intent.anchor, event)][:5]
        return self._clarify(intent, "目前無法確定你指的起點。能補充地點名稱、日期或旅程嗎？",
                             plausible, role="anchor")

    @staticmethod
    def _matches(event, intent, filters):
        if (not passes_filters(event, filters) or _excluded(event, filters) or
                (intent.target_city and intent.target_city not in normalize_hint(event["city"])) or
                (filters.get("selected_target") and filters["selected_target"] != event["id"]) or
                not all(_clue_matches(clue, event) for clue in filters.get("target_clues", ()))):
            return False
        if intent.time_from:
            time = event.get("time")
            if not time:
                return None
            if not intent.time_from <= time <= intent.time_to:
                return False
        if intent.target_venues:
            name = normalize_hint(event["place_name"])
            matches = ("temple" in intent.target_venues and _TEMPLE.search(name)) or (
                "culture" in intent.target_venues and _CULTURE_VENUE.search(name)
            )
            return bool(matches)
        if not intent.condition:
            return True
        category = normalize_hint(event.get("category", ""))
        if intent.condition in _STRUCTURED_CONDITIONS:
            if intent.condition == "hot_drink":
                asked = _HOT_DRINK.search(intent.target)
                for drink in _recorded_drinks(event.get("notes", "")):
                    if not (recorded := _HOT_DRINK.search(drink)):
                        continue
                    if not asked or asked[0] == "熱飲" or asked[0] == recorded[0] or (
                        asked[0] == "熱茶" and "茶" in recorded[0]
                    ):
                        return True
                if category in _CONDITIONS["coffee"][1] and not event.get("notes"):
                    return None
                return False
            return bool(re.search(r"歇腳|休息|坐下|小憩", _visit_text(event)))
        categories = _CONDITIONS[intent.condition][1]
        if category in categories:
            specialty = _MEAL_SPECIALTY.search(intent.target) if intent.condition == "meal" else None
            if specialty and specialty.group() not in f"{event['place_name']} {event['notes']}":
                return None
            return True
        if category in ("", "未分類", "其他", "uncategorized", "other"):
            return None
        return False

    def _temporal(self, owner_id, intent, filters, limit, context):
        if self.two_stage and not intent.end_anchor and (issue := _unresolved_constraint(intent.target, intent.relative)):
            return self._clarify(intent, issue)
        needs_anchor = bool(intent.task != "temporal_range" or intent.relative or intent.anchor
                            or (intent.same_day and not intent.date_from))
        if (filters.get("record_scope") == "standalone"
                and needs_anchor):
            return self._clarify(intent, "前後站查詢需要同一本旅程手記。")
        anchored = None
        if needs_anchor:
            if self.anchor_limit is not None:
                return self._multi_temporal(owner_id, intent, filters, limit, context)
            anchored = self._anchor(owner_id, intent, filters, context)
            if isinstance(anchored, RecallResult):
                return anchored
        anchor, detail = anchored or (None, None)
        end = None
        if anchor and intent.end_anchor:
            upper_intent = replace(intent, anchor=intent.end_anchor, end_anchor="",
                                   anchor_city=None, anchor_activity=next(
                                       (key for key, pattern in _ACTIVITIES.items() if re.search(pattern, intent.end_anchor)),
                                       None,
                                   ))
            upper_filters = {**filters, "trip_id": anchor["trip_id"], "_anchor_role": "end",
                             "anchor_clues": filters.get("end_anchor_clues", ())}
            upper = self._anchor(owner_id, upper_intent, upper_filters, filters.get("end_anchor_context"))
            if isinstance(upper, RecallResult):
                upper.anchor_side = "end"
                upper.candidate_role = "anchor"
                upper.message = "還需要確認結束足跡。" + upper.message
                return upper
            end, upper_detail = upper
            if (upper_detail["trip"]["version"] != detail["trip"]["version"] or anchor["position"] >= end["position"]):
                return self._clarify(intent, "起訖足跡的順序或手記版本不一致，請確認兩個界線。", role="anchor")
        if anchor and self.graph_available:
            current = self._path_detail(owner_id, anchor["trip_id"])
            if not current or current["trip"]["version"] != detail["trip"]["version"]:
                return self._clarify(intent, "手記剛更新，請重新確認查詢的起點。")
            detail = current
        return self._temporal_path(owner_id, intent, filters, limit, anchor, detail, end)

    def _multi_temporal(self, owner_id, intent, filters, limit, context):
        if intent.target_city and intent.target_city_hedged:
            filters = {**filters, "soft_target_clues": (*filters.get("soft_target_clues", ()), intent.target_city)}
            intent = replace(intent, target_city=None)
        start = AnchorProbe()
        fallback = self._anchor(owner_id, intent, filters, context, probe=start)
        choices = start.branches() if self.two_stage else start.plausible
        if not choices:
            return fallback

        checked = {}
        uppers = {}
        branches = []
        explored = []
        truncated = any(start.supports(event) for event, _ in choices[self.anchor_limit:])
        if self.two_stage:
            truncated |= bool(start.corroborated - {event["id"] for event, _ in choices[:self.anchor_limit]})
        upper_intent = replace(intent, anchor=intent.end_anchor, end_anchor="", anchor_city=None, anchor_city_hedged=False,
                               anchor_activity=next(
                                   (key for key, pattern in _ACTIVITIES.items() if re.search(pattern, intent.end_anchor)),
                                   None,
                               )) if intent.end_anchor else None
        for anchor, detail in choices[:self.anchor_limit]:
            trip_id, original_version = anchor["trip_id"], detail["trip"]["version"]
            if trip_id not in checked:
                checked[trip_id] = self._path_detail(owner_id, trip_id) if self.graph_available else detail
            current = checked[trip_id]
            if not current or current["trip"]["version"] != original_version:
                return self._clarify(intent, "手記剛更新，請重新確認查詢的起點。", role="anchor")
            ends = [None]
            if upper_intent:
                if trip_id not in uppers:
                    upper = AnchorProbe()
                    upper_filters = {
                        **filters, "trip_id": trip_id, "_anchor_role": "end",
                        "anchor_clues": filters.get("end_anchor_clues", ()),
                        "soft_anchor_clues": filters.get("soft_end_anchor_clues", ()),
                        "excluded_anchor_ids": filters.get("excluded_end_anchor_ids", filters.get("excluded_anchor_ids", ())),
                    }
                    upper_fallback = self._anchor(owner_id, upper_intent, upper_filters,
                                                  filters.get("end_anchor_context"), probe=upper, trip_detail=current)
                    uppers[trip_id] = upper, upper_fallback
                upper, upper_fallback = uppers[trip_id]
                upper_choices = upper.branches() if self.two_stage else upper.plausible
                ends = [end for end, _ in upper_choices if end["position"] > anchor["position"]]
                if not ends:
                    if isinstance(upper_fallback, RecallResult) and not upper.plausible:
                        missing = replace(upper_fallback, anchor_side="end",
                                          message="還需要確認結束足跡。" + upper_fallback.message)
                    else:
                        missing = self._clarify(intent, "請確認起訖足跡的順序。", role="anchor")
                        missing.anchor_side = "end"
                        missing.candidates = [_event_item(event) for event, _ in upper.plausible]
                    branches.append((anchor, None, missing))
                    continue
                truncated |= start.supports(anchor) and any(
                    upper.supports(end) for end in ends[self.anchor_limit:]
                )
            for end in ends[:self.anchor_limit]:
                result = self._temporal_path(owner_id, intent, filters, limit, anchor, current, end)
                if result.candidate_role == "target":
                    result.candidates.sort(key=lambda item: -_soft_clue_score(
                        filters.get("soft_target_clues", ()), item["event"],
                    ))
                explored.append((anchor["id"], end["id"] if end else None))
                branches.append((anchor, end, result))

        # Preserve all branch proofs without changing the public one-proof citation shape.
        proofs = {}
        for _, _, result in branches:
            for item in (*result.items, *result.candidates):
                if proof := item.get("temporal_evidence"):
                    routes = proofs.setdefault(item["event"]["id"], [])
                    if proof not in routes:
                        routes.append(proof)

        supported = [
            (anchor, end, result) for anchor, end, result in branches
            if not self.two_stage or (
                start.supports(anchor) and (not upper_intent or (
                    end is not None and uppers[anchor["trip_id"]][0].supports(end)
                ))
            )
        ]
        # An evidenced start without a verified end still leaves a live interpretation.
        unresolved_end = self.two_stage and upper_intent and any(
            start.supports(anchor) and not any(row[0]["id"] == anchor["id"] for row in supported)
            for anchor, _, _ in branches
        )
        if supported and not truncated and not unresolved_end:
            first = supported[0][2]
            if len(supported) == 1 and (
                start.confirmed or first.complete is True or first.status != "answered"
            ) and (not self.two_stage or first.status != "answered" or first.complete is True):
                return replace(first, branch_evidence=proofs)
            if self._agreed_answers(intent, [result for _, _, result in supported]):
                return replace(first, message="這些可能的起訖足跡都指向相同的結果。" + first.message,
                               branch_evidence=proofs)

        if len(start.plausible) == 1 and upper_intent:
            upper, upper_fallback = uppers[start.plausible[0][0]["trip_id"]]
            candidates = [_event_item(event) for event, _ in (upper.branches() if self.two_stage else upper.plausible)
                          if event["position"] > start.plausible[0][0]["position"]]
            if not candidates and isinstance(upper_fallback, RecallResult):
                candidates = upper_fallback.candidates
            return RecallResult(intent.task, "needs_clarification", "有幾種可能的結束足跡。記得是哪一次嗎？",
                                candidates=candidates, candidate_role="anchor", anchor_side="end", branch_evidence=proofs)

        # Keep well-supported branches visible first, while retaining alternatives for clarification.
        with_targets = {anchor["id"] for anchor, _, result in branches
                        if result.candidate_role == "target" and (result.items or result.candidates)}
        shortlist = sorted((event for event, _ in choices[:self.anchor_limit] if self.two_stage or start.supports(event)),
                           key=lambda event: (not start.supports(event), event["id"] not in with_targets))
        if not self.two_stage:
            shortlist = sorted((event for event, _ in start.plausible), key=lambda event: event["id"] not in with_targets)
        message = "找到幾段可能的行程。記得起點是哪一次到訪嗎？"
        if truncated:
            message = "目前只核對了部分可能的起點或終點。記得是哪一次到訪嗎？"
        return RecallResult(intent.task, "needs_clarification", message, candidates=list(map(_event_item, shortlist[:10])),
                            candidate_role="anchor", branch_evidence=proofs)

    @staticmethod
    def _agreed_answers(intent, results):
        first = results[0]
        reference = {item["event"]["id"] for item in first.items}
        if not reference or any(result.status != "answered" or result.complete is not True for result in results):
            return False
        if intent.place_identity and not intent.attribute and all(len(result.items) == 1 for result in results):
            return all(_verified_same_place(first.items[0]["event"], result.items[0]["event"]) for result in results[1:])
        return all({item["event"]["id"] for item in result.items} == reference for result in results)

    def _temporal_path(self, owner_id, intent, filters, limit, anchor, detail, end):
        effective = {**filters, "date_from": intent.date_from, "date_to": intent.date_to}
        if intent.same_day and anchor:
            effective["date_from"] = max(anchor["date"], intent.date_from or anchor["date"])
            effective["date_to"] = min(anchor["date"], intent.date_to or anchor["date"])
        if effective.get("date_from") and effective.get("date_to") and effective["date_from"] > effective["date_to"]:
            return self._clarify(intent, "日期範圍不重疊，請確認要查詢的日期。")
        # A context reference can identify the day without making that event a range boundary.
        if not anchor or (intent.task == "temporal_range" and not intent.relative and not intent.anchor):
            if intent.time_from and not (anchor or intent.date_from or intent.date_to or filters.get("trip_id")):
                return self._clarify(intent, "請指定日期或旅程，我才能核對這個時間範圍。")
            all_events = detail["events"] if detail else sorted(
                self._events(owner_id, effective),
                key=lambda event: (event["date"], event["trip_id"] or "", event["position"] or 0),
            )
            return self._range_result(intent, all_events, effective, limit)
        ordered = detail["events"]
        position = next((index for index, event in enumerate(ordered)
                         if event["id"] == anchor["id"] and event["version"] == anchor["version"]), None)
        if position is None:
            return RecallResult(intent.task, "insufficient_evidence", "這趟旅程的足跡順序目前無法核對。")
        end_position = next((i for i, event in enumerate(ordered)
                             if end and event["id"] == end["id"] and event["version"] == end["version"]), None)
        if end and end_position is None:
            return self._clarify(intent, "結束足跡已更新，請重新確認。", role="anchor")
        steps = ordered[position + 1:end_position] if intent.direction == "next" else list(reversed(ordered[:position]))
        delta = 1 if intent.direction == "next" else -1
        if not _path_is_contiguous([anchor, *steps, *([end] if end else [])], delta):
            return RecallResult(intent.task, "insufficient_evidence", "這趟旅程的足跡順序目前無法核對。")

        def wrap(event, hop):
            end_path = [event, *steps[hop:], end] if end else None
            proof = _evidence(detail, [anchor, *steps[:hop]], intent.direction, graph_available=self.graph_available,
                              end_path=end_path)
            return _event_item(event, proof)

        if intent.task == "temporal_range":
            return self._range_result(intent, iter(steps), effective, limit, wrap=wrap,
                                      revisit_anchor=anchor if intent.include_revisits else None)
        if intent.task == "temporal_match":
            return self._single_temporal_match(intent, steps, effective, wrap)
        for hop, event in enumerate(steps[:HOP_LIMIT], 1):
            if intent.hop is not None and hop != intent.hop:
                continue
            match = self._matches(event, intent, effective)
            if match is None:
                return RecallResult(intent.task, "insufficient_evidence", "較早足跡的條件未記錄清楚，無法確認哪一筆符合。")
            if match:
                if intent.attribute:
                    return self._attribute_result(intent, event, wrap(event, hop))
                direction = "往後" if intent.direction == "next" else "往前"
                return RecallResult(intent.task, "answered", f"按旅程紀錄{direction}數第 {hop} 站是「{event['place_name']}」。",
                                    [wrap(event, hop)], True, 1)
        if intent.hop is None and len(steps) > HOP_LIMIT:
            return RecallResult(intent.task, "insufficient_evidence",
                                f"前 {HOP_LIMIT} 站內未查到符合的足跡，更遠的範圍尚未核對。", complete=False)
        return RecallResult(intent.task, "insufficient_evidence", "這次查詢的旅程範圍內，沒有足夠的足跡紀錄可確認。", complete=True)

    def _single_temporal_match(self, intent, steps, filters, wrap):
        matches = []
        unknown = False
        scan = steps if intent.end_anchor else steps[:HOP_LIMIT]
        to_identify = set()
        if intent.end_anchor and not (intent.condition or filters.get("selected_target")):
            strong, _ = _related_visits(intent.target, scan, require_two_cues=True)
            to_identify = {event["id"] for event in strong}
        for hop, event in enumerate(scan, 1):
            match = self._matches(event, intent, filters)
            if match and intent.end_anchor and not (intent.condition or filters.get("selected_target")):
                match = event["id"] in to_identify or (None if _has_recall_overlap(intent.target, event) else False)
            if match is None:
                unknown = True
            elif match:
                matches.append((event, hop))
        if len(matches) > 1:
            if intent.place_identity and not intent.attribute and all(
                _verified_same_place(matches[0][0], event) for event, _ in matches[1:]
            ):
                event, hop = matches[0]
                return RecallResult(intent.task, "answered", f"這段紀錄中符合的是「{event['place_name']}」。",
                                    [wrap(event, hop)], complete=not unknown and len(scan) == len(steps), total_matches=1)
            return self._clarify(intent, "有多筆足跡符合。記得是哪個地點、什麼時段或其他細節嗎？",
                                 (wrap(event, hop) for event, hop in matches))
        if len(steps) > len(scan):
            next_date = steps[HOP_LIMIT]["date"]
            boundary = filters.get("date_to" if intent.direction == "next" else "date_from")
            beyond_requested_dates = boundary and (
                next_date > boundary if intent.direction == "next" else next_date < boundary
            )
            if not beyond_requested_dates:
                return RecallResult(intent.task, "insufficient_evidence",
                                    f"只核對了 {HOP_LIMIT} 站，更遠的紀錄尚未確認，無法確定唯一足跡。",
                                    complete=False)
        if unknown:
            if intent.end_anchor:
                plausible = [wrap(event, hop) for hop, event in enumerate(scan, 1)
                             if self._matches(event, intent, filters) is not False
                             and _has_recall_overlap(intent.target, event)]
                if plausible:
                    return self._clarify(intent, "已定位起訖足跡，還需要確認中間的哪一筆符合。", plausible[:5])
            return RecallResult(intent.task, "insufficient_evidence",
                                "有足跡缺少判斷條件所需的資料，無法確認是哪一筆。", complete=False)
        if not matches:
            return RecallResult(intent.task, "insufficient_evidence", "這段紀錄裡查不到符合的足跡。", complete=True)
        event, hop = matches[0]
        item = wrap(event, hop)
        if intent.attribute:
            return self._attribute_result(intent, event, item)
        return RecallResult(intent.task, "answered", f"這段紀錄中符合的是「{event['place_name']}」。",
                            [item], True, 1)

    def _range_result(self, intent, events, filters, limit, *, wrap=None, revisit_anchor=None):
        selected = []
        revisits = []
        unknown = 0
        for hop, event in enumerate(events, 1):
            match = self._matches(event, intent, filters)
            revisit = revisit_anchor and _same_named_venue(revisit_anchor, event) and self._matches(
                event, replace(intent, condition=None, target_venues=()), filters
            ) is True
            if revisit:
                revisits.append(event)
            if match or revisit:
                selected.append((event, hop))
            elif match is None:
                unknown += 1
        if intent.attribute and selected:
            return self._attribute_range(intent, selected, unknown, limit, wrap)
        size = len(selected)
        if not size:
            return RecallResult(intent.task, "insufficient_evidence", "指定範圍內沒有足夠的足跡紀錄可確認。",
                                complete=not bool(unknown), total_matches=0)
        complete = size <= limit and unknown == 0
        summary = f"指定範圍內有 {size} 筆可確認的足跡。"
        if revisit_anchor:
            revisit_ids = {event["id"] for event in revisits}
            dates = "、".join(event["date"] for event, _ in selected[:limit] if event["id"] in revisit_ids)
            summary += f"其中 {len(revisits)} 筆可核對為重訪同一地點。"
            if dates:
                summary += f"重訪日期：{dates}。"
        if size > limit:
            summary += f"目前顯示前 {limit} 筆。"
        if unknown:
            summary += f"另有 {unknown} 筆缺少判斷所需的時間或類別，結果可能未完整。"
        items = [wrap(event, hop) if wrap else _event_item(event) for event, hop in selected[:limit]]
        return RecallResult(intent.task, "answered", summary, items, complete, size)

    @staticmethod
    def _attribute_result(intent, event, item):
        detail = _record_attribute(intent.attribute, event)
        if detail:
            return RecallResult(intent.task, "answered", f"「{event['place_name']}」的手記寫著「{detail}」。",
                                [item], True, 1)
        label = _ATTRIBUTE_LABELS[intent.attribute]
        return RecallResult(intent.task, "insufficient_evidence", f"找到「{event['place_name']}」的足跡，但沒有{label}紀錄。",
                            [item], False, 0)

    @staticmethod
    def _attribute_range(intent, selected, unknown, limit, wrap):
        details = [(event, hop, _record_attribute(intent.attribute, event)) for event, hop in selected]
        documented = [(event, hop, detail) for event, hop, detail in details if detail]
        missing = len(selected) - len(documented) + unknown
        label = _ATTRIBUTE_LABELS[intent.attribute]
        if not documented:
            items = [wrap(event, hop) if wrap else _event_item(event) for event, hop in selected[:limit]]
            return RecallResult(intent.task, "insufficient_evidence", f"符合的足跡沒有足夠的{label}紀錄。",
                                items, False, 0)
        snippets = [f"「{event['place_name']}」記了「{detail}」" for event, _, detail in documented[:limit]]
        summary = "。".join(snippets) + "。"
        if missing:
            summary += f"另有 {missing} 筆資料不完整。"
        if len(documented) > limit:
            summary += f"目前列出前 {limit} 筆。"
        items = [wrap(event, hop) if wrap else _event_item(event) for event, hop, _ in documented[:limit]]
        return RecallResult(intent.task, "answered", summary, items, missing == 0 and len(documented) <= limit,
                            len(documented))

    def _association(self, owner_id, intent, filters, limit, context, retrieval_query):
        events = self._events(owner_id, {"record_scope": "trip", "excluded_trip_ids": filters.get("excluded_trip_ids", ()),
                                         "excluded_event_ids": filters.get("excluded_anchor_ids", ())})
        named = [event for event in events if mentions_anchor_name(intent.target, event["place_name"])]
        masked = _QUOTES.sub(lambda match: " " * len(match[0]), intent.target)
        other_trip = _OTHER.search(masked)
        reference_part = masked[:other_trip.start()] if other_trip else ""
        dates = list(_DATE.finditer(reference_part))
        reference_day = None
        if dates:
            if not re.search(r"除了|先前|原先|上次|本來|之前|參照|那[趟次]|這[趟次]", reference_part):
                return self._clarify(intent, "這個日期是參照的到訪，還是要找的另一次到訪？")
            try:
                if len(dates) != 1:
                    raise ValueError
                reference_day = date(*(int(part) for part in dates[0].groups())).isoformat()
            except ValueError:
                return self._clarify(intent, "請提供單一、有效的參照到訪日期。")
        reference = None
        if named:
            length = max(len(normalize_hint(event["place_name"])) for event in named)
            exact = [event for event in named if len(normalize_hint(event["place_name"])) == length
                     and (not reference_day or event["date"] == reference_day)]
            if len(exact) == 1:
                reference = exact[0]
        elif re.search(r"那次|那趟|那一站|那天|那間|那家|那裡|這次|\b(?:that|there)\b", intent.target, re.IGNORECASE):
            anchored = self._context(owner_id, context)
            if anchored and (not reference_day or anchored[0]["date"] == reference_day):
                reference = anchored[0]
        if not reference:
            return self._clarify(intent, "你想跟哪一次到訪比較？請提供旅程或地點。")
        eligible = list(self._events(owner_id, {**filters, "record_scope": "trip"}, excluded_trip=reference["trip_id"]))
        if not eligible:
            return RecallResult(intent.task, "insufficient_evidence", "其他手記中沒有足夠的足跡可供比較。")
        if _REVISIT.search(masked):
            visits = sorted(
                (event for event in eligible if _same_named_venue(reference, event)),
                key=lambda event: (event["date"], event["trip_id"], event["position"]),
            )
            if not visits:
                return RecallResult(intent.task, "insufficient_evidence", "其他手記中未找到相符的同名地點紀錄。")
            return RecallResult(intent.task, "answered", f"其他手記有 {len(visits)} 筆相符的地點紀錄。",
                                [_event_item(event) for event in visits[:limit]], len(visits) <= limit, len(visits))
        query = " ".join((retrieval_query or intent.target, reference["place_name"], reference["category"], reference["notes"][:500]))
        ranks, _, _, status = self._hybrid(owner_id, query, eligible, filters=filters)
        items = [{"event": event, "score": score, "reasons": reasons, "relation": None}
                 for event, score, reasons in ranks[:limit] if score > 0]
        if not items:
            return RecallResult(intent.task, "insufficient_evidence", "其他手記中的相似經驗無法確認。", vector_status=status)
        return RecallResult(intent.task, "answered", "這些是其他手記中的比對候選，可查看個別足跡確認。",
                            items, vector_status=status)

    def _comparison(self, owner_id, intent, filters, limit, context):
        effective = {**filters, "date_from": intent.date_from, "date_to": intent.date_to}
        if _DAY.search(intent.target) and not (intent.date_from or intent.date_to):
            anchored = self._context(owner_id, context)
            if not anchored:
                return self._clarify(intent, "你想統計哪一天？請提供日期或指明是哪趟旅程。")
            anchor, detail = anchored
            if filters.get("trip_id") and detail["trip"]["id"] != filters["trip_id"]:
                return self._clarify(intent, "對話裡的日期不在選定手記內。請重新指定日期。")
            effective.update(date_from=anchor["date"], date_to=anchor["date"], trip_id=anchor["trip_id"])
        if intent.time_from and not (intent.date_from or intent.date_to or filters.get("trip_id")):
            return self._clarify(intent, "請先指定要統計的日期或旅程。")
        all_events = list(self._events(owner_id, effective))
        matched = [(event, self._matches(event, intent, effective)) for event in all_events]
        selected = [event for event, qualifies in matched if qualifies is True]
        unknown = sum(qualifies is None for _, qualifies in matched)
        if re.search(r"最(?:貴|便宜)|\b(?:cheapest|most expensive)\b", intent.target, re.IGNORECASE):
            comparable = []
            for event in selected:
                amounts = list(_AMOUNT.finditer(event["notes"]))
                if len(amounts) == 1:
                    unit, currency, raw = amounts[0].groups()
                    comparable.append((event, unit, {"NT$": "TWD", "US$": "USD"}.get(currency.upper(), currency.upper()),
                                       Decimal(raw.replace(",", ""))))
            if len(comparable) < 2 or len({(unit, currency) for _, unit, currency, _ in comparable}) != 1:
                return RecallResult(intent.task, "insufficient_evidence", "缺少至少兩筆同幣別、同計價單位的明確金額，無法比較。")
            find = min if re.search(r"便宜|cheapest", intent.target, re.IGNORECASE) else max
            amount = find(row[3] for row in comparable)
            winners = [event for event, _, _, value in comparable if value == amount]
            _, unit, currency, _ = comparable[0]
            summary = f"在 {len(comparable)} 筆有可比金額的紀錄中，符合的金額為 {unit} {currency} {amount}。"
            missing = len(selected) - len(comparable) + unknown
            if missing:
                summary += f"另有 {missing} 筆無法納入比較。"
            return RecallResult(intent.task, "answered", summary, [_event_item(event) for event in winners[:limit]],
                                missing == 0 and len(winners) <= limit, len(winners))
        if not re.search(r"統計|分組|分別幾|各有幾|幾(?:站|筆|次|家|個|間)|\b(?:how many|count)\b", intent.target, re.IGNORECASE):
            return self._clarify(intent, "你想比較足跡次數、類別，還是有明確金額的消費？")
        if not selected and unknown:
            return RecallResult(intent.task, "insufficient_evidence", "缺少分類或時間，無法得出可靠的統計。", complete=False)
        if re.search(r"分類|類別|分組|各有幾", intent.target):
            groups = Counter(event["category"] for event in selected)
            reply = f"共 {len(selected)} 筆。" + "、".join(f"{key} {count} 筆" for key, count in sorted(groups.items()))
        else:
            reply = f"在指定範圍內共有 {len(selected)} 筆可核對的足跡。"
        if unknown:
            reply += f"另有 {unknown} 筆無法判定，未計入。"
        return RecallResult(intent.task, "answered", reply, [_event_item(event) for event in selected[:limit]],
                            unknown == 0 and len(selected) <= limit, len(selected))

    def _attribute(self, owner_id, intent, filters, context):
        events = list(self._events(owner_id, filters))
        events = [event for event in events if self._matches(event, intent, filters)]
        if filters.get("selected_target") and len(events) == 1:
            return self._attribute_result(intent, events[0], _event_item(events[0]))
        candidates, _ = _related_visits(intent.target, events, require_two_cues=True)
        if not candidates and re.fullmatch(
            r"(?:那餐|那一餐|那間店|那家店|那次)[,，\s]*(?:我(?:們)?\s*)?(?:到底\s*)?"
            r"(?:吃了?什麼|點了?什麼|花了?多少(?:錢)?)\s*[?？。]?", intent.target,
        ):
            current = self._context(owner_id, context)
            if current and any(event["id"] == current[0]["id"] for event in events):
                candidates = [current[0]]
        if len(candidates) > 1:
            return self._clarify(intent, "有多筆足跡符合。記得日期或是哪趟旅程嗎？", map(_event_item, candidates))
        if not candidates:
            if request := filters.get("_expansion"):
                ranked, _, _, _ = self._hybrid(owner_id, intent.target, events, filters=filters)
                augmented = self._expanded_ranks(owner_id, ranked, events, filters, request, "target", intent.target)
                if augmented is not ranked:
                    return self._clarify(intent, "想查哪一筆足跡？可以提供地點或日期。",
                                         (_event_item(event) for event, *_ in augmented[:5]))
            return self._clarify(intent, "想查哪一筆足跡？可以提供地點或日期。")
        event = candidates[0]
        return self._attribute_result(intent, event, _event_item(event))

    def _premise(self, owner_id, intent, filters):
        uncertain = bool(_ASK_PLACE.search(intent.target) and (
            _UNCERTAIN_PREMISE.search(intent.target) or _CONFIRM.search(intent.target)
        ))
        matches, by_name = _related_visits(
            intent.target, self._events(owner_id, filters), require_two_cues=uncertain,
        )
        if len(matches) > 1:
            return self._clarify(intent, "有多筆足跡符合，可以指定是哪次旅程嗎？")
        if not matches:
            if uncertain:
                return self._clarify(intent, "還無法確認你指的足跡。能補充當時做了什麼或是哪趟旅程嗎？")
            return None
        event = matches[0]
        asserted = intent.target.replace(normalize_hint(event["place_name"]), "") if by_name else intent.target
        city = _CITY.search(asserted)
        day = _DATE.search(asserted)
        try:
            asked_date = date(*(int(part) for part in day.groups())).isoformat() if day else None
        except ValueError:
            return self._clarify(intent, "請確認你指的日期。")
        diff = (city and event["city"] and city.group(1) not in normalize_hint(event["city"])) or (
            asked_date and asked_date != event["date"])
        if diff:
            label = f"「{event['place_name']}」的紀錄為 {event['date']}"
            if event["city"]:
                label += f"，地點在{event['city']}"
            return RecallResult(intent.task, "answered", f"{label}，與提問中的地點或日期不同。", [_event_item(event)],
                                corrected_premise=True)
        return RecallResult(intent.task, "answered", f"目前有「{event['place_name']}」的紀錄，可查看足跡確認。",
                            [_event_item(event)])

    def direct_recall(self, owner_id, question, *, filters=None, limit=10, context=None):
        """Return only source-supported visit candidates for explicit recall requests."""
        filters = filters or {}
        intent = self.classify(question, filters)
        text = normalize_hint(question)
        events = self._events(owner_id, filters)
        events = [event for event in events if self._matches(event, intent, filters)]
        if filters.get("selected_target"):
            matched = events
        else:
            matched, _ = _related_visits(text, events, require_two_cues=True)
        if not matched and not filters.get("selected_target"):
            patterns = [pattern for pattern in _CLUE_PATTERNS if re.search(pattern, text)]
            if len(patterns) >= 2:
                matched = [event for event in events if all(re.search(pattern, _visit_text(event)) for pattern in patterns)]
        if not matched:
            plausible = [event for event in events if _has_recall_overlap(text, event)]
            request = filters.get("_expansion")
            if not request and self.expansion and _FUZZY_QUESTION.search(text) and events:
                request = self._expansion_request(owner_id, question, filters, context)
            ranked = []
            if plausible or request:
                ranked, _, _, _ = self._hybrid(owner_id, text, events, filters=filters)
            if request:
                augmented = self._expanded_ranks(owner_id, ranked, events, filters, request, "target", text)
                if augmented is not ranked:
                    plausible = list({event["id"]: event for event in
                                      [*plausible, *(event for event, *_ in augmented[:limit])]}.values())
                    ranked = augmented
            if not plausible:
                return RecallResult(intent.task, "insufficient_evidence", "目前找不到足夠線索可以確認是哪筆足跡。")
            priority = {event["id"]: rank for rank, (event, *_) in enumerate(ranked)}
            plausible.sort(key=lambda event: (-_soft_clue_score(filters.get("soft_target_clues", ()), event),
                                              priority.get(event["id"], len(priority)), event["id"]))
            return self._clarify(intent, "有幾筆足跡可能相關，可以補充當時的日期或活動嗎？",
                                 map(_event_item, plausible[:limit]))
        ranked, _, _, status = self._hybrid(owner_id, text, matched, filters=filters)
        priority = {event["id"]: rank for rank, (event, *_) in enumerate(ranked)}
        matched = sorted(matched, key=lambda event: (-_soft_clue_score(filters.get("soft_target_clues", ()), event),
                                                     priority.get(event["id"], len(priority)), event["id"]))
        if len(matched) == 1 or (intent.place_identity and not intent.attribute and all(
            _verified_same_place(matched[0], event) for event in matched[1:]
        )):
            event = matched[0]
            if intent.attribute:
                return self._attribute_result(intent, event, _event_item(event))
            return RecallResult(intent.task, "answered", f"符合的足跡是「{event['place_name']}」。",
                                [_event_item(event)], True, 1, status)
        return self._clarify(intent, "有多筆符合的足跡，可以補充是哪一次嗎？",
                             map(_event_item, matched[:limit]))

    def resolve(self, owner_id, question, *, filters=None, limit=10, context=None, retrieval_query=None):
        if not question.strip():
            return None
        filters = filters or {}
        limit = max(1, min(limit, 50))
        request = self._expansion_request(owner_id, question, filters, context)
        intent = self._assisted_intent(question, filters, request)
        if intent.task == "direct":
            return None
        if not self.temporal_enabled and intent.task not in {"attribute_query", "premise"}:
            return None
        if request:
            filters = {**filters, "_expansion": request}
        if intent.task == "clarify":
            result = self._clarify(intent, intent.reason)
            if self.anchor_limit is not None:
                direct = self.direct_recall(owner_id, question, filters=filters, limit=3, context=context)
                result.candidates = direct.candidates or direct.items
            return result
        if intent.task == "associative":
            return self._association(owner_id, intent, filters, limit, context, retrieval_query)
        if intent.task == "comparison":
            return self._comparison(owner_id, intent, filters, limit, context)
        if intent.task == "attribute_query":
            return self._attribute(owner_id, intent, filters, context)
        if intent.task == "premise":
            return self._premise(owner_id, intent, filters)
        result = self._temporal(owner_id, intent, filters, limit, context)
        if intent.alternatives:
            readings = [result, *(self._temporal(owner_id, other, filters, limit, context)
                                  for other in intent.alternatives)]
            if not self._agreed_answers(intent, readings):
                return self._clarify(intent, "你指緊接的那一站，還是後續第一筆符合這項活動的足跡？")
        if request and result.candidate_role == "target" and len(result.candidates) > 1:
            events = [item["event"] for item in result.candidates]
            ranked, _, _, _ = self._hybrid(owner_id, intent.target, events, filters=filters)
            augmented = self._expanded_ranks(owner_id, ranked, events, filters, request, "target", intent.target)
            if augmented is not ranked:
                by_id = {event["id"]: rank for rank, (event, *_) in enumerate(augmented)}
                result.candidates.sort(key=lambda item: by_id.get(item["event"]["id"], len(by_id)))
        if self.anchor_limit is not None and result.candidate_role == "target" and result.candidates:
            clues = filters.get("soft_target_clues", ())
            result.candidates.sort(key=lambda item: -_soft_clue_score(clues, item["event"]))
        return result

    def verify_evidence(self, owner_id, evidence):
        try:
            proof = TemporalEvidence.model_validate(evidence)
        except ValidationError:
            return False
        detail = self._path_detail(owner_id, proof.trip_id) if proof.source == "NEXT" else self.repository.get_trip_detail(owner_id, proof.trip_id)
        if not detail or detail["trip"]["version"] != proof.trip_version:
            return False
        if proof.hops < 1 or len(proof.steps) != proof.hops + 1 or proof.steps[0].event_id != proof.anchor_id:
            return False
        events = {event["id"]: event for event in detail["events"]}
        path = []
        steps = proof.steps
        if proof.end_steps is not None:
            if (proof.direction != "next" or len(proof.end_steps) < 2 or proof.end_steps[0] != proof.steps[-1]):
                return False
            steps = [*proof.steps, *proof.end_steps[1:]]
        for step in steps:
            event = events.get(step.event_id)
            if not event or (event["position"], event["version"], event["date"], event["place_name"]) != (
                step.position, step.version, step.date, step.place_name,
            ):
                return False
            path.append(event)
        return _path_is_contiguous(path, 1 if proof.direction == "next" else -1) and (
            proof.source == "position" or (self.graph_available and _has_edges(detail, path, proof.direction))
        )
