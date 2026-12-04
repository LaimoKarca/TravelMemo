from experiments.mobility.research_tokyo import rank_metrics, representation


def test_remove_neighbor_text_without_changing_the_base_document():
    row = {
        "event_text": "Original. Previous place: First. Next place: Last.",
        "previous_place": "First",
        "next_place": "Last",
    }
    assert representation(row, {"id": "event"}, "upstream", False) == "Original."
    assert representation(row, {"id": "event"}, "upstream", True) == row["event_text"]


def test_recall_cutoff_does_not_remove_queries_from_the_denominator():
    assert rank_metrics([1, 60, None], 50)["mrr"] == 1 / 3
    assert rank_metrics([1, 60, None], None)["mrr"] == (1 + 1 / 60) / 3
