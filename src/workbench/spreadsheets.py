"""Read-only spreadsheet intake. Never execute formulas or follow external links."""

import json
import re
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import BoundedSemaphore
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as CompressionError

from defusedxml import ElementTree as xml
from defusedxml.common import DefusedXmlException
from fastapi import APIRouter, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles.numbers import BUILTIN_FORMATS
from openpyxl.utils import column_index_from_string, get_column_letter
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from utils import load_column_schema

from .db import Batch, Page, SessionLocal
from .frontend import NO_STORE, render
from .schema import SCHEMAS

router = APIRouter()
READERS = BoundedSemaphore(2)
MB = 1024 * 1024
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
MAX_ROWS, MAX_COLUMNS = 15000, 320
MAX_GRID = 800_000
FIELDS = sorted(
    {"Line Number", "Sheet Number", "Sheet Side", "Page Number"}
    | {field for year in SCHEMAS for field in load_column_schema(year)}
)


def check(value, detail="This workbook has an invalid or unsupported structure."):
    if not value:
        raise HTTPException(422, detail)


def _part(z, name, limit=MB):
    check(z.getinfo(name).file_size <= limit, "This workbook part exceeds the local preview limit.")
    with z.open(name) as f:
        data = f.read(limit + 1)
    check(len(data) <= limit)
    return data


def _events(data):
    depth = events = 0
    for event, element in xml.iterparse(BytesIO(data), events=("start", "end"), forbid_dtd=True):
        if event == "start":
            depth += 1
            events += 1
            check(depth <= 48 and events <= 1_000_000, "The worksheet is too complex to preview.")
        else:
            depth -= 1
            yield element


def _text(node):
    # Concatenate rich text runs but exclude phonetic annotations.
    return "".join(c.text or "" for c in node.findall(NS + "t") + node.findall(NS + "r/" + NS + "t"))


def _styles(z):
    if "xl/styles.xml" not in z.namelist():
        return ["General"]
    root = xml.fromstring(_part(z, "xl/styles.xml"), forbid_dtd=True)
    custom = {
        int(n.attrib["numFmtId"]): n.attrib["formatCode"]
        for n in root.findall(NS + "numFmts/" + NS + "numFmt")
    }
    ids = [int(n.get("numFmtId", "0")) for n in root.findall(NS + "cellXfs/" + NS + "xf")]
    formats = [custom.get(i, BUILTIN_FORMATS.get(i, f"Format {i}")) for i in ids] or ["General"]
    check(sum(map(len, formats)) <= MB, "Too many expanded number formats.")
    return formats


def _sheets(z):
    infos = z.infolist()
    check(
        len(infos) <= 1000
        and len(infos) == len({i.filename.casefold() for i in infos})
        and sum(i.file_size for i in infos) <= 64 * MB
        and all(
            not (i.flag_bits & 1)
            and i.compress_type in (ZIP_DEFLATED, ZIP_STORED)
            and i.file_size <= max(1, i.compress_size) * 200
            for i in infos
        ),
        "Unusual archive size, encryption or duplicate parts. Save a smaller plain XLSX copy.",
    )
    check(
        not any(i.filename.lower().endswith("vbaproject.bin") for i in infos),
        "Use a workbook without macros.",
    )
    book = xml.fromstring(_part(z, "xl/workbook.xml"), forbid_dtd=True)
    rels = xml.fromstring(_part(z, "xl/_rels/workbook.xml.rels"), forbid_dtd=True)
    check(len({r.attrib["Id"] for r in rels}) == len(rels), "Duplicate worksheet references.")
    links = {
        r.attrib["Id"]: r.attrib["Target"]
        for r in rels
        if r.get("Type", "").endswith("/worksheet") and r.get("TargetMode") != "External"
    }
    sheets, paths = [], []
    for sheet in book.findall(NS + "sheets/" + NS + "sheet"):
        check(len(paths) < 100 and len(sheet.attrib["name"]) <= 100)
        target = links[sheet.attrib[RID]]
        path = target[1:] if target.startswith("/") else "xl/" + target
        check(re.fullmatch(r"xl/worksheets/[^/\\]+\.xml", path) and path not in paths)
        sheets.append({"name": sheet.attrib["name"], "state": sheet.get("state", "visible")})
        paths.append(path)
    check(1 <= len(sheets) <= 100 and len({s["name"].casefold() for s in sheets}) == len(sheets))
    return sheets, paths


def _sheet(data, strings, styles):
    """Keep sparse, addressable rows. Raw numeric lexical values avoid date and float coercion."""
    rows, hidden, hidden_cols, merges = {}, [], set(), []
    width = count = size = formula_count = missing_cache = 0
    auto_filter = None
    for node in _events(data):
        if node.tag == NS + "mergeCell":
            merges.append(node.attrib["ref"])
            check(len(merges) <= 5000)
        elif node.tag == NS + "autoFilter":
            auto_filter = node.get("ref", "present")
        elif node.tag == NS + "col" and node.get("hidden") in ("1", "true"):
            lo, hi = int(node.attrib["min"]), int(node.attrib["max"])
            hidden_cols.update(range(max(1, lo), min(MAX_COLUMNS, hi) + 1))
        elif node.tag == NS + "row":
            row = int(node.attrib["r"])
            check(1 <= row <= MAX_ROWS, f"Use a sheet with at most {MAX_ROWS:,} rows.")
            check(row not in rows, "Repeated worksheet row address. Repair the original first.")
            if node.get("hidden") in ("1", "true"):
                hidden.append(row)
            cells = rows[row] = {}
            for c in node.findall(NS + "c"):
                addr = re.fullmatch(r"([A-Z]{1,3})([0-9]+)", c.attrib["r"])
                check(addr and int(addr[2]) == row)
                col = column_index_from_string(addr[1])
                check(col <= MAX_COLUMNS, f"Use a sheet with at most {MAX_COLUMNS} columns.")
                check(col not in cells, "Repeated cell address. Repair the original first.")
                width = max(width, col)
                count += 1
                check(count <= 300000, "Select a smaller worksheet with at most 300,000 stored cells.")
                kind, style = c.get("t", "n"), int(c.get("s", "0"))
                check(0 <= style < len(styles))
                value = c.findtext(NS + "v")
                if kind == "s":
                    ix = int(value)
                    check(0 <= ix < len(strings))
                    value = strings[ix]
                elif kind == "inlineStr":
                    value = _text(c.find(NS + "is")) if c.find(NS + "is") is not None else None
                elif kind not in ("n", "d", "str", "e", "b"):
                    raise HTTPException(422, "Unsupported cell type. Save a plain XLSX copy.")
                f = c.find(NS + "f")
                formula = None
                if f is not None:
                    formula_count += 1
                    formula = "=" + (f.text or "")
                    if not value or kind == "e":
                        missing_cache += 1
                # Only display simple, unambiguous zero padding. Other formats remain explicit.
                mask = styles[style]
                display = None
                if (
                    kind == "n"
                    and value
                    and re.fullmatch(r"[0-9]+", value)
                    and re.fullmatch("0{2,80}", mask)
                ):
                    display = value.zfill(len(mask))
                size += len(value or "") + len(display or "") + len(formula or "")
                check(
                    size <= 6 * MB and max(len(value or ""), len(formula or "")) <= 32767,
                    "Too much text in this sheet. Preview a smaller copy.",
                )
                cells[col] = [value, display, formula, kind, style]
            node.clear()
    height = max(rows, default=0)
    check(
        height * width <= MAX_GRID,
        "The cell range is too large. Remove unused rows or columns in a copy.",
    )
    letters = [get_column_letter(i + 1) for i in range(width)]
    return {
        "rows": rows,
        "width": width,
        "height": height,
        "letters": letters,
        "hidden": hidden,
        "hiddenColumns": sorted(c for c in hidden_cols if c <= width),
        "merges": merges,
        "filter": auto_filter,
        "formats": styles,
        "formulaCount": formula_count,
        "missingCaches": missing_cache,
    }


def inspect_xlsx(file, sheet):
    check((file.filename or "").lower().endswith(".xlsx"), "Choose a plain .xlsx workbook.")
    data = file.file.read(12 * MB + 1)
    check(len(data) <= 12 * MB, "Choose an XLSX workbook up to 12 MB.")
    try:
        with ZipFile(BytesIO(data)) as z:
            sheets, paths = _sheets(z)
            if sheet == -1:
                sheet = next((i for i, s in enumerate(sheets) if s["state"] == "visible"), 0)
            check(0 <= sheet < len(sheets), "Select an available worksheet.")
            strings = []
            if "xl/sharedStrings.xml" in z.namelist():
                for node in _events(_part(z, "xl/sharedStrings.xml", 8 * MB)):
                    if node.tag == NS + "si":
                        strings.append(_text(node))
                        node.clear()
                        check(len(strings) <= 200000)
            parsed = _sheet(_part(z, paths[sheet], 16 * MB), strings, _styles(z))
            filename = Path(file.filename).name[:250]
            check(
                not re.search(r"[\x00-\x1f]", filename),
                "Choose a file without control characters in its name.",
            )
            return dict(
                parsed, sheets=sheets, sheet=sheet, sha256=sha256(data).hexdigest(), filename=filename
            )
    except (
        BadZipFile,
        KeyError,
        ValueError,
        IndexError,
        TypeError,
        OSError,
        EOFError,
        xml.ParseError,
        DefusedXmlException,
        CompressionError,
        NotImplementedError,
        OverflowError,
        LookupError,
    ) as e:
        raise HTTPException(422, "Unable to read this workbook safely. Save a plain XLSX copy.") from e


@router.get("/spreadsheets")
def index(request: Request):
    with SessionLocal() as s:
        batches = list(s.scalars(select(Batch).order_by(Batch.id.desc())))
        listed = [{"id": b.id, "name": b.name, "when": b.when} for b in batches]
        own = {field for b in batches for field in b.columns or ()}
    return render(request, "spreadsheets", {"fields": sorted(own.union(FIELDS)), "batches": listed})


@router.get("/spreadsheets/scans/{batch_id}")
def scans(batch_id: int):
    with SessionLocal() as s:
        pages = s.scalars(
            select(Page).where(Page.batch_id == batch_id, Page.import_error.is_(None)).order_by(Page.id)
        )
        return _json(
            [
                {
                    "id": p.id,
                    "name": p.original_filename,
                    "page": p.page_number,
                    "kind": p.kind,
                    "hash": p.sha256,
                }
                for p in pages
            ]
        )


def _json(data):
    # Avoid the second full copy and per-value conversion done by jsonable_encoder.
    return Response(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")),
        media_type="application/json",
        headers=NO_STORE,
    )


@router.post("/spreadsheets/preview")
def preview(file: UploadFile, sheet: int = Form(-1)):
    with READERS:
        return _json(inspect_xlsx(file, sheet))


class Mapping(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sha256: str
    header: int
    unit: str
    profile: str
    fields: list[str] = Field(max_length=MAX_COLUMNS)


def _literal_book(data, mapping):
    """A new, explicitly unaligned workbook. All cells are literal strings."""
    check(mapping.sha256 == data["sha256"], "The workbook changed. Check the preview again.")
    check(1 <= mapping.header <= data["height"] and len(mapping.fields) == data["width"] > 0)
    check(
        all(
            len(x) <= 160 and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", x)
            for x in [*mapping.fields, mapping.profile, mapping.unit]
        )
    )
    rows = data["rows"]

    def literal(c):
        if not c:
            return None
        return c[2] if c[2] is not None else c[1] if c[1] is not None else c[0]

    def source():
        for n in range(1, data["height"] + 1):
            yield [literal(rows.get(n, {}).get(i + 1)) for i in range(data["width"])]

    def guide():
        yield ["Unaligned draft", "Original coordinates in Source text"]
        yield ["Workbook", data["filename"]]
        yield ["SHA-256", data["sha256"]]
        yield ["Worksheet", data["sheets"][data["sheet"]]["name"]]
        yield ["Header row", str(mapping.header)]
        yield ["Row represents", mapping.unit]
        yield ["Mapping profile", mapping.profile]
        yield [
            "Source text",
            "Formulas are inert text. Simple zero masks retained. Hidden data included.",
        ]
        yield ["Column", "Heading", "Proposed field", "Hidden column"]
        for i, letter in enumerate(data["letters"]):
            yield [
                letter,
                literal(rows.get(mapping.header, {}).get(i + 1)),
                mapping.fields[i] or None,
                "Yes" if i + 1 in data["hiddenColumns"] else "No",
            ]

    wb = Workbook(write_only=True)
    parts = {"Mapping draft": guide, "Source text": source}
    for title, body in parts.items():
        ws = wb.create_sheet(title)
        for row in body():
            out = []
            for value in row:
                cell = WriteOnlyCell(ws, value=value)
                cell.data_type = "s"
                out.append(cell)
            ws.append(out)
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    verified = load_workbook(buf, read_only=True, keep_links=False)
    try:
        for title, body in parts.items():
            ws = verified[title]
            width = 4 if title == "Mapping draft" else data["width"]
            actual = ws.iter_rows(max_col=width)
            for expected in body():
                cells = next(actual, ())
                check(
                    len(cells) == width
                    and all(c.data_type != "f" for c in cells)
                    and [c.value or None for c in cells]
                    == [v or None for v in expected] + [None] * (width - len(expected)),
                    "Could not verify the draft. Download the JSON preview instead.",
                )
            check(next(actual, None) is None)
    finally:
        verified.close()
    return buf.getvalue()


@router.post("/spreadsheets/export")
def export(file: UploadFile, sheet: int = Form(...), mapping: str = Form(...)):
    try:
        plan = Mapping.model_validate_json(mapping)
    except ValidationError as exc:
        raise HTTPException(422, "Check the mapping and try again.") from exc
    with READERS:
        data = inspect_xlsx(file, sheet)
        result = _literal_book(data, plan)
        return Response(
            result,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={**NO_STORE, "Content-Disposition": 'attachment; filename="unaligned-draft.xlsx"'},
        )
