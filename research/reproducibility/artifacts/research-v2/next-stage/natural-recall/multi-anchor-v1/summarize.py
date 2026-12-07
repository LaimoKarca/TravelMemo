"""Validate pairings and produce cohort, subgroup, cost and failure summaries."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from random import Random
from statistics import fmean, median, quantiles

from replay import CONFIGS, HERE, K_VALUES, ROOT, digest, read, write

BANDS = ("luna-B20", "luna-B60", "independent", "sol20", "sol60")
ANSWER_CASES = {"answer", "correct_premise"}


def rate(rows, eligibility, hit):
    sample = [row for row in rows if eligibility(row)]
    return {"hit": sum(bool(hit(row)) for row in sample), "n": len(sample)}


def any_row(_):
    return True


def score_session(row, budget):
    # Preserve the archived singleton denominator, including corrected premises.
    return row["sessions"][budget] | {"single": len(row["label"]["answers"]) == 1}


def session_metrics(rows, budget):
    runs = [score_session(row, budget) for row in rows]
    result = {}
    for field in ("first_complete", "ever_visible", "proposed_complete"):
        result[field] = rate(runs, lambda r: r["target"], lambda r: r[field])
    result["confirmed"] = rate(runs, lambda r: r["single"], lambda r: r["confirmed_at"] is not None)
    result["additional_confirmations"] = sum(
        row["single"] and row["confirmed_at"] == budget for row in runs
    )
    result["wrong_exclusion"] = rate(runs, lambda r: r["negative"], lambda r: r["wrong_exclusion"])
    result["negative_recovery"] = rate(runs, lambda r: r["negative"] and r["single"], lambda r: r["negative_recovered"])
    result["appropriate_stop"] = rate(runs, any_row, lambda r: r["appropriate_stop"])
    result["unsupported"] = rate(runs, lambda r: r["answered"], lambda r: r["unsupported"])
    result["unsupported_turns"] = sum(r["answered"] for r in runs)
    result["average_clarifications"] = fmean(row["asked"] for row in runs)
    result["average_among_confirmed"] = (
        fmean(confirmed) if (confirmed := [r["asked"] for r in runs if r["single"] and r["confirmed_at"] is not None]) else None
    )
    result["asked_third"] = sum(r["asked_third"] for r in runs)
    for field in ("ineffective_asks", "invalid_asks", "unnecessary_asks"):
        result[field] = sum(row[field] for row in runs)
    return result


def anchors(rows):
    eligible = [row for row in rows if row["label"]["anchors"]]
    details = []
    for row in eligible:
        gold = set(row["label"]["anchors"])
        turn = row["sessions"][2]["turns"][0]
        anchor = next(iter(turn["anchors"]), {})
        ranks = anchor.get("retrieved", [])
        details.append({
            "retrieved": {str(k): bool(gold.intersection(ranks[:k])) for k in K_VALUES},
            "plausible": bool(gold.intersection(anchor.get("plausible", []))),
            "confirmed": anchor.get("confirmed") in gold,
            "explored": any(path["start"] in gold for path in turn["routes"]),
        })
    return {
        "retrieved": {str(k): rate(details, any_row, lambda row: row["retrieved"][str(k)]) for k in K_VALUES},
        **{stage: rate(details, any_row, lambda row: row[stage]) for stage in ("plausible", "confirmed", "explored")},
    }


def top_k_variants(rows):
    eligible = [row["analysis"]["variants"] for row in rows if row["label"]["anchors"] and row["analysis"]["variants"]]
    ranked = [row for row in eligible if all(variant["rrf_ran"] for variant in row.values())]
    comparisons = {}
    for variant in ("whole_question", "current_anchor", "decomposed", "supplemented"):
        comparisons[variant] = {
            "all_applicable": {str(k): rate(eligible, any_row, lambda row: row[variant]["recall"][str(k)]) for k in K_VALUES},
            "rrf_applicable": {str(k): rate(ranked, any_row, lambda row: row[variant]["recall"][str(k)]) for k in K_VALUES},
        }
    return comparisons


def paired(rows, baseline, *, eligibility, field, as_bool=bool):
    reverse = {row["sessions"][2]["id"]: row for row in baseline}
    members = defaultdict(list)
    delta = Counter()
    for row in rows:
        after = score_session(row, 2)
        before = score_session(reverse[after["id"]], 2)
        if eligibility(after, before):
            change = as_bool(after[field]) - as_bool(before[field])
            delta[change] += 1
            members[after["owner"]].append(change)
    clusters = list(members.values())
    interval = []
    if clusters:
        random = Random(92017)
        means = []
        for _ in range(2000):
            sampled = random.choices(clusters, k=len(clusters))
            means.append(sum(map(sum, sampled)) / sum(map(len, sampled)))
        interval = [quantiles(means, n=40)[0], quantiles(means, n=40)[-1]]
    return {"wins": delta[1], "losses": delta[-1], "ties": delta[0], "n": sum(delta.values()),
            "travelers": len(clusters), "cluster_bootstrap_95": interval}


def subgroups(rows):
    def category(row):
        label = row["label"]
        facets = label.get("facets", {})
        task = label.get("reference_operator") or label.get("task")
        for option, matched in (
            ("direct", task in {"direct", "direct_event", "attribute_query", "premise"}),
            ("adjacent", task in {"adjacent", "explicit_relation", "one_hop"}),
            ("nonadjacent", bool(facets.get("nonadjacent_target")) or any(
                isinstance(hop, int) and hop > 1 for hop in label.get("hops", [])
            )),
            ("fuzzy_anchor", bool(label["anchors"]) and facets.get("explicit_place") is False),
            ("similar_or_repeated_visits", bool(facets.get("similar_visits"))),
            ("multiple_targets", len(label["answers"]) > 1),
            ("decision", label["decision"] not in ANSWER_CASES),
        ):
            if matched:
                yield option

    groups = defaultdict(list)
    for row in rows:
        for group in category(row):
            groups[group].append(row)
    return {group: session_metrics(data, 2) for group, data in groups.items()}


def cost(rows):
    ms = [row["timing"]["ms"] for row in rows]
    routes = [row["sessions"][2]["turns"][0]["routes"] for row in rows]
    return {
        "first_turn_median_ms": median(ms), "first_turn_p95_ms": quantiles(ms, n=20, method="inclusive")[-1],
        "repository_calls_total": sum(sum(row["timing"]["repository_calls"].values()) for row in rows),
        "routes_explored": sum(map(len, routes)),
        "positions_checked": sum(len(route["scope"]) for group in routes for route in group),
    }


def analyze(base):
    summary = {}
    for band in BANDS:
        configs = {mode: read(base / mode / f"{band}.json") for mode in CONFIGS}
        before = configs["single"]
        for mode, rows in configs.items():
            for a, b in zip(before, rows, strict=True):
                assert a["label"] == b["label"] and a["query"] == b["query"] and a["raw"] == b["raw"], (band, mode)
                for budget, (x, y) in enumerate(zip(a["sessions"], b["sessions"], strict=True)):
                    assert (x["id"], x["owner"], x["budget"]) == (y["id"], y["owner"], budget)
                    assert y["asked"] <= budget and not y["invalid_asks"], (band, mode, y["id"])
        rows = configs["k5"]
        summary[band] = {
            "cases": len(before),
            "task": rate(rows, lambda r: r["analysis"]["classification_correct"] is not None,
                         lambda r: r["analysis"]["classification_correct"]),
            "direction": rate(rows, lambda r: r["analysis"]["direction_correct"] is not None,
                              lambda r: r["analysis"]["direction_correct"]),
            "descriptions": top_k_variants(rows),
            "oracles": {
                key: rate(rows, lambda r: key in r["analysis"]["oracle"],
                          lambda r: r["analysis"]["oracle"][key]["complete_match"])
                for key in ("task_only", "anchor_only")
            },
            "methods": {},
        }
        for mode, data in configs.items():
            summary[band]["methods"][mode] = {
                "interaction": [session_metrics(data, budget) for budget in range(4)], "anchors": anchors(data),
                "failure": dict(Counter(row["failure"] for row in data)), "cost": cost(data), "subgroups": subgroups(data),
                "paired": {
                    "complete": paired(data, before, eligibility=lambda a, _: a["target"], field="proposed_complete"),
                    "confirmation": paired(data, before, eligibility=lambda a, _: a["single"],
                                           field="confirmed_at", as_bool=lambda a: a is not None),
                    "wrong_exclusion": paired(data, before, eligibility=lambda a, b: a["negative"] and b["negative"],
                                              field="wrong_exclusion"),
                    "negative_recovery": paired(data, before, eligibility=lambda a, b: a["single"] and a["negative"] and b["negative"],
                                                field="negative_recovered"),
                },
            }
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", default="paired")
    args = parser.parse_args()
    base = HERE / args.run
    checkpoint = read(base / "variants-checkpoint.json")
    for name, checksum in checkpoint["backend"].items():
        assert digest(ROOT / "backend" / f"{name}.py") == checksum, name
    summary = analyze(base)
    write(base / "summary.json", summary)
    print(json.dumps({
        mode: {"budget2": data["interaction"][2], "budget3": data["interaction"][3],
               "paired": data["paired"], "cost": data["cost"]}
        for mode, data in summary["luna-B20"]["methods"].items()
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
