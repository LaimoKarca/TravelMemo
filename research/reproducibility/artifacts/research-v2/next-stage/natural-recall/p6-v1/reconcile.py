"""Reassemble saved partial replies without changing any frozen method or quality rule."""

from collections import Counter

from p6_common import HERE, Ledger, StopStudy, digest, read, write
from p6_data import corpus_index
from p6_eval import evaluate_independent, verify_methods
import p6_new


def recover_cards(replies, wanted, owners):
    accepted, sources, rejected = {}, {}, []
    for location, response in replies:
        ids = Counter(row["id"] for row in response["cards"])
        for row in response["cards"]:
            key = row["id"]
            if key not in wanted or ids[key] != 1:
                rejected.append({"id": key, "attempt": location, "reason": "invalid or duplicate slot"})
                continue
            try:
                values = p6_new._card_rows({"cards": [row]}, {key: wanted[key]}, owners)
            except ValueError as error:
                rejected.append({"id": key, "attempt": location, "reason": str(error)})
            else:
                # Keep an earlier accepted card. A repair is only for rows that did not pass.
                if key not in accepted:
                    accepted.update(values)
                    sources[key] = location
    return accepted, sources, rejected


def main():
    root = HERE
    if (root / "stopped.json").exists() or (root / "results/independent/started.json").exists():
        raise StopStudy("cannot resume after the stop condition or after the independent ranking starts")
    verify_methods(root)
    index = corpus_index(read(root / "independent/corpus.json"))
    slots = p6_new._slots()
    ledger = Ledger(root)
    original = p6_new.request_rows

    def resume_rows(location, stage, batch, request, schema, validate):
        if stage == "cards" and batch in {"2", "3"}:
            wanted = request["slots"]
            replies, input_hashes = [], {}
            for reservation in ledger.records():
                if (reservation["stage"], reservation["batch"]) != (stage, batch):
                    continue
                number = f'{reservation["attempt"]:02}'
                path = ledger.log / number / "runner/output.json"
                if path.is_file():
                    replies.append((number, read(path)))
                    input_hashes[number] = digest(path)
            accepted, sources, rejected = recover_cards(replies, wanted, index[2])
            write(root / f"reconciliation/cards-{batch}.json", {
                "accepted": accepted, "sources": sources, "rejected": rejected, "input_hashes": input_hashes,
                "missing": sorted(set(wanted) - set(accepted)), "new_model_attempts": 0,
            })
            return accepted
        if stage == "evidence":
            wanted = {item["id"]: slots[item["id"]] for item in request["questions"]}
            request = {**request, "task": request["task"] +
                       " anchors、answers、alternatives、identifiable_entity_ids、paths 一律使用手記列第一欄的完整足跡 ID。"
                       "請把自然語言答案、更正和理由填在文字欄位，不得把地名或摘要填入足跡 ID 欄。"}
            def accept_structurally_valid(value):
                try:
                    return validate(value)
                except ValueError as error:
                    if len(value["labels"]) != len({row["id"] for row in value["labels"]}):
                        raise
                    kept, rejected = {}, {}
                    for row in value["labels"]:
                        key = row["id"]
                        if key not in wanted:
                            rejected[key] = "unexpected id"
                            continue
                        try:
                            kept.update(p6_new._label_rows({"labels": [row]}, {key: wanted[key]}, index))
                        except ValueError as row_error:
                            rejected[key] = str(row_error)
                    if not kept:
                        raise error
                    write(root / f"reconciliation/evidence-{batch}.json", {
                        "kept": sorted(kept), "rejected": rejected,
                        "missing": sorted(set(wanted) - set(kept)),
                    })
                    return kept
            try:
                return original(location, stage, batch, request, schema, accept_structurally_valid)
            except StopStudy as error:
                rows = ledger.records()
                if ((root / "stopped.json").exists() or len(rows) >= 25
                        or str(error) != f"Model allowance stopped at {stage}/{batch}"
                        or sum(row["section"] == "repair" for row in rows) < 4):
                    raise
                attempts = [row["attempt"] for row in rows if row["stage"] == stage and row["batch"] == batch]
                if not attempts:
                    raise
                write(root / f"reconciliation/evidence-{batch}-unresolved.json", {
                    "unresolved": sorted(wanted), "original_attempts": attempts,
                    "reason": "no structurally valid labels and repair allowance fully used",
                })
                return None
        return original(location, stage, batch, request, schema, validate)

    p6_new.request_rows = resume_rows
    quality = p6_new.generate_independent(root)
    print(f"Independent valid: {quality['valid_questions']}, strata: {quality['eligible']}", flush=True)
    result = evaluate_independent(root)
    print("Independent evaluation recorded" if result else "No scorable independent questions", flush=True)


if __name__ == "__main__":
    main()
