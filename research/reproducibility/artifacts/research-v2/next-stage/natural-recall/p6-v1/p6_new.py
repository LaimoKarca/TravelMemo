from collections import Counter, defaultdict
from datetime import date, time
from itertools import combinations, pairwise
import random
import re

from p6_common import BOOLEAN, STRING, WORK, array, object_schema, read, seal, write
from p6_data import TEMPORAL, corpus_index, core_reasons, fail, lexical_profile, normalized_label, request_rows, validate_label
from p6_eval import SEED, holdout_files, verify_methods
from experiments.recall_v3_corpus import NEAR_DUPLICATE, _normalize, _overlap


OWNERS = tuple(f"PX{number:02}" for number in range(1, 11))
GROUPS = (OWNERS[:3], OWNERS[3:6], OWNERS[6:])
JUDGES = (OWNERS[:3], OWNERS[3:6], OWNERS[6:8], OWNERS[8:])
DECISION_SLOTS = ("clarify", "correct_premise", "insufficient", "clarify", "correct_premise")
REGIONS = dict(zip(OWNERS, (
    "基隆、汐止", "新竹市、竹北", "苗栗、三義", "彰化、鹿港", "南投、埔里",
    "雲林、斗六", "嘉義、朴子", "屏東、潮州", "宜蘭、羅東", "桃園、大溪",
)))
EVENT = object_schema(date=STRING, time=STRING, place=STRING, aliases=array(STRING), city=STRING,
                      category=STRING, notes=STRING)
DIARIES = object_schema(owners=array(object_schema(
    id=STRING, trips=array(object_schema(title=STRING, description=STRING, visits=array(EVENT))),
)))
CARDS = object_schema(cards=array(object_schema(
    id=STRING, remembered=STRING, sequence=STRING, uncertainty=STRING, want=STRING,
)))
QUESTIONS = object_schema(questions=array(object_schema(id=STRING, text=STRING)))
LABELS = object_schema(labels=array(object_schema(
    id=STRING, task={"type": "string", "enum": [
        "direct", "adjacent", "exact_hop", "first_matching", "temporal_match", "temporal_range", "associative",
        "comparison", "attribute_query", "premise", "clarify",
    ]}, direction={"type": "string", "enum": ["next", "prev", "none", "ambiguous"]},
    decision={"type": "string", "enum": ["answer", "clarify", "insufficient", "correct_premise"]},
    anchors=array(STRING), answers=array(STRING), alternatives=array(STRING), identifiable_entity_ids=array(STRING),
    paths=array(array(STRING)), quotes=array(object_schema(event_id=STRING, quote=STRING)),
    requested_fact=STRING, corrected_fact=STRING, clarification=STRING, rationale=STRING,
    natural=BOOLEAN, sufficient=BOOLEAN, temporal_required=BOOLEAN, unique_scope=BOOLEAN, lexical_leak=BOOLEAN,
)))
ID_PATTERN = re.compile(r"\b(?:FR|DEV|HOLD|PX)\d+", re.IGNORECASE)


def _slots():
    slots = {}
    shuffled = list(range(1, 31))
    random.Random(SEED).shuffle(shuffled)
    for index, owner in enumerate(OWNERS):
        for j in range(3):
            kind = ("core", "core", "direct" if index < 5 else DECISION_SLOTS[index - 5])[j]
            slots[f"N{shuffled[index * 3 + j]:03}"] = {"owner": owner, "kind": kind}
    return slots


def _indexed(rows, expected):
    by_id = {row["id"]: row for row in rows}
    fail(len(by_id) == len(rows) and by_id.keys() == set(expected), "階段回覆 ID 不完整或重複")
    return by_id


def _diary_rows(value, owners):
    indexed = _indexed(value["owners"], owners)
    trips, events, edges = [], [], []
    for owner, row in indexed.items():
        fail(len(row["trips"]) == 2, f"{owner} 需要兩本手記")
        for letter, trip in zip("AB", row["trips"]):
            trip_id = f"{owner}-{letter}"
            fail(len(trip["visits"]) == 10, f"{trip_id} 需要十筆足跡")
            fail(bool(trip["title"].strip()) and bool(trip["description"].strip()), f"{trip_id} 缺手記說明")
            trip_events = []
            for position, visit in enumerate(trip["visits"]):
                event_id = f"{trip_id}{position + 1:02}"
                fail(all(visit[key].strip() for key in ("place", "city", "category", "notes")),
                     f"{event_id} 欄位空白")
                fail(bool(visit["time"]) and time.fromisoformat(visit["time"]).tzinfo is None,
                     f"{event_id} 缺少當地鐘點")
                trip_events.append({
                    "id": event_id, "owner_id": owner, "trip_id": trip_id, "position": position,
                    "date": date.fromisoformat(visit["date"]).isoformat(),
                    "time": time.fromisoformat(visit["time"]).isoformat(timespec="minutes"),
                    "place_name": visit["place"], "aliases": visit["aliases"], "city": visit["city"],
                    "category": visit["category"], "notes": visit["notes"], "address": "",
                    "version": 1, "place_id": event_id,
                })
            trips.append({"id": trip_id, "owner_id": owner, "name": trip["title"], "version": 1,
                          "description": trip["description"], "timezone": "Asia/Taipei",
                          "start_date": trip_events[0]["date"], "end_date": trip_events[-1]["date"]})
            events.extend(trip_events)
            edges.extend({"from_id": left["id"], "to_id": right["id"]} for left, right in pairwise(trip_events))
    result = {"version": "p6-independent-v1", "synthetic": True, "density": 20,
              "trips": trips, "events": events, "edges": edges}
    corpus_index(result)
    return result


def _gramset(text):
    return set(pairwise(_normalize(text)))


def _historical_notes():
    original = read(WORK / "formal-v1/corpus60.json")
    earlier = read(WORK / "sol-core-v1/runs/dev/diary-export/F60.json")
    for item in original["events"]:
        yield item["id"], item["notes"]
    for item in earlier["events"] if isinstance(earlier, dict) else earlier:
        yield item["id"], item["notes"]


def _unique_diary(corpus):
    previous = [(key, _gramset(notes)) for key, notes in _historical_notes()]
    score_report = []
    for event in corpus["events"]:
        grams = _gramset(event["notes"])
        fail(bool(grams), "手記缺可供核對的內容")
        score, closest = max((len(grams & other) / len(grams | other), key) for key, other in previous)
        fail(score < NEAR_DUPLICATE, f"手記與既有內容過近 {event['id']}/{closest}")
        score_report.append({"id": event["id"], "nearest_id": closest, "overlap": score})
        previous.append((event["id"], grams))
    return score_report


def _compact(owners, owner):
    return [[r[key] for key in ("id", "trip_id", "date", "time", "place_name", "city", "category", "notes")]
            for r in owners[owner]]


def _card_rows(value, slots, owners):
    cards = _indexed(value["cards"], slots)
    for key, card in cards.items():
        passages = " ".join(card[name] for name in ("remembered", "sequence", "uncertainty", "want"))
        normalized = _normalize(passages)
        fail(bool(card["remembered"].strip()) and bool(card["want"].strip()), f"{key} 記憶卡缺線索")
        fail(not ID_PATTERN.search(passages), f"{key} 記憶卡洩漏足跡識別碼")
        for row in owners[slots[key]["owner"]]:
            fail(all(not _normalize(name) or _normalize(name) not in normalized
                     for name in (row["place_name"], *row["aliases"])), f"{key} 記憶卡洩漏地名")
            note = _normalize(row["notes"])
            fail(all(note[j:j+12] not in normalized for j in range(max(0, len(note)-11))),
                 f"{key} 記憶卡複製手記原句")
    return cards


def _question_rows(value, allowed):
    questions = _indexed(value["questions"], allowed)
    for key, row in questions.items():
        fail(bool(row["text"].strip()) and not ID_PATTERN.search(row["text"]), f"{key} 問句無效")
    return questions


def _label_rows(value, allowed, index):
    labels = _indexed(value["labels"], allowed)
    for key, row in labels.items():
        owner = allowed[key]["owner"]
        references = list(dict.fromkeys(quote["event_id"] for quote in row["quotes"]))
        row = normalized_label({**row, "evidence": references, "reference_operator": row["task"],
                                "hops": [len(path) - 1 for path in row["paths"]],
                                "evidence_sufficient": "yes" if row["sufficient"] else "no",
                                "supported_facts": [quote["quote"] for quote in row["quotes"]
                                                    if quote["event_id"] in row["answers"]]})
        validate_label(row, owner, index)
        fail(bool(row["rationale"].strip()), f"{key} 缺獨立核對理由")
        if row["decision"] in {"answer", "correct_premise"}:
            fail(set(row["answers"]).issubset(references), f"{key} 缺答案引用")
        if row["decision"] == "clarify":
            fail(bool(row["clarification"].strip()), f"{key} 缺可執行的澄清")
        labels[key] = row
    return labels


def _dispositions(questions, labels, slots, index):
    previous_questions = read(WORK / "formal-v1/questions.json")
    historic_texts = [row["query_text"] for row in previous_questions]
    for path in sorted((WORK / "sol-core-v1/runs/dev").glob("*/question-*/sealed.json")):
        previous = read(path)["result"]
        prompt = previous.get("question") if isinstance(previous, dict) else None
        if isinstance(prompt, str):
            historic_texts.append(prompt)
    duplicate = set()
    for left, right in combinations(sorted(questions), 2):
        if _overlap(questions[left]["text"], questions[right]["text"]) >= NEAR_DUPLICATE:
            duplicate.update((left, right))
    rows, gold, review = [], {}, []
    targets = defaultdict(set)
    for key, plan in sorted(slots.items()):
        question = questions.get(key)
        label = labels.get(key)
        if not question or not label:
            review.append({"id": key, **plan, "status": "missing", "reasons": ["question_or_independent_label_missing"]})
            continue
        text = question["text"]
        owner = plan["owner"]
        kind = plan["kind"]
        profile = lexical_profile(text, label, index, owner)
        reasons = []
        if key in duplicate or any(_overlap(text, previous) >= NEAR_DUPLICATE for previous in historic_texts):
            reasons.append("near_duplicate_question")
        if not label["natural"]:
            reasons.append("naturalness_unconfirmed")
        core = core_reasons(label, profile, label)
        if kind == "core" and not core and targets[owner].intersection(label["answers"]):
            core.append("same_target_reused")
        if kind == "core" and not core:
            targets[owner].update(label["answers"])
        if kind == "direct" and (label["task"] not in {"direct", "attribute_query"} or
                                 label["decision"] != "answer" or not label["sufficient"] or
                                 profile["names"] or not profile["low_overlap"] or label["lexical_leak"]):
            reasons.append("direct_target_stratum_not_met")
        if kind not in {"core", "direct"} and label["decision"] != kind:
            reasons.append("decision_stratum_not_met")
        if label["decision"] in {"answer", "correct_premise"} and not label["sufficient"]:
            reasons.append("answer_lacks_semantic_support")
        if kind == "core" and core:
            # Stratum shortfall remains visible. Resolved cases can contribute to a secondary stratum.
            stratum = "core_candidate_other"
        else:
            stratum = kind
        review.append({"id": key, **plan, "status": "pending" if reasons else "valid", "core_exclusions": core,
                       "reasons": reasons, "lexical": profile, "query": text, "label": label})
        if reasons:
            continue
        rows.append({"case_id": key, "owner_id": owner, "query_text": text, "context": None, "filters": {},
                     "stratum": stratum, "scenario_id": key, "paired": False})
        gold[key] = {**label, "core": kind == "core" and not core, "facets": {
            "intent": label["task"], "decision": label["decision"], "explicit_place": bool(profile["names"]),
            "precise_date": profile["precise_date"], "low_overlap": profile["low_overlap"],
            "nonadjacent_target": any(len(path) >= 3 for path in label["paths"]),
            "one_answer": len(label["answers"]) == 1, "source_fact_supported": label["sufficient"],
        }}
    return rows, gold, review


def _author_sample(independent, rows, corpus):
    choices = defaultdict(list)
    rng = random.Random(SEED)
    for row in sorted(rows, key=lambda item: item["case_id"]):
        choices[row["owner_id"]].append(row)
    selected = [rng.choice(choices[owner]) for owner in sorted(choices)]
    rng.shuffle(selected)
    review = [{"question_id": row["case_id"], "owner_id": row["owner_id"], "query": row["query_text"]}
              for row in selected]
    write(independent / "author-sample/questions.json", review)
    write(independent / "author-sample/diaries.json", {
        key: [row for row in corpus[key] if row["owner_id"] in choices] for key in ("trips", "events")
    })
    write(independent / "author-sample/blank-review.json", [
        {"question_id": row["question_id"], "natural": None, "task": None, "anchors": [], "targets": [],
         "decision": None, "evidence": [], "reason": ""} for row in review
    ])


def generate_independent(root):
    verify_methods(root)
    independent = root / "independent"
    slots = _slots()
    write(independent / "slot-plan.json", slots)
    products = {"version": "p6-independent-v1", "synthetic": True, "density": 20,
                "trips": [], "events": [], "edges": []}
    for number, owners in enumerate(GROUPS, 1):
        payload = {"task": "寫完整而自然的繁體中文虛構旅遊手記，不生成問題、記憶卡或標準答案。"
                           "每位旅人兩趟不同日期的短旅行，每趟十筆按時間排序的足跡。"
                           "保留完整地點、實際順序、不同寫作習慣和可追溯的活動、感受、餐點或消費細節。"
                           "沒有具辨識力的地點別名可留空，勿把咖啡店或車站等通稱當成別名。"
                           "每人有自然的同地重訪或相似經驗，並在兩趟中都安排多種活動及中間造訪。"
                           "不要套固定劇情。時間用當地 HH:MM，日期用 YYYY-MM-DD，行程限 2025 至 2026 年。",
                   "travelers": [{"id": owner, "regions_for_two_trips": REGIONS[owner]} for owner in owners]}
        diary = request_rows(root, "diary", str(number), payload, DIARIES, lambda out: _diary_rows(out, owners))
        if diary:
            for key in ("trips", "events", "edges"):
                products[key].extend(diary[key])
    index = corpus_index(products)
    # This seal is established before anyone builds memory cards or questions.
    original = independent / "corpus.json"
    write(original, products)
    try:
        note_quality = _unique_diary(products) if products["events"] else []
    except ValueError as error:
        from p6_common import StopStudy

        write(root / "stopped.json", {"code": "diary_reuse", "reason": str(error)})
        raise StopStudy(str(error)) from error
    seal(independent / "corpus-seal.json", {"diary": original})
    owner_events = index[2]
    cards, questions, labels = {}, {}, {}
    for number, owners in enumerate(GROUPS, 1):
        wanted = {key: slot for key, slot in slots.items() if slot["owner"] in owners and slot["owner"] in owner_events}
        if not wanted:
            continue
        payload = {"task": "從已封存的旅遊紀錄抽取有限記憶卡。只寫記得的感受、活動、概略相對順序及想找的內容。"
                           "不可複製原句，不給人名、場所正式名稱、別名、精確日期、足跡 ID、正解或第幾站。"
                           "core 希望保留自然的非相鄰關係，讓一趟至少隔一筆中間事件也能合理回想。"
                           "distinct core 卡應有不同目標。direct 不需要順序；決策題保留合理候選或證據不足。"
                           "若是更正前提，可給記錯的城市、情境或相對時間。記憶卡本身維持自然。",
                   "columns": ["id", "trip", "date", "time", "place", "city", "category", "notes"],
                   "slots": wanted, "diaries": {owner: _compact(owner_events, owner) for owner in owners if owner in owner_events}}
        result = request_rows(root, "cards", str(number), payload, CARDS, lambda out: _card_rows(out, wanted, owner_events))
        cards.update(result or {})
    for number, owners in enumerate(GROUPS, 1):
        available = {key: card for key, card in cards.items() if slots[key]["owner"] in owners}
        if not available:
            continue
        payload = {"task": "你只看到有限回憶卡。把每張記憶寫成一句自然、口語的繁體中文提問。"
                           "保留原不確定性與時間線索，不發明地點、日期、事件、跳數或新線索。"
                           "不要提供回答、解法或長篇解說。各題獨立。",
                   "cards": [available[key] for key in sorted(available)]}
        result = request_rows(root, "questions", str(number), payload, QUESTIONS, lambda out: _question_rows(out, available))
        questions.update(result or {})
    write(independent / "all-questions.json", questions)
    for number, owners in enumerate(JUDGES, 1):
        target = {key: slots[key] for key in questions if slots[key]["owner"] in owners}
        if not target:
            continue
        payload = {"task": "獨立判讀問句對應的完整個人手記。沒有預期答案。"
                           "為每題獨立回傳任務類型、方向、錨點及所有可支持目標。"
                           "所有時間答案使用從錨點到目標的完整逐筆路徑，包含中間足跡。"
                           "判斷多個合法目標是否真的是完整集合，或單一問題須澄清。"
                           "澄清或證據不足的 answers 留空，另列 alternatives 與可辨認對象。"
                           "對證據支持，quotes 用該事件原文的精確連續片段，事實未寫不可猜測。"
                           "評估問句自然度、所問事實的充分性、時間關係是否真能限制解讀、"
                           "範圍能否裁決及是否有罕見詞直接辨識。保留不確定原因。",
                   "columns": ["id", "trip", "date", "time", "place", "city", "category", "notes"],
                   "questions": [{"id": key, "owner": target[key]["owner"], "text": questions[key]["text"]}
                                 for key in sorted(target)],
                   "diaries": {owner: _compact(owner_events, owner) for owner in owners if owner in owner_events}}
        result = request_rows(root, "evidence", str(number), payload, LABELS, lambda out: _label_rows(out, target, index))
        labels.update(result or {})
    rows, gold, review = _dispositions(questions, labels, slots, index)
    quality = {"target": {"core": 20, "direct": 5, "decision": 5}, "target_travelers": 10,
               "generated_questions": len(questions), "adjudicated": len(labels), "valid_questions": len(rows),
               "eligible": dict(Counter(row["stratum"] for row in rows)),
               "eligible_travelers": dict(Counter(row["owner_id"] for row in rows)),
               "generated_travelers": dict(Counter(row["owner_id"] for row in products["events"])),
               "semantic_provenance": "AI-adjudicated; author review pending",
               "near_diary_notes": note_quality, "cases": review}
    files = holdout_files(root)
    for key, value in (("questions", rows), ("labels", gold), ("quality", quality)):
        write(files[key], value)
    _author_sample(independent, rows, products)
    seal(independent / "seal.json", {**files, "method_seal": root / "methods-seal.json"})
    return quality
