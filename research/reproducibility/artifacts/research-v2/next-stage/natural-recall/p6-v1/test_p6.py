from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from p6_common import Ledger, StopStudy, seal, verify
from p6_data import LOCAL_DATE, corpus_index, validate_label
from p6_eval import METHODS, claimed_direction, retrieval_rows
from p6_new import _slots
from reconcile import recover_cards
from backend.temporal_recall import Intent


class GuardrailTests(TestCase):
    def test_interrupted_reservation_counts_and_same_batch_has_one_retry(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            ledger = Ledger(root)
            ledger.reserve("pilot", "five")
            Ledger(root).reserve("pilot", "five")
            with self.assertRaises(StopStudy):
                Ledger(root).reserve("pilot", "five")
            self.assertEqual(len(ledger.records()), 2)

    def test_total_cap_and_tamper_detection(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            ledger = Ledger(root)
            for number in range(8):
                ledger.reserve("revision", str(number))
            for number in range(13):
                ledger.reserve("test", str(number))
            for number in range(4):
                ledger.reserve("test", str(number))
            with self.assertRaises(StopStudy):
                ledger.reserve("test", "overflow")
            content = root / "input.txt"
            content.write_text("sealed", encoding="utf-8")
            manifest = root / "sealed.json"
            seal(manifest, {"input": content})
            verify(manifest, {"input": content})
            content.write_text("changed", encoding="utf-8")
            with self.assertRaises(StopStudy):
                verify(manifest, {"input": content})

    def test_counts_and_stop_gate(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            ledger = Ledger(root)
            ledger.reserve("pilot", "two")
            ledger.reserve("pilot", "three")
            with self.assertRaises(StopStudy):
                ledger.reserve("pilot", "four")
            (root / "stopped.json").touch()
            with self.assertRaises(StopStudy):
                ledger.reserve("revision", "post-stop")
        self.assertEqual(len(_slots()), 30)
        self.assertEqual(sum(row["kind"] == "core" for row in _slots().values()), 20)


class RetrievalBoundaryTests(TestCase):
    def test_only_diagnostic_passes_task_and_gold_never_reaches_methods(self):
        seen = []

        class Spy:
            timeline = None

            def execute_p6(self, *args, **kwargs):
                seen.append((args, kwargs))
                return {"ranked_ids": [], "selected_ids": [], "anchor_rank": [], "rank_paths": [], "paths": []}

        query = {"case_id": "q", "owner_id": "1", "query_text": "某天喝的咖啡",
                 "answers": ["secret-answer"], "anchor": "secret-anchor", "direction": "prev"}
        retrieval_rows(Spy(), [query])
        self.assertTrue(all(kwargs == {"diagnostic_task": None} for _, kwargs in seen))
        self.assertTrue(all(args[:4] == ("1", "某天喝的咖啡", {}, None) for args, _ in seen))
        seen.clear()
        retrieval_rows(Spy(), [query], {"q": "adjacent"})
        self.assertEqual({args[4] for args, kwargs in seen if kwargs["diagnostic_task"] == "adjacent"},
                         set(METHODS) - {"bm25", "e5", "rrf", "legacy_next"} | {"rrf_time_k10"})

    def test_unparsed_direction_and_spaced_date(self):
        self.assertIsNone(claimed_direction("那天去了哪裡", Intent("temporal_range")))
        self.assertEqual(claimed_direction("吃完之後去了哪裡", Intent("temporal_range", relative=True)), "next")
        self.assertIsNotNone(LOCAL_DATE.search("4 月 2 日走完那段山路"))

    def test_label_cannot_attach_cross_account_or_missing_path(self):
        def row(key, owner, position):
            return {"id": key, "owner_id": owner, "trip_id": owner, "position": position,
                    "date": "2025-01-01", "time": "10:00", "place_name": key,
                    "city": "城區", "notes": "有一杯拿鐵"}

        corpus = {"events": [row("a", "p", 0), row("b", "p", 1), row("x", "q", 0)],
                  "edges": [{"from_id": "a", "to_id": "b"}],
                  "trips": [{"id": owner, "owner_id": owner,
                             "start_date": "2025-01-01", "end_date": "2025-01-01"} for owner in ("p", "q")]}
        index = corpus_index(corpus)
        valid = {"anchors": ["a"], "answers": ["b"], "direction": "next", "decision": "answer",
                 "paths": [["a", "b"]], "quotes": [{"event_id": "b", "quote": "一杯拿鐵"}]}
        validate_label(valid, "p", index)
        with self.assertRaisesRegex(ValueError, "越權"):
            validate_label({**valid, "answers": ["x"]}, "p", index)
        with self.assertRaisesRegex(ValueError, "NEXT"):
            validate_label({**valid, "direction": "prev"}, "p", index)
        with self.assertRaisesRegex(ValueError, "引用"):
            validate_label({**valid, "quotes": [{"event_id": "b", "quote": "885元"}]}, "p", index)

    def test_partial_card_repair_keeps_valid_originals_and_rejects_leaks(self):
        def card(key, text):
            return {"id": key, "remembered": text, "want": "找記錄", "sequence": "", "uncertainty": ""}

        slots = {key: {"owner": "f"} for key in ("n1", "n2", "n3")}
        owners = {"f": [{"place_name": "紅牆長廊", "aliases": [], "notes": "小馬在紅瓦屋外吃完奶油三明治"}]}
        original = {"cards": [card("n1", "紅牆長廊"), card("n2", "我記得有一間低矮的店"),
                              card("n3", "小馬在紅瓦屋外吃完奶油三明治")]}
        repair = {"cards": [card("n1", "我記得建築外面可以躲雨"), card("n2", "全部換新")]}
        valid, sources, rejected = recover_cards([("first", original), ("retry", repair)], slots, owners)
        self.assertEqual(sources, {"n1": "retry", "n2": "first"})
        self.assertEqual(set(valid), {"n1", "n2"})
        self.assertEqual({row["id"] for row in rejected}, {"n1", "n3"})
