"""Compare one verified scan against a physical page in a cleaned workbook."""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import nullcontext
import json
from pathlib import Path
import re
import sys
from zipfile import is_zipfile

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import RESULTS_DIR
from scoring import accuracy, classify_strategy, field_match, line_number, score
from workbench.schema import SCHEMAS

COMPARE_FIELDS_BY_YEAR = {year: s.fields for year, s in SCHEMAS.items()}
PRIORITY_FIELDS_BY_YEAR = {year: s.priority_fields for year, s in SCHEMAS.items()}
ROW_ACCURACY_THRESHOLD = .8


def _check_sheet(sheet):
    if sheet.sheet_state != "visible":
        raise ValueError("Hidden worksheet. Confirm the source before scoring.")
    if sheet.merged_cells.ranges:
        raise ValueError("Merged cells need manual mapping before scoring.")
    if (any(r.hidden for r in sheet.row_dimensions.values())
            or any(c.hidden for c in sheet.column_dimensions.values())
            or sheet.auto_filter.filterColumn):
        raise ValueError("Hidden or filtered rows or columns need manual verification.")


def load_ground_truth(xlsx_path: str, sheet_name: str) -> pd.DataFrame:
    """Read literal cells, including 'None' and leading zeros. Reject ambiguous headings."""
    path = Path(xlsx_path)
    # For OOXML inspect visibility and formulas before the dataframe conversion.
    source = (pd.ExcelFile(path, engine="openpyxl", engine_kwargs={"read_only": False, "data_only": False})
              if path.is_file() and is_zipfile(path) else nullcontext(path))
    with source as book:
        if isinstance(book, pd.ExcelFile):
            if sheet_name not in book.sheet_names:
                raise ValueError(f"Unknown worksheet {sheet_name!r}")
            sheet = book.book[sheet_name]
            _check_sheet(sheet)
        frame = pd.read_excel(book, sheet_name=sheet_name, header=None, dtype=object,
                              keep_default_na=False)
        if frame.empty:
            raise ValueError("Empty ground-truth sheet")
        # Read the unmodified header before pandas can disambiguate duplicate names.
        if list(frame.columns) == list(range(len(frame.columns))):
            headings = list(frame.iloc[0])
            if any(not isinstance(c, str) or not c.strip() or c.startswith("=") for c in headings):
                raise ValueError("Blank or invalid heading. Map all columns before scoring.")
            frame = frame.iloc[1:].reset_index(drop=True)
            frame.columns = [c.strip() for c in headings]
        if len(set(str(c).strip().casefold() for c in frame.columns)) != len(frame.columns):
            raise ValueError("Duplicate headings. Resolve field mappings before scoring.")
        if isinstance(book, pd.ExcelFile):
            # Cached formula results and spreadsheet error cells can masquerade as blanks.
            issues = {}
            for row in sheet.iter_rows(min_row=2, max_row=len(frame)+1, max_col=len(frame.columns)):
                for cell in row:
                    if cell.data_type in {"f", "e"}:
                        issues[cell.row-2, frame.columns[cell.column-1]] = cell.coordinate
                    elif (cell.data_type == "n" and cell.value is not None
                          and re.fullmatch(r"00+", cell.number_format)):
                        # An explicit zero-padding format is part of the printed identifier.
                        frame.iat[cell.row-2, cell.column-1] = str(cell.value).zfill(len(cell.number_format))
            frame.attrs["issues"] = issues
    return frame


def find_line_number_column(columns) -> str | None:
    candidates = [c for c in columns if str(c).strip().casefold() == "line number"]
    if len(candidates) > 1:
        raise ValueError("Duplicate Line Number columns")
    return candidates[0] if candidates else None


def _blocks(frame, line_col, year=None):
    """Allow a reset to 1. Other reversals and mixed A/B sides need explicit ranges."""
    if frame.empty:
        raise ValueError("Empty truth page")
    if not line_col or line_col not in frame:
        raise ValueError("No Line Number column. Confirm an alternate alignment.")
    first = 0
    previous = None
    side = {1900: 50, 1910: 50, 1920: 50, 1930: 50, 1940: 40}.get(year)
    for i, value in enumerate(frame[line_col]):
        try:
            current = line_number(value)
        except ValueError as exc:
            raise ValueError(f"Invalid Line Number at Excel row {i+2}. Verify the data-row range.") from exc
        if previous is not None:
            if current == 1 and previous != 1:
                yield first, i
                first = i
            elif current <= previous or (side and previous <= side < current):
                raise ValueError(f"Duplicate line or ambiguous boundary at Excel row {i+2} "
                                 f"({previous} to {current}). Supply a verified data-row range.")
        previous = current
    yield first, len(frame)


def split_into_physical_pages(gt_df: pd.DataFrame, line_col: str, year=None) -> list[pd.DataFrame]:
    return [gt_df.iloc[start:end].reset_index(drop=True)
            for start, end in _blocks(gt_df, line_col, year)]


def check_year(year):
    if str(year) == "1860":
        raise ValueError("1860 requires verified household and family alignment. No printed line join.")


def reference_page(frame, physical_page, year=None, gt_row_start=None, gt_row_count=None, fields=None):
    """Return a single checked block, its zero-based offset and known total page count."""
    check_year(year)
    if type(physical_page) is not int or physical_page < 1:
        raise ValueError("Specify a positive ground-truth page number")
    line_col = find_line_number_column(frame.columns)
    if line_col is None:
        raise ValueError("No Line Number column. Confirm an alternate alignment.")
    total = None
    if gt_row_start is not None or gt_row_count is not None:
        if (type(gt_row_start) is not int or type(gt_row_count) is not int
                or min(gt_row_start, gt_row_count) < 1 or gt_row_start+gt_row_count-1 > len(frame)):
            raise ValueError("Invalid explicit ground-truth data-row range")
        start = gt_row_start-1
        end = start+gt_row_count
        keys = [line_number(v) for v in frame.iloc[start:end][line_col]]
        if any(b <= a for a, b in zip(keys, keys[1:])):
            raise ValueError("Duplicate or reordered lines within the selected data-row range")
    else:
        chosen = None
        try:
            for count, block in enumerate(_blocks(frame, line_col, year), 1):
                if count == physical_page:
                    chosen = block
            total = count
        except ValueError:
            # Later ambiguity cannot shift a page already closed by a clear reset.
            if chosen is None:
                raise
        if chosen is None:
            raise ValueError("Ground truth page out of range")
        start, end = chosen
    for (index, field), address in frame.attrs.get("issues", {}).items():
        if start <= index < end and (fields is None or field in fields or field == line_col):
            raise ValueError(f"Formula or error in reference cell {address}. Verify a literal value.")
    page = frame.iloc[start:end].rename(columns={line_col: "Line Number"})
    return page.to_dict(orient="records"), start, total


def compare(extracted_json: str, gt_xlsx: str, gt_sheet: str, year: int, physical_page: int,
            *, fields=None, gt_row_start=None, gt_row_count=None) -> tuple[dict, list]:
    """Score the declared schema, independent of which keys a model happened to return."""
    check_year(year)
    data = json.loads(Path(extracted_json).read_text(encoding="utf-8-sig"))
    if data.get("census_year", year) != year:
        raise ValueError("Extraction year differs from the reference year")
    frame = load_ground_truth(gt_xlsx, gt_sheet)
    if fields is None:
        fields = [c for c in COMPARE_FIELDS_BY_YEAR.get(year, []) if c in frame.columns]
    truth, start, total = reference_page(frame, physical_page, year, gt_row_start, gt_row_count, fields)
    metrics, cells = score(data, truth, fields)
    by_line = defaultdict(dict)
    by_field = defaultdict(list)
    for cell in cells:
        by_field[cell["field"]].append(cell)
        by_line[cell["line"]][cell["field"]] = cell
    results = []
    for line, group in by_line.items():
        matched = sum(c["match"] for c in group.values())
        results.append({
            "line_number": line, "row_status": next(iter(group.values()))["row_status"],
            "fields": group, "all_match": matched == len(fields),
            "all_exact": all(c["normalized_exact_match"] for c in group.values()),
            "fields_matched": matched, "fields_total": len(fields),
            "field_match_rate": matched / len(fields),
        })
    priority = [c for c in cells if c["field"] in PRIORITY_FIELDS_BY_YEAR.get(year, [])]
    diag = data.get("diagnostics", {})
    metrics.update({
        "census_year": year, "sheet": gt_sheet, "physical_page": physical_page,
        "gt_row_start": start+1, "gt_row_count": len(truth), "total_physical_pages_in_sheet": total,
        "fields_compared": fields, "rows_compared": len(results),
        "unscored_reference_fields": [c for c in frame.columns if c not in fields
                                      and str(c).casefold() != "line number"],
        "field_accuracy": {f: accuracy(group) for f, group in by_field.items()},
        "field_exact_accuracy": {f: accuracy(group, "normalized_exact_match") for f, group in by_field.items()},
        "overall_field_accuracy": metrics["cell_accuracy"], "priority_field_accuracy": accuracy(priority),
        "avg_row_field_match_rate": metrics["cell_accuracy"],
        "row_accuracy_at_80pct": sum(r["field_match_rate"] >= ROW_ACCURACY_THRESHOLD for r in results)/len(results),
        "extraction_coverage": metrics["row_recall"],
        "missing_row_rate": metrics["missing_rows"]/metrics["truth_rows"],
        "retry_attempted": diag.get("retry_attempted", False),
        "retry_recovered_lines": diag.get("retry_recovered_lines", []),
        "illegible_lines": diag.get("illegible_lines", []),
    })
    return metrics, results


def print_report(metrics: dict):
    print(f"\n{'='*55}")
    print(f"  ACCURACY REPORT — {metrics['census_year']} Census, sheet '{metrics['sheet']}',"
          f" page {metrics['physical_page']}/{metrics['total_physical_pages_in_sheet'] or '?'}")
    print(f"{'='*55}")
    print(f"  Rows compared:          {metrics['rows_compared']}")
    print(f"  Row-level accuracy:     {metrics['row_accuracy']:.1%}")
    print(f"  Avg per-row field match:  {metrics['avg_row_field_match_rate']:.1%}")
    print(f"  Row accuracy @{ROW_ACCURACY_THRESHOLD:.0%} fields: {metrics['row_accuracy_at_80pct']:.1%}")
    print(f"  Tolerant field accuracy: {metrics['overall_field_accuracy']:.1%}")
    print(f"  Exact field accuracy    {metrics['exact_accuracy']:.1%} over {metrics['cells_scored']} cells")
    if metrics["nonblank_exact_accuracy"] is not None:
        print(f"  Nonblank exact accuracy {metrics['nonblank_exact_accuracy']:.1%} over {metrics['nonblank_scored']} cells")
    print(f"  Missing rows {metrics['missing_rows']} · Extra rows {metrics['extra_rows']}")
    if metrics.get("priority_field_accuracy") is not None:
        print(f"  Priority field accuracy:  {metrics['priority_field_accuracy']:.1%}")
    print(f"  (Compared {len(metrics.get('fields_compared', []))} extracted fields)")
    cov = metrics.get("extraction_coverage")
    if cov is not None:
        print(f"  Extraction coverage:    {cov:.1%}"
              f"  (missing lines: {metrics.get('missing_lines') or 'none'})")
        if metrics.get("retry_attempted"):
            print(f"  Retry recovered lines:  {metrics.get('retry_recovered_lines') or 'none'}")
        if metrics.get("illegible_lines"):
            print(f"  Illegible lines:        {metrics.get('illegible_lines')}")
    print(f"\n  Field breakdown (worst → best, only fields with data):")
    scored = {k: v for k, v in metrics["field_accuracy"].items() if v is not None}
    for field, acc in sorted(scored.items(), key=lambda x: x[1]):
        bar = "█" * int(acc * 25)
        print(f"    {field:<35} {acc:.1%}  {bar}")
    print()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--extracted", required=True)
    parser.add_argument("--ground-truth", required=True)
    parser.add_argument("--sheet", required=True)
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument("--page", type=int, required=True,
                        help="1-indexed physical page within --sheet, matching your scan")
    parser.add_argument("--fields", nargs="+", help="Required scored columns. Quote multi-word names.")
    parser.add_argument("--gt-row-start", type=int, help="Verified first data row, excluding header")
    parser.add_argument("--gt-row-count", type=int)
    parser.add_argument("--save", default=str(RESULTS_DIR / "comparison.json"))
    args = parser.parse_args()

    metrics, results = compare(args.extracted, args.ground_truth, args.sheet,
                                args.year, args.page, fields=args.fields,
                                gt_row_start=args.gt_row_start, gt_row_count=args.gt_row_count)
    print_report(metrics)

    Path(args.save).parent.mkdir(parents=True, exist_ok=True)
    with open(args.save, "w") as f:
        json.dump({"metrics": metrics, "results": results}, f, indent=2, default=str)
    print(f"  Detailed results → {args.save}")
