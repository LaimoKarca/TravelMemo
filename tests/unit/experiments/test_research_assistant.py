from collections import Counter

from experiments.fuzzy_recall.research_assistant import VARIANTS, worklist
from experiments.evaluation.research_claims import aggregate, make_cases


def test_test_split_pairs_all_four_variants_and_repeats_only_endpoints():
    queries = [{"query_id": str(i), "expected": "unique"} for i in range(32)]
    rounds = worklist(queries, "test", "v2")
    assert Counter(variant for _, attempt, variant in rounds if attempt == 1) == {
        variant: 32 for variant in VARIANTS
    }
    assert Counter(variant for _, attempt, variant in rounds if attempt > 1) == {
        "candidate": 60, "legacy": 60,
    }


def test_claim_audit_uses_only_citable_owner_evidence_and_keeps_failures_in_denominator():
    query = {
        "query_id": "q", "user_id": "alice", "query_text": "where?", "expected": "unique",
        "relevant_event_ids": ["own"],
    }
    baseline = {
        "query_id": "q", "configuration": "legacy", "attempt": 1, "status": "answered",
        "citation_event_ids": ["own", "other"], "citation_relations": [], "content": "answer",
        "scores": {"grounding_precheck_pass": True},
    }
    candidate = {**baseline, "configuration": "candidate", "status": "unavailable"}
    inputs = {"own": {"id": "own", "owner_id": "alice"}, "other": {
        "id": "other", "owner_id": "bob",
    }}
    assert make_cases([baseline, candidate], [query], inputs)[0]["records"] == [{"id": "own"}]
    summary = aggregate([baseline, candidate], {
        "q:legacy": {"correct_core": True, "support": "supported"},
    }, [query])
    assert summary["candidate"]["correct_coverage"]["denominator"] == 1
    assert summary["candidate"]["correct_coverage"]["numerator"] == 0
    assert summary["candidate"]["unavailable_or_blocked"]["numerator"] == 1
