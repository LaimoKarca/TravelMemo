from collections import Counter
from datetime import datetime, timezone
from hashlib import file_digest
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
WORK = HERE.parent
ROOT = HERE.parents[4]
MODEL_DIR = ROOT / "data/models/multilingual-e5-small"
SOL = WORK / "sol-core-v1"
sys.path.insert(0, str(ROOT))
sys.path.append(str(SOL))


class StopStudy(RuntimeError):
    pass


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"


def write(path, value):
    path = Path(path)
    body = encode(value).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as stream:
            stream.write(body)
    except FileExistsError:
        if path.read_bytes() != body:
            raise StopStudy(f"Refusing to overwrite {path.name}") from None


def digest(path):
    with Path(path).open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def seal(path, files):
    write(path, {"files": {key: digest(file) for key, file in files.items()}})


def verify(path, files):
    if not Path(path).is_file() or read(path)["files"] != {
        key: digest(file) for key, file in files.items()
    }:
        raise StopStudy(f"Seal missing or changed: {Path(path).name}")


def object_schema(**fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


STRING = {"type": "string"}
BOOLEAN = {"type": "boolean"}


def array(item):
    return {"type": "array", "items": item}


class Ledger:
    SECTION_LIMITS = {"luna": 8, "new": 13, "repair": 4}

    def __init__(self, root):
        self.root = root
        self.log = root / "model-attempts"

    def records(self):
        return [read(path) for path in sorted(self.log.glob("*/reservation.json"))]

    def reserve(self, stage, batch):
        records = self.records()
        attempts = [row for row in records if row["stage"] == stage and row["batch"] == batch]
        section = "luna" if stage in {"pilot", "revision"} else "repair" if attempts else "new"
        counts = Counter(row["section"] for row in records)
        if (
            len(records) >= 25 or len(attempts) >= 2 or counts[section] >= self.SECTION_LIMITS[section]
            or (stage == "pilot" and sum(row["stage"] == "pilot" for row in records) >= 2)
            or (self.root / "stopped.json").exists()
        ):
            raise StopStudy(f"Model allowance stopped at {stage}/{batch}")
        number = len(records) + 1
        output = self.log / f"{number:02}"
        output.mkdir(parents=True, exist_ok=False)
        write(output / "reservation.json", {
            "attempt": number, "stage": stage, "batch": batch, "section": section,
            "repair": bool(attempts), "reserved_at": datetime.now(timezone.utc).isoformat(),
        })
        return output

    def call(self, stage, batch, request, schema):
        from sol_runner import SolRunnerError, run_sol

        path = self.reserve(stage, batch)
        try:
            value = run_sol(request, schema, receipt_dir=path / "runner", timeout_seconds=420)
        except SolRunnerError as error:
            if error.code in {"account_usage_limit", "rate_limit", "auth", "unavailable", "model_mismatch", "tool_call"}:
                write(self.root / "stopped.json", {"attempt": path.name, "code": error.code, "reason": str(error)})
                raise StopStudy(str(error)) from error
            raise
        finally:
            if len(self.records()) == 25 and not (self.root / "stopped.json").exists():
                write(self.root / "stopped.json", {"attempt": path.name, "code": "hard_limit"})
        return value

    def summary(self):
        total = Counter()
        rows = []
        for record in self.records():
            path = self.log / f'{record["attempt"]:02}' / "runner/receipt.json"
            receipt = read(path) if path.is_file() else {}
            usage = receipt.get("usage")
            if usage is not None:
                total.update(usage)
            rows.append({**record, "status": receipt.get("status", "interrupted"),
                         "usage": usage, "model_verification": receipt.get("model_verification"),
                         "error_code": receipt.get("error_code"), "reused": False})
        return {"limit": 25, "reserved": len(rows), "observed_usage": dict(total),
                "unknown_usage": sum(row["usage"] is None for row in rows), "attempts": rows}
