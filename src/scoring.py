"""One page scorer for the command line, calibration and model benchmarks."""
from __future__ import annotations

from collections import defaultdict
import math
from numbers import Integral, Real
import re

from fuzzywuzzy import fuzz
import pandas as pd


def clean(value):
    """Retain original text (including literal 'None', 'NA' and leading zeros)."""
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, Real) and not isinstance(value, Integral):
        if math.isnan(value):
            return None
        if not math.isfinite(value):
            raise ValueError("Nonfinite score input")
        # Spreadsheet numbers such as 1.0 have no text formatting to preserve.
        if float(value).is_integer():
            return int(value)
    if isinstance(value, (list, dict, tuple)):
        raise ValueError("Each score input must be a single value")
    return value


def _norm(value):
    value = clean(value)
    return "" if value is None else str(value).strip().casefold()


def classify_strategy(field_name: str) -> str:
    """Only explicitly listed fields receive partial credit."""
    key = field_name.strip().casefold()
    if key == "age":
        return "numeric"
    if key in {"surname", "first name", "given name", "last name", "name"}:
        return "fuzzy_name"
    if key in {"relation to head", "relation to head of house", "relationship",
               "birthplace", "birth place", "father's birthplace", "mother's birthplace",
               "father's birth place", "mother's birth place", "occupation", "industry"}:
        return "fuzzy"
    return "exact"


def field_match(ext_val, gt_val, strategy: str) -> bool:
    e, g = _norm(ext_val), _norm(gt_val)
    if e == g:
        return True
    if not e or not g:
        return False
    if strategy == "numeric":
        try:
            return abs(float(e) - float(g)) <= 1
        except ValueError:
            return False
    if strategy in {"fuzzy", "fuzzy_name"}:
        return fuzz.ratio(e, g) >= 85
    return False


def matches(field, a, b):
    return field_match(a, b, classify_strategy(field))


def line_number(value) -> int:
    """Printed line keys are positive integers. '01' collides with 1."""
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
        value = int(value)
    if (isinstance(value, bool) or not isinstance(value, Real)
            or not 1 <= value <= 2**53-1 or value != int(value)):
        raise ValueError(f"Invalid printed line number {value!r}. Verify the alignment.")
    return int(value)


def _keyed(rows, key="Line Number"):
    indexed = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Expected one object per row")
        line = line_number(row.get(key))
        if line in indexed:
            raise ValueError(f"Duplicate line number {line}. Verify the page boundaries.")
        indexed[line] = row
    return indexed


def validate_fields(fields):
    if (not isinstance(fields, (list, tuple)) or not fields
            or any(not isinstance(f, str) or _norm(f) in {"", "line number"} for f in fields)):
        raise ValueError("Declare at least one valid scoring field other than Line Number")
    if len({_norm(f) for f in fields}) != len(fields):
        raise ValueError("Repeated scoring fields")


def accuracy(cells, key="match"):
    return sum(c[key] for c in cells) / len(cells) if cells else None


def cell_metrics(cells):
    """These measures always include the denominators. Empty strata are undefined."""
    nonblank = [c for c in cells if c["truth_nonblank"]]
    return {
        "cells_scored": len(cells), "correct_cells": sum(c["match"] for c in cells),
        "cell_accuracy": accuracy(cells),
        "exact_correct": sum(c["normalized_exact_match"] for c in cells),
        "exact_accuracy": accuracy(cells, "normalized_exact_match"),
        "raw_exact_accuracy": accuracy(cells, "raw_exact_match"),
        "nonblank_scored": len(nonblank), "nonblank_accuracy": accuracy(nonblank),
        "nonblank_exact_accuracy": accuracy(nonblank, "normalized_exact_match"),
        "false_blanks": sum(not _norm(c["extracted"]) for c in nonblank),
    }


def score(payload, truth, fields):
    """Score every declared field on the union of page keys.

    A missing field, missing person and extra person each fail even if both
    rendered values are blank. An explicit blank on an aligned field can agree.
    """
    validate_fields(fields)
    gt, pred = _keyed(truth), _keyed(payload["records"])
    if not gt:
        raise ValueError("Empty truth page")
    if list(gt) != sorted(gt):
        raise ValueError("Reordered truth rows. Verify the page boundaries.")
    raw = _keyed(payload["raw_records"]) if "raw_records" in payload else pred
    conf = _keyed(payload.get("confidence", []), "line_number")
    if raw.keys() - pred.keys() or conf.keys() - pred.keys():
        raise ValueError("A raw or confidence row has no corresponding extraction")
    rows = defaultdict(list)
    for line in sorted(gt.keys() | pred.keys()):
        status = "extra" if line not in gt else "missing" if line not in pred else "aligned"
        for field in fields:
            if line in gt and field not in gt[line]:
                raise ValueError(f"Missing required ground-truth field {field!r} at line {line}")
            a = clean(pred.get(line, {}).get(field))
            b = clean(gt.get(line, {}).get(field))
            original = clean(raw.get(line, {}).get(field))
            present = field in pred.get(line, {})
            aligned = status == "aligned" and present
            strategy = classify_strategy(field)
            matched = aligned and field_match(a, b, strategy)
            exact = aligned and field_match(a, b, "exact")
            literal = (aligned and field in raw.get(line, {})
                       and ("" if original is None else str(original)) == ("" if b is None else str(b)))
            confidence = conf.get(line, {}).get("fields", {}).get(field, "unknown") if present else "unknown"
            rows[line].append({
                "line": line, "field": field, "raw": original, "extracted": a, "ground_truth": b,
                "match": matched, "strategy": strategy, "normalized_exact_match": exact,
                "raw_exact_match": literal, "row_status": status, "field_present": present,
                "model_confidence": confidence, "truth_nonblank": bool(_norm(b)),
                "review": not exact or confidence != "high",
            })

    cells = [c for group in rows.values() for c in group]
    matched_rows = sum(all(c["match"] for c in group) for group in rows.values())
    exact_rows = sum(all(c["normalized_exact_match"] for c in group) for group in rows.values())
    missing, extra = sorted(gt.keys()-pred.keys()), sorted(pred.keys()-gt.keys())
    return {
        "truth_rows": len(gt), "extracted_rows": len(pred), "rows_scored": len(rows),
        "missing_rows": len(missing), "extra_rows": len(extra),
        "missing_lines": missing, "extra_lines": extra,
        "row_recall": (len(gt)-len(missing))/len(gt),
        "row_precision": (len(pred)-len(extra))/len(pred) if pred else None,
        "matched_rows": matched_rows, "row_accuracy": matched_rows/len(rows),
        "exact_row_accuracy": exact_rows/len(rows),
        "missing_fields": sum(c["row_status"] == "aligned" and not c["field_present"] for c in cells),
        **cell_metrics(cells),
    }, cells
