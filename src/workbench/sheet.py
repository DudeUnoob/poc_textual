"""The page as a spreadsheet: every line and column of one physical page, in workbook order.

Household numbers are written once, on the first line of a household. The cleaned
workbooks repeat them on every line, so ``carry_down`` proposes them for the rest of the
household. A proposal is shown in the cell and only becomes data when a reviewer saves it.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import re
from typing import NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .db import ExtractionRun, FieldCandidate, Page
from .form_columns import field_spans
from .schema import (DWELLING, FAMILY, RELATION, UNRECORDED_FIELDS, batch_order, column_label, field_note,
                     schema_for, workbook_columns)
from .services import QUEUE_STATUSES

_NAMES = {"Surname", "Given Name"}
_HEAD = re.compile(r"\b(head|self)\b", re.IGNORECASE)  # 1880 workbooks say "Self (Head)"


class Line(NamedTuple):
    number: int
    values: dict[str, str | None]
    unreadable: frozenset[str] = frozenset()  # written on the form, but nobody could read it


@dataclass(frozen=True)
class Carried:
    value: str
    origin: str  # "line 12", or "page 3, line 50" when the household began on the page before


@dataclass(frozen=True)
class Column:
    name: str                              # the workbook's own header, as exported
    label: str
    note: str | None
    span: tuple[float, float] | None       # where to look across the row strip
    rank: int                              # place in the workbook, counting the columns in ``more``
    asked: bool                            # whether the reader was asked for it on this page


@dataclass(frozen=True)
class Cell:
    value: str | None
    status: str | None                     # None: the reader returned nothing for this cell
    carried: Carried | None = None


@dataclass(frozen=True)
class Row:
    line: int
    open: bool
    deferred: bool                         # open, and everything left on it was set aside for later
    cells: list[Cell]


@dataclass(frozen=True)
class Sheet:
    page_id: int
    columns: list[Column]
    rows: list[Row]
    more: list[Column]                     # workbook columns the reader was not asked for


def carry_down(lines: list[Line], start: dict[str, Carried] | None = None, place: str = "line {}",
               ) -> tuple[dict[tuple[int, str], Carried], dict[str, Carried]]:
    """Fill blank household numbers from the nearest line above in the same household.

    Returns the proposals by (line, field), and the numbers still in effect after the last
    line, for a household that continues on the next page. A number that is there but cannot be
    read ends the run: the lines below may belong to it, never to the household above it.
    """
    current = dict(start or {})
    proposed: dict[tuple[int, str], Carried] = {}
    for line, values, unreadable in lines:
        written = {name for name, value in values.items() if value} | unreadable
        head = any(_HEAD.search(values.get(name) or "") for name in RELATION)
        family, dwelling = written & FAMILY, written & DWELLING
        for field in values.keys() & (DWELLING | FAMILY):
            # A new household with an unread number must not inherit its neighbor's.
            new_household = head and not family if field in DWELLING else head or dwelling
            if field in unreadable or new_household and not values[field]:
                current.pop(field, None)
            elif values[field]:
                current[field] = Carried(values[field], place.format(line))
            elif field in current and written & _NAMES:
                proposed[line, field] = current[field]
    return proposed, current


def page_fields(run: ExtractionRun, page: Page) -> list[str]:
    """The columns this run asked the reader for on this page."""
    mapped = run.config.get("page_schemas", {}).get(str(page.id), {})
    return mapped.get("fields") or run.config.get("fields") or UNRECORDED_FIELDS.get(page.batch.census_year, [])


def _columns(run: ExtractionRun, page: Page, lines: dict[int, dict[str, FieldCandidate]]) -> list[str]:
    """What the page shows: what the reader was asked for, what reviewers added, and always the
    dwelling number where the form prints one."""
    batch = page.batch
    return batch_order(batch, [*page_fields(run, page), *(name for row in lines.values() for name in row),
                               *(name for name in schema_for(batch).fields if name in DWELLING)])


def addable(run: ExtractionRun, page: Page) -> set[str]:
    """Columns a reviewer can fill in when the reader returned nothing for them."""
    return {*page_fields(run, page), *workbook_columns(page.batch)} - {"Line Number"}


def _lines(s: Session, run_id: int, page_id: int) -> dict[int, dict[str, FieldCandidate]]:
    lines: dict[int, dict[str, FieldCandidate]] = defaultdict(dict)
    for c in s.scalars(select(FieldCandidate).where(
            FieldCandidate.run_id == run_id, FieldCandidate.page_id == page_id)
            .options(selectinload(FieldCandidate.decisions)).order_by(FieldCandidate.line_number)):
        lines[c.line_number][c.field_name] = c
    return lines


def _unreadable(c: FieldCandidate) -> bool:
    """A reviewer said so, or the reader did, or the reader's empty answer is one it did not trust."""
    if c.status not in QUEUE_STATUSES:
        return c.status == "unreadable"
    return c.normalized_value == "[illegible]" or not c.normalized_value and (
        c.row_legibility == "illegible" or c.model_confidence == "low")


def _values(lines: dict[int, dict[str, FieldCandidate]], fields: list[str]) -> list[Line]:
    from .workspace import _current_value
    return [Line(line, {name: _current_value(row[name]) if name in row else None for name in fields},
                 frozenset(name for name, cell in row.items() if _unreadable(cell)))
            for line, row in lines.items()]


def _households(s: Session, run: ExtractionRun, page: Page, start: dict[str, Carried], place: str = "line {}"):
    lines = _lines(s, run.id, page.id)
    return carry_down(_values(lines, _columns(run, page, lines)), start, place)


def _start(s: Session, run: ExtractionRun, page: Page) -> dict[str, Carried]:
    """Household numbers in effect at the foot of the physical page before this one."""
    before = page.page_number and s.scalar(select(Page).where(
        Page.batch_id == page.batch_id, Page.page_number == page.page_number - 1, Page.kind == "census"))
    if not before:
        return {}
    return _households(s, run, before, {}, f"page {before.page_number}, line {{}}")[1]


def household_numbers(s: Session, run: ExtractionRun, page: Page) -> dict[tuple[int, str], Carried]:
    return _households(s, run, page, _start(s, run, page))[0]


def page_sheet(s: Session, run: ExtractionRun, page: Page) -> Sheet:
    year = page.batch.census_year
    lines = _lines(s, run.id, page.id)
    asked = page_fields(run, page)
    fields = _columns(run, page, lines)
    proposed, _ = carry_down(_values(lines, fields), _start(s, run, page))
    spans = field_spans(year)
    order = batch_order(page.batch, [*fields, *sorted(addable(run, page))])

    def column(name: str) -> Column:
        return Column(name, column_label(name), field_note(year, name), spans.get(name), order.index(name),
                      name in asked)

    rows = []
    for line, values, _ in _values(lines, fields):
        found = lines[line]
        left = {c.status for c in found.values()} & QUEUE_STATUSES
        rows.append(Row(line, bool(left), left == {"deferred"}, [
            Cell(values[name], found[name].status if name in found else None,
                 proposed.get((line, name)) if name not in found or found[name].status in QUEUE_STATUSES else None)
            for name in fields]))
    return Sheet(page.id, [column(name) for name in fields], rows,
                 [column(name) for name in order if name not in fields])
