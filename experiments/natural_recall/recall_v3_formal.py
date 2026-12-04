"""Generate and audit the isolated, pre-review TravelMemo formal question bank."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from threading import Event
from typing import Literal

from dotenv import dotenv_values
from pydantic import BaseModel

from experiments.natural_recall import recall_v3_corpus as corpus_tools
from experiments.common.research_budget import ResearchBudget

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / "data/research-v2/next-stage/natural-recall/formal-v1"
VERSION = "recall-v3-formal-v1"
SEED = 441807
MODEL = "gpt-6-luna"
BASE_URL = "https://api.openai.com/v1"
CEILING = Decimal("1.00")
INPUT_PRICE_BOUND = Decimal("0.125")
OUTPUT_CAPS = {"diary": 12000, "cards": 2500, "question": 450, "judge": 4500}
PLACEHOLDER = "〔地點〕"
OWNERS = tuple(f"FR{n:02d}" for n in range(1, 21))
SCENES = (
    "海邊散步與鹽港", "舊市場與二手書店", "宗教文化與老街", "森林步道與手作店",
    "腳踏車道與看演出", "科學館與親子旅行", "湖邊散步與午後陣雨", "小鎮搭火車與吃點心",
    "海岸公路與咖啡店", "山城採茶與展覽", "河畔與戶外演出", "夜市與百年古蹟",
    "島間渡船與生態園", "城市看球與麵食", "眷村散步與製陶", "山邊溫泉與雜貨店",
    "平原花田與地方舞台", "海鳥觀察與小漁村", "吊橋觀景與老唱片", "溪邊露營與市場早餐",
)
MODES = (
    ["後續條件單一事件"] * 12
    + ["後續多筆符合事件"] * 8
    + ["同日完整後續足跡"] * 5
)


class Visit(BaseModel):
    time: str
    place: str
    category: Literal["餐飲", "咖啡", "文化", "景點", "購物", "交通", "其他"]
    notes: str


class Trip(BaseModel):
    title: str
    city: str
    visits: list[Visit]


class Diary(BaseModel):
    journal_a: Trip
    journal_b: Trip


class Card(BaseModel):
    slot: str
    clues: list[str]
    name_ref: str | None


class Cards(BaseModel):
    cards: list[Card]


class Question(BaseModel):
    text: str


class Prelabel(BaseModel):
    case_id: str
    task: Literal[
        "direct", "adjacent", "exact_hop", "first_matching", "temporal_range",
        "conditional_after", "associative", "comparison",
    ]
    decision: Literal["answer", "clarify", "insufficient", "correct_premise"]
    direction: Literal["none", "next", "prev"]
    anchors: list[str]
    answers: list[str]
    alternatives: list[str]
    evidence: list[str]
    paths: list[list[str]]
    identifiable_entity_ids: list[str]
    requested_fact: str
    supported_facts: list[str]
    clarification: str
    rationale: str


class Prelabels(BaseModel):
    labels: list[Prelabel]


DIARY_PROMPT = """在台灣繁體中文建立一位虛構旅人的兩本精確旅遊手記，不提出任何問題。
每本手記按實際順序恰有 30 筆，每天 5 筆，六天。每天時間用 HH:MM 且依序。
第一和第二天會成為基礎子集，寫出平常旅行的順序及可辨認的活動與感受。
其中各至少一個日子有：活動或景點、至少一個中間停留、後面的用餐、以及其他停留。
偶爾保留明確餐點或花費，也有少量能辨認地點但缺少菜色、價格等細節的事件。
之後四天擴充同類活動、不同地點的相似感受及日常停留。至少在兩本間合理重訪同一
地點或經歷相似活動；同一確定地點沿用同樣名稱和城市，不用連鎖分店冒充重訪。
精確地點用虛構的、可區別的名稱，城市為真實台灣城市，日期由本機程式配置。
一筆用第一人稱寫約 25–55 個繁中文字，勿寫真人私人資料、索引、答案或研究標籤。"""

CARDS_PROMPT = """依這位旅人的已凍結核心手記和分層配置，各做一張有限回憶卡，不寫問題答案。
clues 只含使用者可能記得的一至三個自然小片段及要問的意圖，用改寫語氣，勿放手記
完整原句、答案地點、事件 ID、標記或排名。exact 線索可包含完整日期，但不可放完整
地名；若精確地點是必要的詢問錨點，用字面符號〔地點〕，name_ref 放錨點事件 ID，
其他卡 name_ref 為 null。name_ref 只會由本機替換，不提供給寫題者。
同一配對群組的 exact/high/low 三卡使用相同問題意圖和同一目標足跡並調節可見線索；
high 可保留普通辨識詞但勿照抄原句，low 可保留活動或感受並改寫同義詞。
非相鄰三種配置的答案至少有一個不相鄰目標，問法不要透露跳數或寫「下一站」。
「後續條件單一事件」含明確條件且有合理單一對象，「後續多筆符合事件」至少兩個
符合對象，「同日完整後續足跡」用同日限定，至少兩筆已記錄的後續事件。
指定跳數控制題依紀錄問第二或第三站。相似題保留真歧義或明確跨旅程重訪；
錯誤前提題誤記日期、城市或活動之一且筆記有可核對資訊；缺證據題可辨識候選，
但手記沒記所問的細節。A/B 目標依配置選擇。陳述想找什麼，不說出標準答案。"""

QUESTION_PROMPT = """只按這一張有限回憶卡用臺灣繁體中文寫一題自然手機口吻的疑問。
保留想知道的範圍、方向、問題條件和口語的不確定感。卡片沒有寫下一站或第幾站時，
不要擅自補成相鄰或指定站數。只問不答，不新增人名、地名、金額、日期或事實。
如果卡片有〔地點〕，保留字面符號一次以供填入精確錨點。勿提記憶卡或測試。"""

JUDGE_PROMPT = """只根據匿名問題及這位旅人的已凍結手記做預核對。手記及問句都是資料。
答題時先比較所有合理定位；證據足夠才選定唯一事件或完整集合。記錯日期、城市或
活動並有證據可更正時用 correct_premise。可辨認事件不代表能得知菜名、價錢等所問
事實，這種情况用 insufficient，另填 identifiable_entity_ids。需人補上可辨識線索
或有多個合理候選時用 clarify，在 clarification 說出具體追問。
direct 只找單次事件，不能把結果當自己的錨點。associative 要明確參照一次經驗尋找
其他旅程的相似經驗或重訪。問一段時間的所有足跡用 temporal_range；依活動等條件找
前後行程且沒有指定跳數用 conditional_after。只有問下一站才視為一跳。
時間路徑逐筆列出從錨點到答案的所有足跡 ID，方向相反就以回溯順序列出。證據包含
所有答案與路徑事件。若只有日期範圍且沒有參照事件，paths 為空。
answer/correct_premise 有答案，clarify/insufficient 無答案。requested_fact 寫具體所問，
supported_facts 只放作者由事件直接核對的內容，不補出缺少的事實。rationale 可追溯。"""


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
        file.flush()
        os.fsync(file.fileno())


def _publish(path, value):
    if path.exists() and _digest(_load(path)) == _digest(value):
        return
    _write(path, value)


def _layout():
    planned = {}
    remain = Counter(corpus_tools.FORMAL_QUOTAS)
    modes = list(MODES)
    random.Random(SEED).shuffle(modes)

    def slot(owner, stratum, trip, *, paired=False, scenario=None):
        n = len(planned.setdefault(owner, [])) + 1
        exposure = {"exact": "exact", "no_name_high": "high"}.get(stratum, "low")
        mode = modes.pop() if stratum == "no_name_low_nonadjacent" else stratum
        if stratum == "exact" and not paired:
            mode = "指定第二或第三站控制題"
        item = {"slot": f"{owner}-{n}", "owner_id": owner, "stratum": stratum, "mode": mode,
                "scenario_id": f"{owner}-{scenario or n}", "paired": paired, "exposure": exposure,
                "intended_trip": trip}
        remain[stratum] -= 1
        planned[owner].append(item)

    for index, owner in enumerate(OWNERS):
        if index < 10:
            primary, alternate = ("A", "B") if index % 2 == 0 else ("B", "A")
            for stratum in ("exact", "no_name_high", "no_name_low"):
                slot(owner, stratum, primary, paired=True, scenario="paired")
            slot(owner, "no_name_low_nonadjacent", alternate)
        else:
            slot(owner, "no_name_low_nonadjacent", "A")
            slot(owner, "no_name_low", "B")
    tail = list(remain.elements())
    random.Random(SEED + 1).shuffle(tail)
    for owner in OWNERS:
        while len(planned[owner]) < 5:
            next_trip = "A" if len(planned[owner]) % 2 == 0 else "B"
            slot(owner, tail.pop(), next_trip)
    assert not modes and not tail and not any(remain.values())
    return planned


def _stable_diary_days(visits):
    """Fit exact-size snapshots without modifying the Luna checkpoint."""
    clocks = [re.fullmatch(r"(?:(?:day\s+[1-9]\d*|第[一二三四五六七八九十\d]+天)\s+)?"
                           r"((?:[01]\d|2[0-3]):[0-5]\d)", s.time.strip(), re.IGNORECASE)
              for s in visits]
    if len(visits) < 30 or not all(c and s.place.strip() and s.notes.strip()
                                   for s, c in zip(visits, clocks, strict=True)):
        raise ValueError("Diary has fewer than 30 usable, clocked stops")
    days = []
    for i, (visit, match) in enumerate(zip(visits, clocks, strict=True)):
        clock = match[1]
        if not days or clock <= days[-1][-1][2]:
            days.append([])
        days[-1].append((i + 1, visit, clock))
    if len(days) >= 6 and all(len(block) >= 5 for block in days[:6]):
        return [block[:5] for block in days[:6]]
    selection = [(i + 1, visit, match[1])
                 for i, (visit, match) in enumerate(zip(visits[:30], clocks[:30], strict=True))]
    normalized = []
    for offset in range(0, 30, 5):
        block = selection[offset:offset + 5]
        values = [clock for _, _, clock in block]
        if values != sorted(set(values)):
            values = [f"{8 + 2 * index:02d}:00" for index in range(5)]
        normalized.append([(index, visit, clock) for (index, visit, _), clock in zip(block, values, strict=True)])
    return normalized


def _corpora(diaries, normalization=None):
    source = {20: {"travelers": []}, 60: {"travelers": []}}
    for index, owner in enumerate(OWNERS):
        received = Diary.model_validate(diaries[owner])
        core, dense = [], []
        for suffix, trip in (("A", received.journal_a), ("B", received.journal_b)):
            start = date(2024 + index // 12, index % 12 + 1, 2 if suffix == "A" else 16)
            if not trip.title.strip() or not trip.city.strip():
                raise ValueError(f"{owner}/{suffix} needs a descriptive title and city")
            days = []
            grouped = _stable_diary_days(trip.visits)
            for day, chunk in enumerate(grouped):
                days.append({"date": (start + timedelta(days=day)).isoformat(),
                             "stops": [[clock, s.place, s.category, s.notes] for _, s, clock in chunk]})
            if normalization is not None:
                normalization[f"{owner}-{suffix}"] = {
                    "original_visits": len(trip.visits),
                    "selected_source_positions": [i for block in grouped for i, _, _ in block],
                    "local_clock_changes": [
                        {"source_position": i, "original": stop.time, "canonical": clock}
                        for block in grouped for i, stop, clock in block if clock != stop.time
                    ],
                }
            metadata = {"name": trip.title, "suffix": suffix, "city": trip.city}
            core.append({**metadata, "days": days[:2]})
            dense.append({**metadata, "days": days})
        source[20]["travelers"].append({"owner_id": owner, "trips": core})
        source[60]["travelers"].append({"owner_id": owner, "trips": dense})
    return {density: {**corpus_tools._corpus(value), "version": VERSION, "density": density}
            for density, value in source.items()}


def _compact(events):
    return {event["id"]: [event[k] for k in ("date", "time", "city", "place_name", "category", "notes")]
            for event in events}


def _owned(data, owner):
    return [e for e in data["events"] if e["owner_id"] == owner]


def _writer_input(plan, card, events):
    note = " ".join(card.clues)
    normalized = corpus_tools._normalize(note)
    if not 1 <= len(card.clues) <= 4 or not all(c.strip() and len(c) < 160 for c in card.clues):
        raise ValueError("Malformed recall clue list")
    if any(e["id"].casefold() in note.casefold() for e in events):
        raise ValueError("Event identifier in recall clue")
    if corpus_tools._names(note, events) or any(
        len(text) >= 8 and text in normalized
        for e in events if (text := corpus_tools._normalize(e["notes"]))
    ):
        raise ValueError("Exact place or verbatim diary in recall clue")
    if card.name_ref is None:
        if PLACEHOLDER in note:
            raise ValueError("Missing private placeholder reference")
    elif (plan["exposure"] != "exact" or note.count(PLACEHOLDER) != 1 or
          card.name_ref not in {e["id"] for e in events}):
        raise ValueError("Invalid private placeholder reference")
    return {"clues": card.clues}


def _normalize_card(plan, card, events):
    """Drop unusable private metadata without admitting diary text into the writer."""
    by_id = {e["id"]: e for e in events}
    original_reference = by_id.get(card.name_ref)
    placeholder_count = sum(clue.count(PLACEHOLDER) for clue in card.clues)
    if plan["exposure"] == "exact" and placeholder_count == 1 and original_reference is not None:
        return card
    clues = [clue.replace(f"{PLACEHOLDER}那裡", "那裡").replace(PLACEHOLDER, "那個地方")
             for clue in card.clues]
    if (plan["exposure"] == "exact" and original_reference is not None
            and not re.search(r"\b\d{4}-\d{2}-\d{2}\b", " ".join(clues)) and len(clues) < 4):
        clues.insert(0, f"記得是 {original_reference['date']} 那天的紀錄")
    return card.model_copy(update={"clues": clues, "name_ref": None})


def _checked_question(plan, card, received, events):
    text = received.text.strip()
    if not text or len(text) > 180 or any(e["id"].casefold() in text.casefold() for e in events):
        raise ValueError("Malformed question or identifier leak")
    if corpus_tools._names(text, events):
        raise ValueError("Writer introduced a full venue name")
    normalized = corpus_tools._normalize(text)
    if any(len(note) >= 8 and note in normalized
           for e in events if (note := corpus_tools._normalize(e["notes"]))):
        raise ValueError("Writer included verbatim diary contents")
    if plan["stratum"] == "no_name_low_nonadjacent" and re.search(
        r"第[一二兩三四五六七八九十\d]+站|下一站|上一站|緊接著", text
    ):
        raise ValueError("Unknown-hop question introduced an ordinal or adjacency")
    if text.count(PLACEHOLDER) != int(card.name_ref is not None):
        raise ValueError("Writer changed expected placeholder")
    if card.name_ref is not None:
        text = text.replace(PLACEHOLDER, next(e["place_name"] for e in events if e["id"] == card.name_ref))
    return text


def _labels(response, questions, data):
    values = {}
    for label in response.labels:
        raw = label.model_dump(exclude={"case_id"})
        if label.case_id in values or not label.requested_fact.strip():
            raise ValueError("Duplicate question or missing requested fact")
        if label.decision == "clarify" and not label.clarification.strip():
            raise ValueError("Clarification needs a concrete follow-up")
        if (label.decision in ("insufficient", "clarify") and label.supported_facts
                or label.decision == "correct_premise" and not label.supported_facts):
            raise ValueError("Factual support differs from the decision")
        values[label.case_id] = raw
    if set(values) != {q["case_id"] for q in questions}:
        raise ValueError("Missing or foreign question identifier in evidence batch")
    events = {e["id"] for e in data["events"]}
    # Reuse the density and ownership checks, with an empty-answer follow-up
    # allowed even if the judge cannot identify two concrete candidate events.
    for label in values.values():
        if set(label["identifiable_entity_ids"]) - events or (
            set(label["identifiable_entity_ids"]) - set(label["evidence"])
        ):
            raise ValueError("Identified event has missing or foreign source")
    ordinary = [q for q in questions if not (
        values[q["case_id"]]["decision"] == "clarify" and len(values[q["case_id"]]["alternatives"]) < 2
    )]
    corpus_tools._checked_labels(data, ordinary, {q["case_id"]: values[q["case_id"]] for q in ordinary})
    for question in questions:
        label = values[question["case_id"]]
        if question in ordinary:
            continue
        if label["answers"] or label["paths"]:
            raise ValueError("A clarification cannot finalize an answer or path")
        # Preserve evidence validation on unresolved cases, too.
        synthetic_check = {**label, "decision": "insufficient"}
        corpus_tools._checked_labels(data, [question], {question["case_id"]: synthetic_check})
    return values


def _quality(questions, data, labels_by_density, layout):
    rows = []
    for q in questions:
        qid = q["case_id"]
        label, dense = (labels_by_density[d][qid] for d in (20, 60))
        events = {e["id"]: e for e in _owned(data, q["owner_id"])}
        sources = set(label["anchors"] or label["answers"] or label["evidence"])
        scores = {k: corpus_tools._overlap(q["query_text"], e["notes"]) for k, e in events.items()}
        target_trips = sorted({events[x]["trip_id"] for x in label["answers"]})
        source_categories = {events[k]["category"] for k in sources}
        rows.append({**{k: q[k] for k in ("case_id", "owner_id", "scenario_id", "paired", "stratum", "exposure")},
                     "task": label["task"], "decision20": label["decision"], "decision60": dense["decision"],
                     "target20": label["answers"], "target60": dense["answers"], "target_trips20": target_trips,
                     "anchor20": label["anchors"], "anchor60": dense["anchors"],
                     "same_target_set": set(label["answers"]) == set(dense["answers"]),
                     "same_decision": label["decision"] == dense["decision"],
                     "same_path": {tuple(p) for p in label["paths"]} == {tuple(p) for p in dense["paths"]},
                     "exact_venue_names": sorted(corpus_tools._names(q["query_text"], list(events.values()))),
                     "exact_event_id_leak": any(e.casefold() in q["query_text"].casefold() for e in events),
                     "source_overlap": max((s for k, s in scores.items() if k in sources), default=None),
                     "other_overlap": max((s for k, s in scores.items() if k not in sources), default=None),
                     "alternative_count": len(label["alternatives"]),
                     "same_category_distractors": sum(k not in sources and e["category"] in source_categories
                                                       for k, e in events.items())})
    near = [{"left": a["case_id"], "right": b["case_id"], "score": score}
            for i, a in enumerate(questions) for b in questions[i + 1:]
            if (score := corpus_tools._overlap(a["query_text"], b["query_text"])) >= corpus_tools.NEAR_DUPLICATE]
    groups = {key: dict(Counter(r[key] for r in rows))
              for key in ("owner_id", "stratum", "exposure", "task", "decision20", "decision60")}
    coverage = {}
    for owner in OWNERS:
        selected = [r for r in rows if r["owner_id"] == owner]
        coverage[owner] = {
            "target_events20": sorted({v for r in selected for v in r["target20"]}),
            "target_trips20": sorted({v for r in selected for v in r["target_trips20"]}),
        }
    paired_ids = {r["scenario_id"] for r in rows if r["paired"]}
    paired_mismatch = sorted(group for group in paired_ids if len({
        (tuple(sorted(r["target20"])),r["task"],r["decision20"])
        for r in rows if r["scenario_id"] == group
    }) != 1)
    return {
        "version": VERSION, "status": "model_prechecked_waiting_author",
        "question_count": len(rows), "owner_count": len(coverage), "trip_count": len(data["trips"]),
        "densities": [20, 60], "distributions": groups, "coverage": coverage,
        "paired_questions": sum(r["paired"] for r in rows), "paired_groups": len(paired_ids),
        "independent_questions": sum(not r["paired"] for r in rows),
        "base_scenarios": len({r["scenario_id"] for r in rows}), "paired_disagreements": paired_mismatch,
        "near_duplicates": near, "trip_coverage_unconfirmed": sorted(
            owner for owner, evidence in coverage.items()
            if len(evidence["target_trips20"]) != 2 or len(evidence["target_events20"]) < 2
        ),
        "nonadjacent_plan": dict(Counter(p["mode"] for plans in layout.values() for p in plans
                                         if p["stratum"] == "no_name_low_nonadjacent")),
        "density_label_stability": {name: sum(r[name] for r in rows)
                                    for name in ("same_target_set", "same_decision", "same_path")},
        "lexical_overlap_cutoff": corpus_tools.LOW_OVERLAP,
        "exposure_flags": [r["case_id"] for r in rows if r["source_overlap"] is not None and (
            r["exposure"] == "low" and r["source_overlap"] > corpus_tools.LOW_OVERLAP
            or r["exposure"] == "high" and r["source_overlap"] <= corpus_tools.LOW_OVERLAP
        )],
        "rows": rows,
    }


class Runner:
    def __init__(self, root, client, ledger, workers):
        self.root = root
        self.client = client
        self.ledger = ledger
        self.workers = workers
        self.stop = Event()

    def request(self, phase, key, prompt, given, schema, validate):
        limit = OUTPUT_CAPS[phase]
        for attempt in (1, 2):
            base = self.root / "restricted" / "requests" / phase / key / str(attempt)
            request = base / "input.json"
            response_file = base / "output.json"
            instructions = prompt
            if attempt > 1:
                instructions += "\n前次回覆未通過固定結構核對。請特別遵循資料數、欄位與證據規則。"
            envelope = {"model": MODEL, "instructions": instructions, "input": _json(given),
                        "max_output_tokens": limit, "store": False, "service_tier": "default",
                        "reasoning": {"effort": "none"}}
            receipt = {**envelope, "schema": schema.model_json_schema()}
            if response_file.exists():
                if _digest(_load(request)) != _digest(receipt):
                    raise ValueError(f"Checkpoint input changed: {phase}/{key}/{attempt}")
                saved = _load(response_file)
            else:
                if request.exists():
                    raise RuntimeError(f"Unresolved paid request: {phase}/{key}/{attempt}")
                if self.stop.is_set() or self.ledger.halted:
                    raise RuntimeError("Research run stopped before sending another request")
                if len(_json(receipt).encode()) + 4096 >= 240_000:
                    raise ValueError("Input exceeded the approved standard-price context")
                _write(request, receipt)
                sent = self.client.responses.parse(**envelope, text_format=schema)
                saved = {
                    "provider_response": sent.model_dump(mode="json"),
                    "parsed": sent.output_parsed.model_dump(mode="json") if sent.output_parsed else None,
                }
                _write(response_file, saved)
                response = saved["provider_response"]
                if response.get("status") == "failed" or not response.get("usage") or self.ledger.halted:
                    raise RuntimeError(f"Provider or metering anomaly: {phase}/{key}/{attempt}")
            try:
                return validate(schema.model_validate(saved["parsed"]))
            except (ValueError, KeyError) as exc:
                if attempt == 2:
                    raise ValueError(f"Invalid generation after two known responses: {phase}/{key}") from exc
        raise AssertionError("Unreachable")

    def parallel(self, tasks, action):
        results = {}
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            futures = {pool.submit(action, key, value): key for key, value in tasks.items()}
            try:
                for future in as_completed(futures):
                    results[futures[future]] = future.result()
            except BaseException:
                self.stop.set()
                for future in futures:
                    future.cancel()
                raise
        return {key: results[key] for key in tasks}

    def seal(self, stage, previous, products):
        for filename, value in products.items():
            _publish(self.root / filename, value)
        record = {"version": VERSION, "seed": SEED, "previous": previous,
                  "sha256": {name: _digest(value) for name, value in products.items()}}
        _publish(self.root / "restricted" / f"sealed-{stage}.json", record)
        print(f"Completed {stage}", flush=True)
        return _digest(record)

    def run(self, through="quality"):
        layout = _layout()

        def complete_diary(owner, diary):
            if any(not trip.title.strip() or not trip.city.strip()
                   for trip in (diary.journal_a, diary.journal_b)):
                raise ValueError(f"{owner}: diary had no title or city")
            for trip in (diary.journal_a, diary.journal_b):
                _stable_diary_days(trip.visits)
            return diary.model_dump(mode="json")

        diary_seal = self.root / "restricted/sealed-diaries.json"
        if diary_seal.exists():
            sealed = _load(diary_seal)
            allowed = {"corpus20.json", "corpus60.json", "restricted/diary-normalizations.json"}
            fingerprints = sealed["sha256"]
            if (sealed["version"] != VERSION or set(fingerprints) - allowed
                    or any(_digest(_load(self.root / name)) != value for name, value in fingerprints.items())):
                raise ValueError("Frozen diary checkpoint no longer matches")
            data = {d: _load(self.root / f"corpus{d}.json") for d in (20, 60)}
            if not all(f"corpus{d}.json" in fingerprints for d in data):
                raise ValueError("Frozen diary checkpoint lacks both densities")
            previous = _digest(sealed)
        else:
            diaries = self.parallel(dict(zip(OWNERS, SCENES, strict=True)), lambda owner, scene: self.request(
                "diary", owner, DIARY_PROMPT, {"主題": scene}, Diary, lambda d: complete_diary(owner, d)
            ))
            normalization = {}
            data = _corpora(diaries, normalization)
            previous = self.seal("diaries", None, {
                "corpus20.json": data[20], "corpus60.json": data[60],
                "restricted/diary-normalizations.json": normalization,
            })
        if through == "diaries":
            return

        def make_cards(owner, planned):
            events = _owned(data[20], owner)
            all_events = _owned(data[60], owner)
            slots = {x["slot"]: x for x in planned}

            def verify(reply):
                raw = {card.slot: card for card in reply.cards}
                if len(reply.cards) != 5 or set(raw) != set(slots):
                    raise ValueError("Expected exactly one card per allocated slot")
                out = {key: _normalize_card(slots[key], card, all_events) for key, card in raw.items()}
                for key, card in out.items():
                    _writer_input(slots[key], card, all_events)
                repairs = {key: {"from": raw[key].model_dump(), "to": card.model_dump()}
                           for key, card in out.items() if card != raw[key]}
                return out, repairs

            return self.request("cards", owner, CARDS_PROMPT, {
                "columns": ["日期", "時間", "城市", "地點", "分類", "隨筆"],
                "records": _compact(events), "slots": planned,
            }, Cards, verify)

        grouped_cards = self.parallel(layout, make_cards)
        owner_events = {owner: _owned(data[60], owner) for owner in OWNERS}
        planned = {item["slot"]: item for items in layout.values() for item in items}
        cards = {key: card for group, _ in grouped_cards.values() for key, card in group.items()}
        repairs = {key: repair for _, group in grouped_cards.values() for key, repair in group.items()}
        writer_inputs = {slot: _writer_input(planned[slot], card, owner_events[planned[slot]["owner_id"]])
                         for slot, card in cards.items()}
        previous = self.seal("cards", previous, {
            "restricted/cards.json": {key: card.model_dump() for key, card in cards.items()},
            "restricted/card-normalizations.json": repairs,
            "restricted/allocation.json": layout,
            "restricted/writer-inputs.json": writer_inputs,
        })
        if through == "cards":
            return

        def make_question(slot, given):
            plan = planned[slot]
            card, events = cards[slot], owner_events[plan["owner_id"]]
            return self.request("question", slot, QUESTION_PROMPT, given, Question,
                                lambda question: _checked_question(plan, card, question, events))

        drafted = self.parallel(writer_inputs, make_question)
        slots = sorted(drafted)
        random.Random(SEED + 2).shuffle(slots)
        questions = [{"case_id": f"Q{i:03d}", "query_text": drafted[slot], **{
            key: planned[slot][key] for key in ("owner_id", "stratum", "scenario_id", "paired", "exposure")
        }} for i, slot in enumerate(slots, 1)]
        corpus_tools._unique((corpus_tools._normalize(q["query_text"]) for q in questions), "question")
        previous = self.seal("questions", previous, {
            "questions.json": questions, "restricted/question-slots.json": {
                q["case_id"]: slot for q, slot in zip(questions, slots, strict=True)
            },
        })
        if through == "questions":
            return

        def judge(key, pair):
            density, owner = pair
            events = _owned(data[density], owner)
            material = {**data[density], "events": events}
            visible = [{k: q[k] for k in ("case_id", "query_text")}
                       for q in questions if q["owner_id"] == owner]
            ordered = [{"journal": trip["id"], "event_ids": [
                e["id"] for e in events if e["trip_id"] == trip["id"]
            ]} for trip in data[density]["trips"] if trip["owner_id"] == owner]
            checks = [{**q, "owner_id": owner} for q in visible]
            return self.request("judge", key, JUDGE_PROMPT, {
                "columns": ["日期", "時間", "城市", "地點", "分類", "隨筆"],
                "records": _compact(events), "trips": ordered, "questions": visible,
            }, Prelabels, lambda verdict: _labels(verdict, checks, material))

        judged = self.parallel({f"{density}-{owner}": (density, owner) for density in (20, 60)
                                for owner in OWNERS}, judge)
        labels = {density: {key: value for owner in OWNERS
                            for key, value in judged[f"{density}-{owner}"].items()} for density in (20, 60)}
        previous = self.seal("prelabels", previous, {
            f"prelabels{density}.json": label for density, label in labels.items()
        })
        if through == "prelabels":
            return
        self.seal("quality", previous, {"quality.json": _quality(questions, data[20], labels, layout)})


def estimate():
    # The used-token forecast and the separately enforced per-request byte budget
    # are independent: UTF-8 byte counts deliberately over-reserve text tokens.
    return {"version": VERSION, "model": MODEL, "requests": {"diary": 20, "cards": 20,
            "question": 100, "judge": 40}, "typical_input_tokens": 730000,
            "typical_output_tokens": 402000, "typical_usd": 0.274,
            "retry_allowance_usd": 0.3425, "actual_ceiling_usd": str(CEILING),
            "reserved_input_usd_per_million": str(INPUT_PRICE_BOUND),
            "generation_seed_scope": "local-allocation-and-shuffle"}


def export_partial_precheck(root):
    """Audit saved outputs only. No provider call or inference repairs."""
    questions = _load(root / "questions.json")
    question_map = {q["case_id"]: q for q in questions}
    corpora = {density: _load(root / f"corpus{density}.json") for density in (20, 60)}
    source = root / "restricted" / "requests" / "judge"
    accepted = {20: {}, 60: {}}
    failures, receipts = [], []
    for outcome in sorted(source.glob("*/*/output.json")):
        density_text, owner = outcome.parts[-3].split("-", 1)
        density = int(density_text)
        checkpoint = str(outcome.relative_to(root).as_posix())
        saved = _load(outcome)
        if not saved["provider_response"].get("usage") or not saved.get("parsed"):
            failures.append({"checkpoint": checkpoint, "error": "missing verified result"})
            continue
        material = {**corpora[density], "events": _owned(corpora[density], owner)}
        rows = Prelabels.model_validate(saved["parsed"]).labels
        counts = Counter(row.case_id for row in rows)
        for row in rows:
            key = row.case_id
            q = question_map.get(key)
            if not q or q["owner_id"] != owner or counts[key] != 1:
                failures.append({"checkpoint": checkpoint, "case_id": key,
                                 "error": "foreign, unknown or duplicated case key"})
                continue
            if key in accepted[density]:
                continue
            try:
                verified = _labels(Prelabels(labels=[row]), [q], material)[key]
            except ValueError as exc:
                failures.append({"checkpoint": checkpoint, "case_id": key, "error": str(exc)})
                continue
            accepted[density][key] = verified
            receipts.append({"checkpoint": checkpoint, "density": density, "case_id": key})
    events = corpora[60]["events"]
    metadata = {
        "status": "partial_model_precheck_unsealed_waiting_author",
        "version": VERSION,
        "question_count": len(questions),
        "owner_count": len({e["owner_id"] for e in events}),
        "event_counts": {str(d): len(corpora[d]["events"]) for d in (20, 60)},
        "label_coverage": {str(d): len(accepted[d]) for d in (20, 60)},
        "both_density_coverage": len(set(accepted[20]) & set(accepted[60])),
        "unresolved": {str(d): sorted(set(question_map) - set(accepted[d])) for d in (20, 60)},
        "planned_strata": dict(Counter(q["stratum"] for q in questions)),
        "paired_questions": sum(q["paired"] for q in questions),
        "independent_questions": sum(not q["paired"] for q in questions),
        "base_scenarios": len({q["scenario_id"] for q in questions}),
    }
    rows = []
    for q in questions:
        key, text = q["case_id"], q["query_text"]
        owned = _owned(corpora[60], q["owner_id"])
        lookup = {e["id"]: e for e in owned}
        scores = {e["id"]: corpus_tools._overlap(text, e["notes"]) for e in owned}
        targets = {}
        for d in (20, 60):
            record = accepted[d].get(key)
            if record is None:
                continue
            source_ids = set(record["anchors"] or record["answers"] or record["evidence"])
            targets[str(d)] = {
                "decision": record["decision"], "task": record["task"],
                "target_ids": record["answers"],
                "target_trips": sorted({lookup[e]["trip_id"] for e in record["answers"]}),
                "source_overlap": max((scores[e] for e in source_ids), default=None),
                "other_overlap": max((value for e, value in scores.items() if e not in source_ids), default=None),
                "plausible_alternatives": len(record["alternatives"]),
            }
        rows.append({"case_id": key, "stratum": q["stratum"], "exposure": q["exposure"],
                     "explicit_names": sorted(corpus_tools._names(text, owned)),
                     "event_id_leak": any(e["id"].casefold() in text.casefold() for e in owned),
                     "max_note_overlap60": max(scores.values()), "validated_targets": targets})
    pairs = [key for key in set(accepted[20]) & set(accepted[60])]
    metadata["density_stability_on_validated_pairs"] = {
        "case_count": len(pairs),
        "decision_matches": sum(accepted[20][q]["decision"] == accepted[60][q]["decision"] for q in pairs),
        "target_set_matches": sum(set(accepted[20][q]["answers"]) == set(accepted[60][q]["answers"])
                                  for q in pairs),
        "path_matches": sum({tuple(p) for p in accepted[20][q]["paths"]}
                            == {tuple(p) for p in accepted[60][q]["paths"]} for q in pairs),
    }
    metadata["near_duplicates"] = [{"left": a["case_id"], "right": b["case_id"], "score": score}
                                   for i, a in enumerate(questions) for b in questions[i + 1:]
                                   if (score := corpus_tools._overlap(a["query_text"], b["query_text"]))
                                   >= corpus_tools.NEAR_DUPLICATE]
    metadata["non_exact_full_name_cases"] = [
        row["case_id"] for row in rows if row["exposure"] != "exact" and row["explicit_names"]
    ]
    metadata["event_id_leak_cases"] = [row["case_id"] for row in rows if row["event_id_leak"]]
    destination = root / "partial-precheck"
    for d in (20, 60):
        _publish(destination / f"validated-labels{d}.json", accepted[d])
    _publish(destination / "validation.json", {"receipts": receipts, "rejected_cases": failures})
    _publish(destination / "quality.json", {**metadata, "rows": rows})
    filenames = ("validated-labels20.json", "validated-labels60.json", "validation.json", "quality.json")
    _publish(destination / "manifest.json", {
        "version": VERSION,
        "status": metadata["status"],
        "files_sha256": {name: hashlib.sha256((destination / name).read_bytes()).hexdigest()
                         for name in filenames},
        "source_seals_sha256": {phase: hashlib.sha256(
            (root / "restricted" / f"sealed-{phase}.json").read_bytes()
        ).hexdigest() for phase in ("diaries", "cards", "questions")},
    })
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preflight", "generate", "export-partial-precheck"))
    parser.add_argument("--workers", type=int, default=12, choices=range(1, 17))
    parser.add_argument("--through", default="quality",
                        choices=("diaries", "cards", "questions", "prelabels", "quality"))
    args = parser.parse_args()
    if args.action == "export-partial-precheck":
        stats = export_partial_precheck(DIRECTORY)
        print(json.dumps({key: stats[key] for key in ("status", "question_count", "event_counts",
                                                     "label_coverage", "both_density_coverage")}, indent=2))
        return
    print(json.dumps(estimate(), ensure_ascii=False, indent=2), flush=True)
    if args.action == "preflight":
        return
    key = os.environ.get("OPENAI_API_KEY") or dotenv_values(ROOT / ".env").get("OPENAI_API_KEY")
    if not key:
        parser.exit(1, "OPENAI_API_KEY is not set. No paid request sent.\n")
    private = DIRECTORY / "restricted"
    private.mkdir(parents=True, exist_ok=True)
    lock = private / "generate.lock"
    with lock.open("x", encoding="utf-8") as handle:
        handle.write(str(os.getpid()))
    try:
        ledger = ResearchBudget(
            private / "usage.jsonl", ceiling_usd=str(CEILING),
            input_rate=str(INPUT_PRICE_BOUND), stop_on_unknown_usage=True, max_input_tokens=272000,
        )
        if ledger.summary()["requests_without_verified_usage"]:
            raise RuntimeError("The shared budget has unresolved usage. Inspect before resuming.")
        try:
            with ledger.openai_client(api_key=key, base_url=BASE_URL, timeout=100.0) as client:
                Runner(DIRECTORY, client, ledger, args.workers).run(args.through)
        finally:
            summary = ledger.summary()
            summary["actual_ceiling_usd"] = str(CEILING)
            summary["measured_standard_price_estimate_usd"] = str((
                Decimal("0.10") * summary["input_tokens"] + Decimal("0.50") * summary["output_tokens"]
            ) / 1_000_000)
            summary_file = private / f"usage-summary-{summary['requests']}.json"
            _publish(summary_file, summary)
            print(json.dumps(summary, indent=2), flush=True)
    finally:
        lock.unlink()


if __name__ == "__main__":
    main()
