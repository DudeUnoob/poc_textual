"""Reconcile physical positions against returned fields before a release."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import re

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
import pipelines

from . import layouts
from .db import (AuditEvent, Batch, ExtractionRun, FieldCandidate, FormDecision, FormRun,
                 Page, ReviewDecision, ReviewLease,
                 SessionLocal, write_tx)
from .frontend import render
from .row_grid import MEASURED
from .schema import schema_for
from .sheet import addable, page_fields
from .services import FINAL_STATUSES, batch_ready, record_audit, review_run_id_for, verified_scan

router = APIRouter()


def manifest(batch):
    return {str(p.id): {"sha256": p.sha256, "number": p.page_number, "kind": p.kind}
            for p in batch.pages}


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def parse_lines(value, maximum):
    result = set()
    if len(value) > 600:
        raise ValueError("Line list is too long.")
    for token in value.split(",") if value.strip() else []:
        match = re.fullmatch(r"([0-9]{1,3})(?:\s*-\s*([0-9]{1,3}))?", token.strip())
        if not match:
            raise ValueError("Enter line numbers or ranges, for example 1-10, 12, 15-20.")
        start, end = int(match[1]), int(match[2] or match[1])
        if not 1 <= start <= end <= maximum:
            raise ValueError(f"Use increasing ranges between 1 and {maximum}.")
        for n in range(start, end+1):
            if n in result:
                raise ValueError(f"Line {n} occurs more than once.")
            result.add(n)
    return result


def _lines(s, page, run, observed):
    revision = layouts.review_layout(s, page, run)
    maximum = schema_for(page.batch).expected_lines
    if revision:
        labels = [r["label"].strip() for r in revision.layout["rows"]]
        if all(re.fullmatch(r"[0-9]{1,3}", x) and 1 <= int(x) <= maximum for x in labels):
            numbers = [int(x) for x in labels]
            if numbers == sorted(set(numbers)):
                return set(numbers), "Saved layout v" + str(revision.version)
        return set(), "Ambiguous labels in layout. Check each position manually."
    grid = MEASURED.get(page.batch.census_year)
    if not grid:
        return set(), "Unknown layout. Count the positions on the scan."
    first = 51 if grid[0] == 50 and observed and min(observed) > 50 else 1
    return set(range(first, first + grid[0])), "Estimated from schedule. Verify both ends."


def _scope(page, run):
    return _digest([run.id, page.id, page.sha256, page.page_number, page_fields(run, page),
                    run.config.get("review_layouts", {}).get(str(page.id))])


def companion(s, run):
    """Comparisons are scoped to one submission and one pipeline."""
    group = run.config.get("comparison_group")
    if not run.config.get("expects_comparison") or not group:
        return None
    method, base = pipelines.split(run.model)
    peers = s.scalars(select(ExtractionRun).where(ExtractionRun.batch_id == run.batch_id,
                                                  ExtractionRun.id != run.id))
    eligible = [p for p in peers if p.config.get("comparison_group") == group
                and pipelines.split(p.model)[0] == method
                and pipelines.split(p.model)[1].split("/")[-1] != base.split("/")[-1]
                and all(p.config.get(k) == run.config.get(k)
                        for k in ("manifest", "page_schemas", "review_layouts"))]
    return eligible[0] if len(eligible) == 1 else None


def _target(run, page):
    return f"run:{run.id}/page:{page.id}"


def _latest(s, run):
    events = s.scalars(select(AuditEvent).where(
        AuditEvent.action == "coverage_checked", AuditEvent.target.like(f"run:{run.id}/page:%")
    ).order_by(AuditEvent.id))
    return {event.target: event for event in events}


def _proposals(s, page, run):
    """Only uniquely aligned human entries on the frozen revision can be promoted."""
    revision = layouts.review_layout(s, page, run)
    if not revision:
        return [], 0
    layout = revision.layout
    form = s.scalar(select(FormRun).where(FormRun.source_id == revision.source_id,
                                         FormRun.version == revision.version))
    entries = {k: (v, 0) for k, v in layout["cells"].items()}
    if form:
        for d in s.scalars(select(FormDecision).where(FormDecision.run_id == form.id)
                           .order_by(FormDecision.version)):
            entries[d.cell] = (d.value, d.version)
    if not entries:
        return [], 0
    labels = {r["id"]: r["label"].strip() for r in layout["rows"]}
    names = {c["id"]: c["field"].strip() for c in layout["columns"]}
    label_counts, name_counts = Counter(labels.values()), Counter(names.values())
    candidates = defaultdict(list)
    from .workspace import _canonical_value
    for c in s.scalars(select(FieldCandidate).where(FieldCandidate.page_id == page.id,
                                                    FieldCandidate.run_id == run.id)):
        candidates[str(c.line_number), c.field_name].append(c)
    proposals = []
    unmatched = 0
    for key, (value, version) in sorted(entries.items()):
        row, col = key.split(":")
        line, field = labels[row], names[col]
        matches = candidates[line, field]
        if not field or label_counts[line] != 1 or name_counts[field] != 1 or len(matches) != 1:
            unmatched += 1
            continue
        c, = matches
        tag = f"Layout {revision.source_id} v{revision.version}, cell {key}, decision {version}"
        current = _canonical_value(c)
        if c.status in FINAL_STATUSES | {"auto_accepted"}:
            same = c.status == "unreadable" if value is None else (
                c.status != "unreadable" and (current or "") == value)
            if same or any(d.rationale == tag + " · keep" and d.based_on_version == c.version - 1
                           for d in c.decisions):
                continue
        proposals.append({"id": c.id, "line": c.line_number, "field": field, "value": value,
                          "current": current, "status": c.status, "tag": tag,
                          "token": _digest([tag, c.id, c.version, value, run.id])})
    return proposals, unmatched


def _check_page(s, page, run, rows, event):
    fields = page_fields(run, page)
    observed = {r.line_number for r in rows}
    expected, basis = _lines(s, page, run, observed)
    scope = _scope(page, run)
    approved = event.after if event and event.after["scope"] == scope else None
    excluded = set()
    if approved:
        expected, excluded = set(approved["lines"]), set(approved["excluded"])
    counts = Counter((r.line_number, r.field_name) for r in rows)
    required = {(line, f) for line in expected - excluded for f in fields}
    missing = required - counts.keys()
    duplicates = sum(v-1 for v in counts.values())
    # Columns a reviewer filled in beyond the reader's list are welcome, on lines that belong.
    welcome = addable(run, page) - set(fields)
    extra = {(line, f) for line, f in counts.keys() - required if line not in expected - excluded or f not in welcome}
    pending = sum(r.status not in FINAL_STATUSES | {"auto_accepted"} or
                  (r.status in FINAL_STATUSES and r.latest_action != r.status) for r in rows)
    issues = []
    proposals, unmatched = _proposals(s, page, run)
    if proposals:
        issues.append(f"{len(proposals)} saved form readings need a decision.")
    if not approved:
        issues.append("Check line numbers against the scan.")
    if duplicates:
        issues.append(f"{duplicates} duplicate cells. Check the extraction.")
    if extra:
        issues.append(f"{len(extra)} unexpected cells. Check the range and mappings.")
    if missing:
        issues.append(f"{len(missing)} missing cells.")
    if pending:
        issues.append(f"{pending} fields still need review.")
    return {"page_id": page.id, "number": page.page_number, "scope": scope,
            "proposals": proposals, "unmatched": unmatched,
            "check_id": event.id if event else 0, "basis": basis, "expected": sorted(expected),
            "observed": sorted(observed), "excluded": sorted(excluded), "approved": bool(approved),
            "checked_by": event.actor_id if approved else None,
            "reason": approved["reason"] if approved else "", "issues": issues,
            "missing_lines": sorted(expected - excluded - observed), "extra_lines": sorted(observed - (expected - excluded)),
            "partial": sorted({n for n, _ in missing} & observed),
            "missing_count": len(missing), "pending": pending, "fields": fields}


def _added(pages, rows):
    """Columns reviewers filled in where the reader was not asked for them, and on how many lines."""
    asked = {p["page_id"]: set(p["fields"]) for p in pages}
    filled = defaultdict(set)
    for r in rows:
        if r.field_name not in asked.get(r.page_id, {r.field_name}):
            filled[r.field_name].add((r.page_id, r.line_number))
    return [{"field": name, "filled": len(cells),
             "lines": sum(len(set(p["expected"]) - set(p["excluded"])) for p in pages if name not in p["fields"])}
            for name, cells in filled.items()]


def report(s, batch, *, verify=False):
    run_id = review_run_id_for(s, batch.id)
    run = s.get(ExtractionRun, run_id) if run_id else None
    blockers = []
    ready, reason = batch_ready(batch)
    if not ready:
        blockers.append(reason)
    if not run or run.batch_id != batch.id:
        return {"run_id": None, "pages": [], "blockers": blockers + ["No review run is available."],
                "signature": "", "editable": False, "added": []}
    if run.status != "completed":
        blockers.append("Finish extraction before checking coverage.")
    if batch.manifest_unlocked:
        blockers.append("Lock the page order again before approval.")
    scans = manifest(batch)
    if run.config.get("manifest", scans) != scans:
        blockers.append("Page assignments changed. Restore the original manifest or start a new run.")
    second = defaultdict(dict)
    peer = companion(s, run)
    if run.config.get("expects_comparison"):
        if not peer or peer.status != "completed":
            blockers.append("Finish the requested second reading before approval.")
        else:
            for pid, line, field, value in s.execute(select(
                    FieldCandidate.page_id, FieldCandidate.line_number, FieldCandidate.field_name,
                    FieldCandidate.normalized_value).where(FieldCandidate.run_id == peer.id)):
                if (line, field) in second[pid]:
                    blockers.append("Duplicate reading in the second extraction.")
                second[pid][line, field] = value
    by_page = defaultdict(list)
    latest = (select(ReviewDecision.action).where(ReviewDecision.candidate_id == FieldCandidate.id)
              .order_by(ReviewDecision.based_on_version.desc(), ReviewDecision.id.desc()).limit(1).scalar_subquery())
    rows = s.execute(select(FieldCandidate.page_id, FieldCandidate.line_number, FieldCandidate.field_name,
                            FieldCandidate.status, FieldCandidate.version, FieldCandidate.normalized_value,
                            FieldCandidate.source_pass, latest.label("latest_action"))
                     .where(FieldCandidate.run_id == run.id).order_by(FieldCandidate.id)).all()
    for row in rows:
        by_page[row.page_id].append(row)
    events = _latest(s, run)
    pages = []
    for page in sorted(batch.pages, key=lambda p: (p.page_number or 0, p.id)):
        if verify:
            try:
                verified_scan(page)
            except (OSError, ValueError):
                blockers.append(f"Original scan {page.id} failed verification.")
        if page.kind != "census":
            continue
        readings = by_page.pop(page.id, [])
        checked = _check_page(s, page, run, readings, events.get(_target(run, page)))
        if peer and peer.status == "completed":
            values = second.pop(page.id, {})
            first = {(r.line_number, r.field_name): r.normalized_value for r in readings
                     if r.source_pass != "missing"}
            checked["comparison"] = {
                "only_first": sorted({n for n, _ in first.keys() - values.keys()}),
                "only_second": sorted({n for n, _ in values.keys() - first.keys()}),
                "disagreements": sorted({k[0] for k in first.keys() & values.keys()
                                         if first[k] != values[k]}),
            }
            event = events.get(_target(run, page))
            if any(checked["comparison"].values()) and (not event or event.after.get("peer_id") != peer.id):
                checked["issues"].append("Check differences against the scan after both readings finish.")
        pages.append(checked)
    if by_page or second:
        blockers.append("Some readings no longer belong to a page to read in this batch.")
    editable = not blockers
    remaining = sum(bool(p["issues"]) for p in pages)
    if remaining:
        blockers.append("1 page needs attention." if remaining == 1 else f"{remaining} pages need attention.")
    if not rows:
        blockers.append("No records to release.")
    signature = _digest([scans, run.id, peer.id if peer else None, pages, [list(r) for r in rows]])
    return {"run_id": run_id, "pages": pages, "blockers": blockers, "editable": editable,
            "signature": signature, "added": _added(pages, rows), "manifest": scans, "model": run.model,
            "peer_id": peer.id if peer else None,
            "prompt_version": run.prompt_version, "layouts": run.config.get("review_layouts", {})}


@router.get("/batches/{batch_id}/coverage")
def view(request: Request, batch_id: int):
    with SessionLocal() as s:
        batch = s.get(Batch, batch_id)
        if not batch:
            raise HTTPException(404, "Batch not found.")
        return render(request, "coverage", {"batch": batch, "report": report(s, batch)})


@router.post("/batches/{batch_id}/coverage/{page_id}/reading")
def promote(request: Request, batch_id: int, page_id: int, token: str = Form(...),
            choice: str = Form(...)):
    from .workspace import _apply_decision, clock
    with SessionLocal() as s, write_tx(s):
        page = s.get(Page, page_id)
        if not page or page.batch_id != batch_id or page.kind != "census":
            raise HTTPException(404, "Unknown page.")
        run_id = review_run_id_for(s, batch_id)
        run = s.get(ExtractionRun, run_id) if run_id else None
        if (not run or run.batch_id != batch_id or run.status != "completed"
                or page.batch.manifest_unlocked or not batch_ready(page.batch)[0]
                or run.config.get("manifest", manifest(page.batch)) != manifest(page.batch)):
            raise HTTPException(409, "Review source is not ready.")
        try:
            verified_scan(page)
        except (OSError, ValueError):
            raise HTTPException(409, "Cannot verify the original scan.") from None
        entry = next((p for p in _proposals(s, page, run)[0] if p["token"] == token), None)
        if not entry:
            raise HTTPException(409, "The saved reading changed. Reopen row checks.")
        candidate = s.get(FieldCandidate, entry["id"])
        lease = s.get(ReviewLease, (run.id, page.id, entry["line"]))
        now = clock()
        if lease and lease.expires_at > now:
            raise HTTPException(409, "This row is open for review. Finish that review first.")
        if choice == "use":
            value = entry["value"]
            action = "unreadable" if value is None else "corrected"
        elif choice == "keep" and candidate.status in FINAL_STATUSES | {"auto_accepted"}:
            value = entry["current"]
            action = "unreadable" if candidate.status == "unreadable" else "confirmed"
        else:
            raise HTTPException(422, "Choose the saved reading or finish the review first.")
        page.batch.review_run_id = run.id
        _apply_decision(s, candidate, reviewer=request.state.user.email, action=action, value=value,
                        rationale=entry["tag"] + " · " + choice, based_on_version=candidate.version,
                        submission_id=None, now=now)
        record_audit(s, actor=request.state.user, action="form_reconciled", target=_target(run, page),
                     after={"candidate": candidate.id, "choice": choice, "source": entry["tag"]})
        return RedirectResponse(f"/batches/{batch_id}/coverage#page-{page_id}", status_code=303)


@router.post("/batches/{batch_id}/coverage/{page_id}")
def check(request: Request, batch_id: int, page_id: int, run_id: int = Form(...),
          scope: str = Form(...), check_id: int = Form(...), lines: str = Form(...),
          excluded: str = Form(""), reason: str = Form(""), checked: bool = Form(False)):
    with SessionLocal() as s, write_tx(s):
        batch = s.get(Batch, batch_id)
        page = s.get(Page, page_id)
        run = s.get(ExtractionRun, run_id)
        if (not batch or not page or page.batch_id != batch_id or page.kind != "census"
                or not run or run.batch_id != batch_id):
            raise HTTPException(404, "Unknown page or run.")
        if (run.status != "completed" or review_run_id_for(s, batch_id) != run_id
                or scope != _scope(page, run) or batch.manifest_unlocked or not batch_ready(batch)[0]
                or run.config.get("manifest", manifest(batch)) != manifest(batch)):
            raise HTTPException(409, "The run or page changed. Reopen row checks.")
        event = _latest(s, run).get(_target(run, page))
        peer = companion(s, run)
        if run.config.get("expects_comparison") and (not peer or peer.status != "completed"):
            raise HTTPException(409, "Finish both readings before checking this page.")
        if check_id != (event.id if event else 0):
            raise HTTPException(409, "Another reviewer changed this check. Reload first.")
        try:
            verified_scan(page)
        except (OSError, ValueError):
            raise HTTPException(409, "Cannot verify the original scan.") from None
        maximum = schema_for(batch).expected_lines
        try:
            expected, skipped = parse_lines(lines, maximum), parse_lines(excluded, maximum)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        if not checked or not expected or not skipped <= expected:
            raise HTTPException(422, "Check the original and include every position, even excluded ones.")
        existing = set(s.execute(select(FieldCandidate.line_number, FieldCandidate.field_name).where(
            FieldCandidate.run_id == run.id, FieldCandidate.page_id == page.id)).tuples())
        observed = {line for line, _ in existing}
        suggested, _ = _lines(s, page, run, observed)
        if ((skipped or expected != suggested) and not reason.strip()) or len(reason) > 500:
            raise HTTPException(422, "Explain exclusions or a changed range in up to 500 characters.")
        if not observed <= expected - skipped:
            raise HTTPException(422, "A returned record cannot be hidden. Include it and check the reading.")
        required = {(n, field) for n in expected - skipped for field in page_fields(run, page)}
        for n, field in sorted(required - existing):
            s.add(FieldCandidate(run_id=run.id, page_id=page.id, line_number=n, field_name=field,
                                 source_pass="missing", model_confidence="unknown", row_legibility="unknown",
                                 reasons=["Missing reading. Transcribe from the original or mark blank."],
                                 priority=0, status="review_required"))
        batch.review_run_id = run.id
        record_audit(s, actor=request.state.user, action="coverage_checked", target=_target(run, page),
                     before=event.after if event else None,
                     after={"scope": scope, "lines": sorted(expected), "excluded": sorted(skipped),
                            "peer_id": peer.id if peer else None,
                            "reason": reason.strip(), "added": len(required - existing)})
        return RedirectResponse(f"/batches/{batch_id}/coverage#page-{page_id}", status_code=303)
