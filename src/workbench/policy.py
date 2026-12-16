"""Aggregate the paired Bastrop pilot for local policy experiments. No record text is served."""
from collections import Counter, defaultdict
import json
from pathlib import Path


def policy_summary(path: Path) -> dict:
    cells = json.loads(path.read_text(encoding="utf-8"))["cells"]
    if len({c["model"].split("/")[-1] for c in cells}) != 2:
        raise ValueError("Select one paired model audit")
    paired = defaultdict(dict)
    groups = defaultdict(dict)
    scans = defaultdict(set)
    for cell in cells:
        model = cell["model"].split("/")[-1]
        if model in paired[cell["entry_id"]]:
            raise ValueError("Duplicate audit reading")
        paired[cell["entry_id"]][model] = cell
        scans[cell["year"]].add(cell["scan_id"])
        if cell["field"] in ("Race", "Gender", "Sex"):
            groups[cell["scan_id"], cell["row_id"]][cell["field"]] = cell["ground_truth"]
    buckets = Counter()
    for readings in paired.values():
        if len(readings) != 2:
            raise ValueError("This experiment requires two models per scored cell")
        for model, c in readings.items():
            other = next(v for k, v in readings.items() if k != model)
            identity = ("year", "scan_id", "image_sha256", "row_id", "line", "field", "ground_truth")
            if any(c[k] != other[k] for k in identity):
                raise ValueError("Mismatched audit pairing")
            person = groups[c["scan_id"], c["row_id"]]
            probability = c["confidence_probability"]
            eligible = c["row_status"] == "aligned" and c["model_confidence"] == "high"
            agrees = other["row_status"] == "aligned" and c["extracted"] == other["extracted"]
            buckets[(c["year"], model, c["field"], person.get("Race") or "Unspecified",
                     person.get("Gender") or person.get("Sex") or "Unspecified",
                     probability if eligible and probability is not None else -1, agrees,
                     c["match"], c["normalized_exact_match"], c["truth_nonblank"])] += 1
    keys = ("year", "model", "field", "race", "gender", "probability", "agrees", "match", "exact", "nonblank")
    # Send column names once. The page contains only aggregate frequencies.
    return {"columns": (*keys, "count"), "rows": [(*key, n) for key, n in buckets.items()],
            "scans": {year: len(ids) for year, ids in scans.items()}}
