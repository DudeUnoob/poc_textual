"""What we know about the records in a batch.

Any record can be reviewed. The pages of a batch are described by its ``record_type`` and the
columns to read. The U.S. census forms below are the ones we know more about: their columns, the
order of the cleaned workbooks, their printed lines and what to watch for. Everything here that is
looked up by census year answers "nothing special" for a year or a record it has not seen.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import json
import re
from typing import TYPE_CHECKING

from paths import SCHEMAS_DIR
from utils import COMPARE_FIELDS_1950, PRIORITY_FIELDS_1950, load_column_schema

if TYPE_CHECKING:
    from .db import Batch

CENSUS = "U.S. census"
MAX_LINES = 500  # as many rows as a saved layout can hold
MAX_COLUMNS = 150
_RESERVED = {"line number", "page number"}  # every export has these two already

# Left to right, exactly as the team's cleaned workbooks have them (src/ingest_ground_truth.py).
WORKBOOK_ORDER: dict[int, list[str]] = {
    int(year): names
    for year, names in json.loads((SCHEMAS_DIR / "column_order.json").read_text()).items()}
# The 1940 form prints no dwelling number. Keep a place for one when it was written anyway.
WORKBOOK_ORDER[1940].insert(WORKBOOK_ORDER[1940].index("Family Number"), "Dwelling Number")

_DWELLING_1900 = "Number of Dwelling in Order of Visitation"
DWELLING = {"Dwelling Number", _DWELLING_1900}
FAMILY = {"Family Number"}
RELATION = {"Relation to Head of House", "Relationship", "Relation to Head"}

_RACE_NOTE = ("Race was rarely marked in {}. Enumerators were told to leave it blank for white people "
              "and to write a letter for everyone else. Check the scan before leaving this empty.")
_NOTES = {(1850, "Race"): _RACE_NOTE.format(1850), (1860, "Race"): _RACE_NOTE.format(1860)}


def column_label(name: str) -> str:
    return "Dwelling Number" if name == _DWELLING_1900 else name


def field_note(year: int, name: str) -> str | None:
    """Something every reviewer should know about this column before trusting a blank."""
    return _NOTES.get((year, name))


def in_order(year: int, names: Iterable[str], first: Iterable[str] = ()) -> list[str]:
    """Sort columns the way this form's workbook does, after any the batch lists itself.
    Unknown names keep their order, last."""
    names = list(dict.fromkeys(names))
    order = {name: i for i, name in enumerate(dict.fromkeys([*first, *WORKBOOK_ORDER.get(year, ())]))}
    return sorted(names, key=lambda name: order.get(name, len(order) + names.index(name)))


@dataclass(frozen=True)
class CensusSchema:
    year: int
    fields: list[str]
    priority_fields: list[str]
    expected_lines: int
    data_top: float
    data_bottom: float


SCHEMAS = {
    1950: CensusSchema(
        year=1950,
        fields=COMPARE_FIELDS_1950,
        priority_fields=PRIORITY_FIELDS_1950,
        expected_lines=30,
        data_top=0.32,
        data_bottom=0.645,
    )
}


# Printed identifiers can reach 100. Physical row geometry lives in row_grid.
_CORE = ["Dwelling Number", "Family Number", "Surname", "Given Name",
         "Relation to Head of House", "Relationship", "Relation to Head",
         "Race", "Gender", "Sex", "Age", "Marital Status", "Birth Place",
         "Birthplace", "Father's Birthplace", "Mother's Birthplace",
         "Father's Birth Place", "Mother's Birth Place", "Occupation", "Industry"]
# One printed column under two headers. No workbook sheet has both, so ask for it once.
_SAME_COLUMN = {1880: {"Street Name"}, 1920: {"Street Number"}}
_FIELDS = ["Street", "Street Name", "Street Number", "House Number", _DWELLING_1900, *_CORE]
# What runs were asked for before each run recorded its own columns. Their page checks are
# tied to these exact lists, so later changes to a schema must not reach them.
UNRECORDED_FIELDS = {1950: list(COMPARE_FIELDS_1950)}
for year in range(1850, 1950, 10):
    # No cleaned 1890 workbook exists in this project.
    columns = (set(_CORE) - {"Sex", "Relationship", "Relation to Head", "Birth Place",
                             "Father's Birth Place", "Mother's Birth Place", "Industry"}
               if year == 1890 else set(load_column_schema(year)))
    UNRECORDED_FIELDS[year] = [f for f in _FIELDS if f in columns and f != _DWELLING_1900]
    columns -= _SAME_COLUMN.get(year, set())
    if not {"Surname", "Given Name", "Age"} <= columns:
        raise ValueError(f"Missing population schema for {year}")
    fields = in_order(year, [field for field in _FIELDS if field in columns])
    SCHEMAS[year] = CensusSchema(
        year=year, fields=fields,
        priority_fields=[field for field in fields if field in PRIORITY_FIELDS_1950
                         or field in {"Sex", "Relationship", "Relation to Head", "Birthplace"}],
        expected_lines=100, data_top=0, data_bottom=1,
    )


def split_columns(text: str) -> list[str]:
    """Names typed one per line, or a header row pasted from a spreadsheet (tabs).
    Commas only separate a single typed line, because names such as "Cannot Read, Write" have them."""
    parts = re.split(r"[\t\r\n]+", text.strip())
    return parts if len(parts) > 1 else text.split(",")


def check_columns(names: Iterable[str]) -> list[str]:
    """The columns as the reader will be asked for them. The two every export has are left out."""
    columns = [name for name in (" ".join(name.split()) for name in names)
               if name and name.casefold() not in _RESERVED]
    seen: set[str] = set()
    for name in columns:
        if not name[0].isalnum() or not name.isprintable() or len(name) > 120 or name.casefold() in {"constructor", "prototype"}:
            raise ValueError(f"Check the column name {name[:60]!r}. Start with a letter or a number.")
        if name.casefold() in seen:
            raise ValueError(f"Two columns are called {name!r}. Give each its own name.")
        seen.add(name.casefold())
    if len(columns) > MAX_COLUMNS:
        raise ValueError(f"Use at most {MAX_COLUMNS} columns.")
    return columns


def schema_for(batch: Batch) -> CensusSchema:
    """The batch's own columns first, else those of the census form we know for its year.
    ``fields`` is empty while nobody has said which columns these pages have."""
    known = SCHEMAS.get(batch.census_year)
    if known and not batch.columns:
        return known
    return CensusSchema(year=batch.census_year, fields=list(batch.columns or ()), priority_fields=[],
                        expected_lines=known.expected_lines if known else MAX_LINES, data_top=0, data_bottom=1)


def batch_order(batch: Batch, names: Iterable[str]) -> list[str]:
    return in_order(batch.census_year, names, batch.columns or ())


def workbook_columns(batch: Batch) -> tuple[str, ...]:
    """Every column a reviewer may fill in on this batch, asked for or not."""
    return tuple(dict.fromkeys([*(batch.columns or ()), *WORKBOOK_ORDER.get(batch.census_year, ())]))


def get_schema(year: int) -> CensusSchema:
    try:
        return SCHEMAS[year]
    except KeyError as exc:
        raise ValueError(f"No known census form for {year}. Name the columns to read.") from exc
