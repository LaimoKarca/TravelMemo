import csv
import hashlib
import json
from pathlib import Path

import pytest


def study_at(tmp_path: Path):
    questions, trips, events, edges = [], [], [], []
    for owner_number in range(20):
        owner = f"traveler-{owner_number:02}"
        trip = f"{owner}-trip"
        trips.append({"id": trip, "owner_id": owner, "name": "山海旅程"})
        for position in range(3):
            event = f"{owner}-event-{position}"
            events.append({"id": event, "owner_id": owner, "trip_id": trip, "position": position,
                           "date": "2026-01-01", "time": None, "place_name": "海岸",
                           "city": "花蓮", "category": "風景", "notes": "海風很大"})
            if position:
                edges.append({"from_id": f"{owner}-event-{position - 1}", "to_id": event})
        for index in range(5):
            questions.append({"case_id": f"private-{owner_number:02}-{index}", "owner_id": owner,
                              "query_text": f"我想找以前去過的哪裡 {owner_number}-{index}？",
                              "scenario_id": f"secret-pair-{owner_number}", "stratum": "private-label",
                              "paired": False})
    corpus = {"trips": trips, "events": events, "edges": edges}
    labels = {q["case_id"]: {"task": "direct", "decision": "answer",
                             "answers": [f'{q["owner_id"]}-event-0']} for q in questions}
    for name, value in (("questions", questions), ("corpus20", corpus), ("corpus60", corpus),
                        ("prelabels20", labels), ("prelabels60", labels)):
        (tmp_path / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
    return tmp_path


def submission(study, packet, filename, update):
    source = packet / "blank.csv"
    with source.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        columns, rows = reader.fieldnames, list(reader)
    for row in rows:
        update(row)
    destination = study / filename
    with destination.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    raw = destination.with_suffix(".md")
    raw.write_bytes("原始作者回覆\n".encode())
    return raw, destination


def phase_a(row):
    row.update(naturalness="5", clarity="4", algorithmic_wording="no",
               interpretations="單一理解", recommendation="keep", reason="口語清楚")


def phase_b(row):
    row.update(task="direct", clue_strength="fragment", decision="clarify", direction="none",
               clarification="哪一天去的？", rationale="有相似經驗", recommendation="keep")


def test_blind_packets_unlock_in_order_and_preserve_raw_submissions(tmp_path):
    from experiments.natural_recall import recall_v3_review as review

    study = study_at(tmp_path)
    review.prepare(study)
    assert review.status(study)["a"] == 0
    with pytest.raises(ValueError, match="Phase A"):
        review.packet(study, "b20", 1)
    first = review.packet(study, "a", 1)
    text = (first / "questions.md").read_text(encoding="utf-8")
    assert not any(token in text for token in ("traveler-", "private-", "secret-pair", "山海旅程"))
    raw, table = submission(study, first, "a01.csv", phase_a)
    saved = review.save(study, "a", 1, raw, table)
    assert (saved / "raw.md").read_bytes() == raw.read_bytes()
    assert (saved / "submitted.csv").read_bytes() == table.read_bytes()
    with pytest.raises(FileExistsError):
        review.save(study, "a", 1, raw, table)
    for index in range(2, 11):
        current = review.packet(study, "a", index)
        raw, table = submission(study, current, f"a{index}.csv", phase_a)
        review.save(study, "a", index, raw, table)
    b20 = review.packet(study, "b20", 1)
    with pytest.raises(ValueError, match="B20"):
        review.packet(study, "b60", 1)
    assert "山海旅程" in (b20 / "questions.md").read_text(encoding="utf-8")
    assert "secret-pair" not in (b20 / "questions.md").read_text(encoding="utf-8")
    raw, table = submission(study, b20, "b20-01.csv", phase_b)
    review.save(study, "b20", 1, raw, table)
    review.packet(study, "b60", 1)
    with pytest.raises(ValueError, match="all"):
        review.compare(study)


def test_author_validation_derives_path_but_rejects_foreign_or_false_edge(tmp_path):
    from experiments.natural_recall import recall_v3_review as review

    study = study_at(tmp_path)
    corpus = json.loads((study / "corpus20.json").read_text(encoding="utf-8"))
    row = dict.fromkeys(review.B_COLUMNS, "")
    row.update(question_id="Q001", task="conditional_after", clue_strength="fragment",
               decision="answer", anchors="traveler-00-event-0", answers="traveler-00-event-2",
               evidence="traveler-00-event-2", direction="next", rationale="先後順序",
               recommendation="keep")
    label = review.evidence_label(row, "traveler-00", corpus)
    assert label["paths"] == [[f"traveler-00-event-{index}" for index in range(3)]]
    assert label["hops"] == [2]
    assert set(label["evidence"]) == set(label["paths"][0])
    with pytest.raises(ValueError, match="NEXT"):
        review.evidence_label(row, "traveler-00", {**corpus, "edges": []})
    row["anchors"] = "traveler-01-event-0"
    with pytest.raises(ValueError, match="owner"):
        review.evidence_label(row, "traveler-00", corpus)


def test_formal_source_change_invalidates_existing_packets(tmp_path):
    from experiments.natural_recall import recall_v3_review as review

    study = study_at(tmp_path)
    review.prepare(study)
    source = study / "questions.json"
    source.write_text(source.read_text() + " ", encoding="utf-8")
    with pytest.raises(ValueError, match="changed"):
        review.packet(study, "a", 1)


def test_completed_review_preserves_revisions_and_seals_only_with_confirmation(tmp_path):
    from experiments.natural_recall import recall_v3_review as review

    study = study_at(tmp_path)
    review.prepare(study)
    for phase in review.PHASES:
        for batch in review.BATCHES:
            packet = review.packet(study, phase, batch)

            def fill(row, active_phase=phase):
                if active_phase == "a":
                    phase_a(row)
                else:
                    phase_b(row)
                    if active_phase == "b60":
                        row["density_change"] = "無變化"

            raw, table = submission(study, packet, f"{phase}-{batch:02}.csv", fill)
            review.save(study, phase, batch, raw, table)
    assert review.status(study) == {"a": 10, "b20": 10, "b60": 10}
    difference = review.compare(study)
    assert len(difference["differences"]["b20"]) == 100
    assert difference["density_changes"] == {}
    assert difference["prelabel_coverage"]["b20"]["status"] == "complete"
    partial_dir = study / "partial-precheck"
    partial_dir.mkdir()
    labels20 = study / "prelabels20.json"
    labels = json.loads(labels20.read_text(encoding="utf-8"))
    labels20.unlink()
    (study / "prelabels60.json").unlink()
    case = next(iter(labels))
    partial = partial_dir / "validated-labels20.json"
    manifest_file = partial_dir / "manifest.json"
    restricted = study / "restricted"
    restricted.mkdir()
    seals = {}
    for phase in ("diaries", "cards", "questions"):
        seal = restricted / f"sealed-{phase}.json"
        seal.write_text("{}", encoding="utf-8")
        seals[phase] = hashlib.sha256(seal.read_bytes()).hexdigest()

    def publish_receipt():
        hashes = {partial.name: hashlib.sha256(partial.read_bytes()).hexdigest()}
        manifest_file.write_text(json.dumps({"files_sha256": hashes, "source_seals_sha256": seals}),
                                 encoding="utf-8")

    partial.write_text(json.dumps({case: labels[case]}), encoding="utf-8")
    publish_receipt()
    difference = review.compare(study)
    assert set(difference["differences"]["b20"]) == {case}
    assert difference["differences"]["b60"] == {}
    assert difference["prelabel_coverage"]["b20"]["status"] == "partial"
    assert difference["prelabel_coverage"]["b20"]["compared"] == 1
    assert difference["prelabel_coverage"]["b20"]["missing"] == 99
    assert difference["prelabel_coverage"]["b60"]["status"] == "unavailable"
    assert difference["prelabel_coverage"]["b60"]["missing"] == 100
    checked_source = restricted / "sealed-questions.json"
    checked_source.write_text('{"source": "another"}', encoding="utf-8")
    with pytest.raises(ValueError, match="different sources"):
        review.compare(study)
    checked_source.write_text("{}", encoding="utf-8")
    partial.write_text(json.dumps({"foreign-case": labels[case]}), encoding="utf-8")
    with pytest.raises(ValueError, match="changed after validation"):
        review.compare(study)
    publish_receipt()
    with pytest.raises(ValueError, match="unknown cases"):
        review.compare(study)
    with pytest.raises(ValueError, match="confirmation"):
        review.seal(study, None, None, confirm=False)
    first = study / "author-review/records/a/01/v001/raw.md"
    original = first.read_bytes()
    raw = study / "revised.md"
    raw.write_text("保留原判斷，補充理由", encoding="utf-8")
    revised = review.save(study, "a", 1, raw, study / "a-01.csv", revision=True, revision_reason="補充")
    assert revised.name == "v002" and first.read_bytes() == original
    protocol, methods = study / "protocol.md", study / "methods.json"
    protocol.write_text("# 預先固定的評估規則", encoding="utf-8")
    methods.write_text('{"method": "rrf"}', encoding="utf-8")
    target = review.seal(study, protocol, methods, confirm=True)
    manifest = json.loads((target / "sealed-review.json").read_text(encoding="utf-8"))
    assert manifest["author_confirmed"] and manifest["retained"] == 100
    assert len(json.loads((target / "labels60.json").read_text(encoding="utf-8"))) == 100
    with pytest.raises(ValueError, match="finalized"):
        review.save(study, "a", 1, raw, study / "a-01.csv", revision=True, revision_reason="不得覆寫")
