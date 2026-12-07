"""Validate the release pairing and summarize the ablation and metered pilot."""

import argparse
from collections import Counter
import json
from pathlib import Path
from runpy import run_path
from statistics import fmean, median, quantiles

HERE = Path(__file__).resolve().parent
replay = run_path(str(HERE / "replay.py"))
ARCHIVE = replay["ARCHIVE"]
ROOT, read, write, digest = (replay[key] for key in ("ROOT", "read", "write", "digest"))
BANDS = ("luna-B20", "luna-B60", "independent", "sol20", "sol60")
KS = (1, 3, 5, 10)
TERM_MODES = tuple(replay["TERM_KINDS"])
MAIN = ("single", "old-k5", "a-only", "b-only", "b-a")
SENSITIVITY = ("b-a-k1", "b-a-k3", "b-a", "b-a-k10")


def fraction(values):
    return {"hit": sum(bool(value) for value in values), "n": len(values)}


def archived_rows(mode, band):
    for row in read(ARCHIVE / f"paired/{mode}/{band}.json"):
        session = row.pop("sessions")[2]
        row["session"] = session
        turn = session["turns"][0]
        probe = next(iter(turn["anchors"]), {})
        anchors = set(row["label"]["anchors"])
        targets = set(row["label"]["answers"])
        valid_routes = [route for route in turn["routes"] if "順序目前無法核對" not in (route["reason"] or "")]
        candidates = list(dict.fromkeys([
            *(turn["items"] + turn["candidates"] if turn["role"] == "target" else ()),
            *(event_id for route in turn["routes"] for event_id in route["eligible"]),
        ]))
        row["analysis"].update(
            anchor_hits={str(k): bool(anchors.intersection(probe.get("retrieved", [])[:k])) for k in KS},
            explorable_hit=bool(anchors.intersection(probe.get("plausible", ()))),
            position_hit=any(route["start"] in anchors for route in valid_routes),
            target_hits={str(k): bool(targets.intersection(candidates[:k])) for k in (5, 10)},
            target_recall={str(k): len(targets.intersection(candidates[:k])) / len(targets) for k in (5, 10)}
            if targets else {},
            failure=row["failure"],
        )
        yield row


def row_metrics(rows):
    values = list(rows.values())
    answer = [row for row in values if row["label"]["answers"]]
    singleton = [row for row in answer if len(row["label"]["answers"]) == 1]
    anchors = [row["analysis"] for row in values if row["label"]["anchors"]]
    answered = [row["session"] for row in values if row["session"]["answered"]]
    local = [row["timing"]["ms"] for row in values]
    return {
        "first_complete": fraction([row["session"]["first_complete"] for row in answer]),
        "two_clarification_complete": fraction([row["session"]["proposed_complete"] for row in answer]),
        "two_clarification_confirmed": fraction([row["session"]["confirmed_at"] is not None for row in singleton]),
        "visible_target_within_two": fraction([row["session"]["ever_visible"] for row in answer]),
        "unsupported_session_proxy": fraction([row["unsupported"] for row in answered]),
        "answered_turns": sum(row["answered"] for row in answered),
        "clarifications_mean": fmean(row["session"]["asked"] for row in values),
        "classification": fraction([row["analysis"]["classification_correct"] for row in values
                                    if row["analysis"]["classification_correct"] is not None]),
        "direction": fraction([row["analysis"]["direction_correct"] for row in values
                               if row["analysis"]["direction_correct"] is not None]),
        "anchor_recall": {str(k): fraction([row["anchor_hits"][str(k)] for row in anchors]) for k in KS},
        "explorable": fraction([row["explorable_hit"] for row in anchors]),
        "valid_position_path": fraction([row["position_hit"] for row in anchors]),
        "target_hit": {str(k): fraction([row["analysis"]["target_hits"][str(k)] for row in answer]) for k in (5, 10)},
        "target_mean_recall": {str(k): fmean(row["analysis"]["target_recall"][str(k)] for row in answer)
                               for k in (5, 10)} if answer else {},
        "first_turn_local_ms": {"median": median(local), "p90": quantiles(local, n=10, method="inclusive")[8]},
        "average_first_turn_repository_calls": fmean(sum(row["timing"]["repository_calls"].values()) for row in values),
        "failure": dict(Counter(row["analysis"]["failure"] for row in values)),
        "oracles": {name: fraction([
            (value if isinstance(value, bool) else value["complete_match"])
            for row in values if (value := row["analysis"].get("oracle", {}).get(name)) is not None
        ]) for name in ("task_only", "anchor_only", "fixed_structure")},
    }


def signed_changes(left, right):
    key = "proposed_complete"
    return {
        "gains": [case for case in left if not left[case]["session"][key] and right[case]["session"][key]],
        "losses": [case for case in left if left[case]["session"][key] and not right[case]["session"][key]],
    }


def subset(rows, ids):
    return {key: row for key, row in rows.items() if key in ids}


def keyed(rows):
    return {row["session"]["id"]: row for row in rows}


def pilot_ranking(rows):
    metrics = {}
    for arm in ("unexpanded", *TERM_MODES):
        by_role = {}
        for role in ("anchor", "target"):
            samples = [(set(row["label"]["anchors" if role == "anchor" else "answers"]), row["pilot_ranks"][arm])
                       for row in rows if row["pilot_ranks"]["role"] == role]
            samples = [(gold, rankings) for gold, rankings in samples if gold]
            by_role[role] = {
                source: {str(k): fraction([gold.intersection(ranks[source][:k]) for gold, ranks in samples])
                         for k in (1, 5, 10)} for source in ("bm25", "e5", "rrf")
            }
        metrics[arm] = by_role
    return metrics


def analyze(work):
    checkpoint = read(work / "checkpoint.json")
    assert replay["verify_baselines"]() == checkpoint["baseline"], "stale baseline"
    assert digest(HERE / "replay.py") == checkpoint["runner"], "different runner"
    assert {name: digest(ROOT / f"backend/{name}.py") for name in checkpoint["backend"]} == checkpoint["backend"], "stale backend"
    snapshots = HERE / "luna-pilot/snapshots.jsonl"
    assert digest(snapshots) == checkpoint["snapshots"], "different snapshots"
    data = {}
    for band in BANDS:
        methods = {"single": keyed(archived_rows("single", band)), "old-k5": keyed(archived_rows("k5", band))}
        variants = [*MAIN[2:], *(["b-a-k1", "b-a-k3", "b-a-k10", *TERM_MODES] if band == "luna-B20" else [])]
        for mode in variants:
            methods[mode] = keyed(read(work / mode / f"{band}.json"))
        for mode, rows in methods.items():
            assert rows.keys() == methods["single"].keys(), f"IDs differ in {band}/{mode}"
            for key, row in rows.items():
                baseline = methods["single"][key]
                assert row["label"] == baseline["label"] and row["query"] == baseline["query"]
                assert row["session"]["budget"] == 2
        data[band] = methods
    summary = {}
    for band, methods in data.items():
        summary[band] = {
            "main": {name: row_metrics(methods[name]) for name in MAIN},
            "changes": {f"{left} -> {right}": signed_changes(methods[left], methods[right]) for left, right in (
                ("single", "old-k5"), ("old-k5", "a-only"), ("old-k5", "b-only"),
                ("b-only", "b-a"), ("a-only", "b-a"), ("old-k5", "b-a"),
            )},
        }
    methods = data["luna-B20"]
    old = methods["old-k5"]
    ten = [key for key, row in old.items() if row["analysis"]["failure"] == "anchor_plausibility"]
    assert len(ten) == 10
    summary["anchor_gate_cases"] = {
        case: {
            mode: {
                "retrieved": rows[case]["analysis"]["anchor_hits"],
                "explorable": rows[case]["analysis"]["explorable_hit"],
                "valid_position_path": rows[case]["analysis"]["position_hit"],
                "complete": rows[case]["session"]["proposed_complete"],
            } for mode, rows in methods.items() if mode in (*MAIN, "luna-full")
        } for case in ten
    }
    summary["k_sensitivity"] = {mode: row_metrics(methods[mode]) for mode in SENSITIVITY}
    real = {row["id"]: row for line in snapshots.read_text(encoding="utf-8").splitlines()
            if (row := json.loads(line))["status"] == "success"}
    used = [case for case in real if all(methods[mode][case]["analysis"]["raw_model_used"] for mode in TERM_MODES)]
    summary["luna_pilot"] = {
        "meter": read(HERE / "luna-pilot/usage-summary.json"),
        "valid_snapshots": len(real),
        "mean_api_ms": fmean(row["elapsed_ms"] for row in real.values()),
        "paired_activated_case_ids": used,
        "activated_changes": {mode: signed_changes(subset(methods["b-a"], used), subset(methods[mode], used))
                              for mode in TERM_MODES},
        "activated_metrics": {mode: row_metrics(subset(methods[mode], used)) for mode in ("b-a", *TERM_MODES)},
        "strata": {stratum: {mode: row_metrics(subset(methods[mode], [case for case in used
                                                                    if real[case]["stratum"] == stratum]))
                            for mode in ("b-a", *TERM_MODES)} for stratum in ("direct", "temporal")},
        "applied_cases": {mode: [case for case in used if methods[mode][case]["analysis"]["expansion_applied"]]
                          for mode in TERM_MODES},
        "ranking_only": pilot_ranking([methods["b-a"][case] for case in used]),
    }
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    args = parser.parse_args()
    work = HERE / args.run
    results = analyze(work)
    write(work / "summary.json", results)
    for band in BANDS:
        print(band, json.dumps({
            name: (metrics["first_complete"], metrics["two_clarification_complete"],
                   metrics["two_clarification_confirmed"], metrics["unsupported_session_proxy"])
            for name, metrics in results[band]["main"].items()
        }))
    print("pilot", json.dumps(results["luna_pilot"]["activated_changes"]))
