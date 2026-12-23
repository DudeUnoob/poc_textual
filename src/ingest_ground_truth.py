"""Index cleaned XLSX ground truth files into schemas/."""
import json
import re
import sys
from collections import Counter
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import GROUND_TRUTH_DIR, SCHEMAS_DIR

YEAR_PATTERN = re.compile(r"Bastrop County (\d{4}) Clean\.xlsx$")


def merge_order(sheets: list[list[str]]) -> list[str]:
    """One left-to-right order for a decade. The most common header leads; a column only
    other sheets have goes right after the column it follows there."""
    counts = Counter(map(tuple, sheets))
    order: list[str] = []
    for header, _ in sorted(counts.items(), key=lambda item: (-item[1], -len(item[0]))):
        for i, name in enumerate(header):
            if name not in order:
                before = next((n for n in reversed(header[:i]) if n in order), None)
                order.insert(order.index(before) + 1 if before else 0, name)
    return order


def ingest() -> dict:
    index = {}
    columns_by_decade = {}
    column_order = {}
    for xlsx in sorted(GROUND_TRUTH_DIR.glob("Bastrop County * Clean.xlsx")):
        match = YEAR_PATTERN.search(xlsx.name)
        if not match:
            continue
        year = match.group(1)
        xl = pd.ExcelFile(xlsx)
        sheets = {}
        decade_columns: set[str] = set()
        for sheet in xl.sheet_names:
            df = pd.read_excel(xlsx, sheet_name=sheet)
            cols = [str(c) for c in df.columns if c and str(c).strip()]
            sheets[sheet] = {"columns": cols, "row_count": len(df)}
            decade_columns.update(cols)
        index[year] = {"file": xlsx.name, "sheets": sheets}
        columns_by_decade[year] = sorted(decade_columns)
        # Slave schedules list no surname column and use a separate form.
        column_order[year] = merge_order([
            [c for c in meta["columns"] if not re.fullmatch(r"Unnamed: \d+|.*\.\d+", c)]
            for meta in sheets.values() if "Surname" in meta["columns"]])

    SCHEMAS_DIR.mkdir(parents=True, exist_ok=True)
    (SCHEMAS_DIR / "ground_truth_index.json").write_text(json.dumps(index, indent=2))
    (SCHEMAS_DIR / "columns_by_decade.json").write_text(json.dumps(columns_by_decade, indent=2))
    (SCHEMAS_DIR / "column_order.json").write_text(json.dumps(column_order, indent=2) + "\n")
    print(f"Indexed {len(index)} decades -> {SCHEMAS_DIR}")
    for year, meta in sorted(index.items()):
        print(f"  {year}: {len(meta['sheets'])} sheets ({meta['file']})")
    return index


if __name__ == "__main__":
    ingest()
