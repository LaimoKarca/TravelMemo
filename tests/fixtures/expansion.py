from backend.recall.recall_expansion import ExpansionOutput


def reply(question, clues):
    return ExpansionOutput.model_validate({
        "anchor_text": None,
        "target_text": None,
        "terms": [
            {"role": "target", "source": "歇腳", "text": "小憩", "kind": "synonym"},
            {"role": "target", "source": "歇腳", "text": "熱茶", "kind": "association"},
            {"role": "target", "source": "歇腳", "text": "2026年5月12日", "kind": "synonym"},
            {"role": "anchor", "source": "不存在", "text": "公園", "kind": "synonym"},
        ],
    })
