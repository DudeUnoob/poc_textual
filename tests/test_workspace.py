"""Shared review workspace: claims, leases, versioned saves, reopen, pinning, membership."""
from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 3, 12, 0, 0)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKBENCH_DATA_DIR", str(tmp_path / "workbench"))
    from workbench import workspace
    from workbench.db import init_db
    init_db()
    clock = FakeClock()
    monkeypatch.setattr(workspace, "clock", clock)
    return workspace, clock


def _session():
    from workbench.db import SessionLocal
    return SessionLocal()


def _call(fn, **kwargs):
    with _session() as session:
        return fn(session, **kwargs)


def _user(role: str = "reviewer"):
    from workbench.db import User
    with _session() as session:
        user = User(email=f"r-{uuid.uuid4().hex[:8]}@example.edu", password_hash="x", role=role)
        session.add(user)
        session.commit()
        return user


def _batch(rows: int = 3, fields=("Surname", "Given Name"), run_status: str = "completed", config=None):
    """A one-page batch whose run has ``rows`` lines, each with ``fields`` waiting for review."""
    from workbench.db import Batch, ExtractionRun, FieldCandidate, Page
    with _session() as session:
        batch = Batch(name="WS", county="Bastrop", state="Texas", census_year=1950, enumeration_district="11-2A")
        session.add(batch)
        session.flush()
        page = Page(batch_id=batch.id, original_filename="p.jpg", stored_path="/tmp/p.jpg",
                    sha256=uuid.uuid4().hex, page_number=1, metadata_confirmed=True)
        run = ExtractionRun(batch_id=batch.id, model="test", status=run_status, config=config or {})
        session.add_all([page, run])
        session.flush()
        for line in range(1, rows + 1):
            for name in fields:
                session.add(FieldCandidate(run_id=run.id, page_id=page.id, line_number=line, field_name=name,
                                           raw_value=f"{name}-{line}", normalized_value=f"{name}-{line}",
                                           model_confidence="low", source_pass="t", row_legibility="partial"))
        session.commit()
        return batch.id, page.id, run.id


def _add_run(batch_id: int, page_id: int, *, status="completed", config=None, rows=1, value="New"):
    from workbench.db import ExtractionRun, FieldCandidate
    with _session() as session:
        run = ExtractionRun(batch_id=batch_id, model="test2", status=status, config=config or {})
        session.add(run)
        session.flush()
        for line in range(1, rows + 1):
            session.add(FieldCandidate(run_id=run.id, page_id=page_id, line_number=line, field_name="Surname",
                                       raw_value=value, normalized_value=value, model_confidence="low",
                                       source_pass="t", row_legibility="partial"))
        session.commit()
        return run.id


def _form(ws, claim, *, values=None, resolutions=None, tab=None, submission_id=None, versions=None, choice=None):
    workspace = ws[0]
    fields = [workspace.FieldSubmission(
        candidate_id=f.candidate_id,
        expected_version=(versions or {}).get(f.field_name, f.version),
        resolution=(resolutions or {}).get(f.field_name, "value"),
        value=(values or {}).get(f.field_name)) for f in claim.fields]
    key = claim.lease_key
    return workspace.RowSubmission(run_id=key.run_id, page_id=key.page_id, line_number=key.line_number,
                                   tab_id=tab or claim.tab_id, submission_id=submission_id or claim.submission_id,
                                   fields=fields, token=claim.token, conflict_choice=choice)


def _decisions(page_id: int, line: int | None = None):
    from workbench.db import FieldCandidate, ReviewDecision
    with _session() as session:
        query = (select(ReviewDecision).join(FieldCandidate)
                 .where(FieldCandidate.page_id == page_id).order_by(ReviewDecision.id))
        if line is not None:
            query = query.where(FieldCandidate.line_number == line)
        return session.scalars(query).all()


def _audit(action: str, target_prefix: str):
    from workbench.db import AuditEvent
    with _session() as session:
        return session.scalars(select(AuditEvent).where(AuditEvent.action == action,
                                                        AuditEvent.target.like(f"{target_prefix}%"))).all()


def _canonical(candidate_id: int):
    from sqlalchemy.orm import selectinload

    from workbench.db import FieldCandidate
    from workbench.workspace import _canonical_value
    with _session() as session:
        candidate = session.scalar(select(FieldCandidate).where(FieldCandidate.id == candidate_id)
                                   .options(selectinload(FieldCandidate.decisions)))
        return _canonical_value(candidate)


# --------------------------------------------------------------------------- claims

def test_two_reviewers_are_given_different_rows_and_the_batch_is_pinned(ws):
    workspace, _ = ws
    batch_id, page_id, run_id = _batch()
    alice, bob = _user(), _user()
    first = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")
    second = _call(workspace.claim_next_row, batch_id=batch_id, user=bob, tab_id="b1")
    assert isinstance(first, workspace.Claim) and isinstance(second, workspace.Claim)
    assert first.lease_key.line_number == 1 and second.lease_key.line_number == 2
    assert first.reopened is False and {f.field_name for f in first.fields} == {"Surname", "Given Name"}
    assert all(f.version == 0 and f.can_defer for f in first.fields)
    from workbench.db import Batch
    with _session() as session:
        assert session.get(Batch, batch_id).review_run_id == run_id
    # Opening a row never makes anyone a member (O11).
    assert _call(workspace.my_batches, user=bob) == []


def test_reserved_rows_still_count_as_left_and_all_reserved_is_reported(ws):
    workspace, clock = ws
    from workbench.services import review_row_count
    batch_id, page_id, _ = _batch(rows=1)
    alice, bob = _user(), _user()
    _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")
    with _session() as session:
        assert review_row_count(session, batch_id) == 1  # O5: leases don't hide rows from counts
    busy = _call(workspace.claim_next_row, batch_id=batch_id, user=bob, tab_id="b1")
    assert isinstance(busy, workspace.AllReserved)
    assert busy.rows_left == 1 and busy.reserved_by == [alice.email]
    snapshot = _call(workspace.batch_snapshot, batch_id=batch_id, since=None)
    assert snapshot["rows_left"] == 1 and snapshot["present"] == [alice.email]
    assert snapshot["reserved"] == [{"page": 1, "page_id": page_id, "line": 1, "by": alice.email}]
    # Alice goes idle: her lease lapses, presence drops and Bob gets the row.
    clock.advance(workspace.LEASE_SECONDS + 1)
    assert _call(workspace.batch_snapshot, batch_id=batch_id, since=None)["present"] == []
    claim = _call(workspace.claim_next_row, batch_id=batch_id, user=bob, tab_id="b1")
    assert isinstance(claim, workspace.Claim) and claim.lease_key.line_number == 1


def test_queue_empty_once_every_row_is_saved(ws):
    workspace, _ = ws
    batch_id, _, _ = _batch(rows=1)
    alice = _user()
    claim = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")
    assert isinstance(_call(workspace.save_row, form=_form(ws, claim), user=alice), workspace.Saved)
    assert isinstance(_call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1"),
                      workspace.QueueEmpty)


def test_prefer_continues_at_my_last_row_and_exclude_skips_one(ws):
    workspace, _ = ws
    batch_id, page_id, _ = _batch(rows=3)
    alice = _user()
    preferred = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1", prefer=(page_id, 3))
    assert preferred.lease_key.line_number == 3
    skipped = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a2", exclude=(page_id, 1))
    assert skipped.lease_key.line_number == 2


def test_renew_extends_revives_a_free_lapsed_lease_and_reports_a_lost_one(ws):
    workspace, clock = ws
    batch_id, _, _ = _batch(rows=1)
    alice, bob = _user(), _user()
    claim = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")
    clock.advance(60)
    renewed = _call(workspace.renew, lease_key=claim.lease_key, user=alice, tab_id="a1", token=claim.token)
    assert renewed == clock.now + timedelta(seconds=workspace.LEASE_SECONDS)
    clock.advance(workspace.LEASE_SECONDS + 10)  # lapsed, but nobody took it
    assert isinstance(_call(workspace.renew, lease_key=claim.lease_key, user=alice, tab_id="a1",
                            token=claim.token), datetime)
    clock.advance(workspace.LEASE_SECONDS + 10)
    taken = _call(workspace.claim_next_row, batch_id=batch_id, user=bob, tab_id="b1")
    assert isinstance(taken, workspace.Claim)
    lost = _call(workspace.renew, lease_key=claim.lease_key, user=alice, tab_id="a1", token=claim.token)
    assert lost == workspace.Lost(claim.lease_key, "taken", bob.email)
    # A wrong token never renews someone else's lease.
    assert isinstance(_call(workspace.renew, lease_key=taken.lease_key, user=bob, tab_id="b1", token="forged"),
                      workspace.Lost)


def test_claim_row_busy_same_person_other_tab_and_takeover(ws):
    workspace, _ = ws
    batch_id, page_id, _ = _batch(rows=2)
    alice, bob = _user(), _user()
    tab1 = _call(workspace.claim_row, batch_id=batch_id, page_id=page_id, line=1, user=alice, tab_id="t1")
    assert isinstance(tab1, workspace.Claim)
    held = _call(workspace.claim_row, batch_id=batch_id, page_id=page_id, line=1, user=bob, tab_id="b1")
    assert isinstance(held, workspace.Held) and held.holder_email == alice.email
    other_tab = _call(workspace.claim_row, batch_id=batch_id, page_id=page_id, line=1, user=alice, tab_id="t2")
    assert isinstance(other_tab, workspace.OwnOtherTab)
    tab2 = _call(workspace.claim_row, batch_id=batch_id, page_id=page_id, line=1, user=alice, tab_id="t2",
                 takeover=True)
    assert isinstance(tab2, workspace.Claim)
    # The old tab's save is refused as held (D11 + D4); the new tab saves.
    refused = _call(workspace.save_row, form=_form(ws, tab1, values={"Surname": "Old tab"}), user=alice)
    assert isinstance(refused, workspace.Held) and refused.holder_email == alice.email
    assert _decisions(page_id) == []
    assert isinstance(_call(workspace.save_row, form=_form(ws, tab2), user=alice), workspace.Saved)
    with pytest.raises(LookupError):
        _call(workspace.claim_row, batch_id=batch_id, page_id=page_id, line=99, user=alice, tab_id="t2")


def test_claim_waits_for_another_writer_then_succeeds(ws):
    """BEGIN IMMEDIATE + busy_timeout: a claim during a worker write waits instead of failing (O13)."""
    workspace, _ = ws
    from workbench.db import FieldCandidate
    batch_id, page_id, run_id = _batch(rows=1)
    alice = _user()
    worker = _session()
    worker.add(FieldCandidate(run_id=run_id, page_id=page_id, line_number=2, field_name="Surname",
                              normalized_value="Late", model_confidence="low", source_pass="t",
                              row_legibility="partial"))
    worker.flush()  # holds the write lock, like persist_extraction mid-page
    results = []
    thread = threading.Thread(target=lambda: results.append(
        _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")))
    thread.start()
    time.sleep(0.5)
    assert thread.is_alive() and results == []
    worker.commit()
    worker.close()
    thread.join(5)
    assert isinstance(results[0], workspace.Claim)


# --------------------------------------------------------------------------- save_row

def test_save_writes_versioned_decisions_releases_the_lease_and_counts_distinct_rows(ws):
    workspace, clock = ws
    batch_id, page_id, _ = _batch(rows=2)
    alice = _user()
    claim = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")
    saved = _call(workspace.save_row, form=_form(ws, claim, values={"Surname": "Louis"}), user=alice)
    assert saved == workspace.Saved(batch_id, f"/review/rows/next?batch_id={batch_id}", 2, False)
    decisions = {d.action: d for d in _decisions(page_id, 1)}
    assert decisions["corrected"].value == "Louis" and decisions["corrected"].previous_value == "Surname-1"
    assert decisions["confirmed"].value == "Given Name-1"
    assert {d.based_on_version for d in decisions.values()} == {0}
    assert {d.submission_id for d in decisions.values()} == {claim.submission_id}
    assert {d.reviewer for d in decisions.values()} == {alice.email}
    snapshot = _call(workspace.batch_snapshot, batch_id=batch_id, since=clock.now - timedelta(seconds=1))
    assert snapshot["reserved"] == [] and snapshot["rows_done"] == 1 and snapshot["rows_left"] == 1
    assert snapshot["recent_saves"] == [{"page": 1, "page_id": page_id, "line": 1, "by": alice.email,
                                         "at": clock.now.isoformat()}]
    mine = _call(workspace.my_batches, user=alice)
    assert [b.batch_id for b in mine] == [batch_id]
    assert mine[0].my_rows_reviewed == 1 and (mine[0].last_page_id, mine[0].last_line) == (page_id, 1)


def test_replayed_submission_writes_nothing_and_returns_the_same_result(ws):
    workspace, _ = ws
    batch_id, page_id, _ = _batch(rows=2)
    alice = _user()
    claim = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")
    form = _form(ws, claim, resolutions={"Surname": "deferred"})
    first = _call(workspace.save_row, form=form, user=alice)
    again = _call(workspace.save_row, form=form, user=alice)
    assert isinstance(first, workspace.Saved) and first.deferred
    assert again == workspace.Replayed(batch_id, first.next_url)
    assert "skip_page_id" in first.next_url
    assert len(_decisions(page_id)) == 2


def test_save_after_a_run_switch_is_refused_as_moved(ws):
    workspace, _ = ws
    from workbench.db import Batch
    batch_id, page_id, run_id = _batch(rows=1)
    alice = _user()
    claim = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")
    new_run = _add_run(batch_id, page_id)
    with _session() as session:
        session.get(Batch, batch_id).review_run_id = new_run
        session.commit()
    moved = _call(workspace.save_row, form=_form(ws, claim), user=alice)
    assert moved == workspace.Moved(batch_id, run_id, new_run)
    assert _decisions(page_id) == []


def test_save_while_someone_else_holds_the_row_is_refused(ws):
    workspace, clock = ws
    batch_id, page_id, _ = _batch(rows=1)
    alice, bob = _user(), _user()
    alice_claim = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")
    clock.advance(workspace.LEASE_SECONDS + 1)
    bob_claim = _call(workspace.claim_next_row, batch_id=batch_id, user=bob, tab_id="b1")
    assert bob_claim.lease_key == alice_claim.lease_key
    held = _call(workspace.save_row, form=_form(ws, alice_claim, values={"Surname": "Alice"}), user=alice)
    assert isinstance(held, workspace.Held) and held.holder_email == bob.email
    assert _decisions(page_id) == []
    assert isinstance(_call(workspace.save_row, form=_form(ws, bob_claim), user=bob), workspace.Saved)


def test_unchanged_row_saves_after_my_lease_lapsed(ws):
    workspace, clock = ws
    batch_id, page_id, _ = _batch(rows=1)
    alice = _user()
    claim = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")
    clock.advance(10 * workspace.LEASE_SECONDS)
    assert isinstance(_call(workspace.save_row, form=_form(ws, claim), user=alice), workspace.Saved)


def test_stale_save_shows_mine_vs_theirs_then_keep_mine_saves_on_the_new_version(ws):
    workspace, clock = ws
    batch_id, page_id, _ = _batch(rows=1)
    alice, bob = _user(), _user()
    alice_claim = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")
    clock.advance(workspace.LEASE_SECONDS + 1)
    bob_claim = _call(workspace.claim_next_row, batch_id=batch_id, user=bob, tab_id="b1")
    _call(workspace.save_row, form=_form(ws, bob_claim, values={"Surname": "Bob"}), user=bob)

    conflict = _call(workspace.save_row, form=_form(ws, alice_claim, values={"Surname": "Alice"}), user=alice)
    assert isinstance(conflict, workspace.Conflict)
    surname = next(f for f in conflict.fields if f.field_name == "Surname")
    assert (surname.mine_value, surname.theirs_value, surname.theirs_by) == ("Alice", "Bob", bob.email)
    assert (surname.expected_version, surname.current_version) == (0, 1)
    assert len(_decisions(page_id)) == 2  # only Bob's
    target = f"row:{alice_claim.lease_key.run_id}/{page_id}/1"
    assert len(_audit("conflict_shown", target)) == 1

    versions = {f.field_name: f.current_version for f in conflict.fields}
    keep_mine = _form(ws, alice_claim, values={"Surname": "Alice"}, versions=versions,
                      submission_id=workspace.new_submission_id(), choice="keep_mine")
    assert isinstance(_call(workspace.save_row, form=keep_mine, user=alice), workspace.Saved)
    mine = [d for d in _decisions(page_id) if d.reviewer == alice.email]
    assert {d.based_on_version for d in mine} == {1}
    assert next(d for d in mine if d.value == "Alice").previous_value == "Bob"
    assert _canonical(surname.candidate_id) == "Alice"
    assert len(_audit("conflict_keep_mine", target)) == 1


def test_keep_theirs_writes_only_an_audit_row(ws):
    workspace, clock = ws
    batch_id, page_id, _ = _batch(rows=1)
    alice, bob = _user(), _user()
    alice_claim = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")
    clock.advance(workspace.LEASE_SECONDS + 1)
    bob_claim = _call(workspace.claim_next_row, batch_id=batch_id, user=bob, tab_id="b1")
    _call(workspace.save_row, form=_form(ws, bob_claim, values={"Surname": "Bob"}), user=bob)
    conflict = _call(workspace.save_row, form=_form(ws, alice_claim, values={"Surname": "Alice"}), user=alice)
    versions = {f.field_name: f.current_version for f in conflict.fields}
    result = _call(workspace.save_row, user=alice, form=_form(
        ws, alice_claim, versions=versions, submission_id=workspace.new_submission_id(), choice="keep_theirs"))
    assert isinstance(result, workspace.Saved) and result.decisions_written == 0
    assert all(d.reviewer == bob.email for d in _decisions(page_id))
    assert len(_audit("conflict_keep_theirs", f"row:{alice_claim.lease_key.run_id}/{page_id}/1")) == 1


def test_a_writer_slipping_in_before_flush_becomes_a_conflict(ws, monkeypatch):
    workspace, _ = ws
    batch_id, page_id, _ = _batch(rows=1)
    alice = _user()
    claim = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")
    original = workspace._load_submitted
    calls = []

    def load_then_bump(s, form, key):
        candidates = original(s, form, key)
        if not calls:  # simulate another process committing between check and flush
            ids = ",".join(str(i) for i in candidates)
            s.connection().exec_driver_sql(f"UPDATE field_candidates SET version = version + 1 WHERE id IN ({ids})")
        calls.append(1)
        return candidates

    monkeypatch.setattr(workspace, "_load_submitted", load_then_bump)
    result = _call(workspace.save_row, form=_form(ws, claim), user=alice)
    assert isinstance(result, workspace.Conflict)
    assert _decisions(page_id) == []


def test_invalid_rows_and_fields_are_rejected(ws):
    workspace, _ = ws
    batch_id, page_id, _ = _batch(rows=2)
    alice = _user()
    claim = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")
    other = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a2")
    mixed = _form(ws, claim)
    mixed = workspace.RowSubmission(**{**mixed.__dict__, "fields": [*mixed.fields, _form(ws, other).fields[0]]})
    with pytest.raises(ValueError):
        _call(workspace.save_row, form=mixed, user=alice)
    with pytest.raises(ValueError):
        _call(workspace.save_row, form=_form(ws, claim, resolutions={"Surname": "bogus"}), user=alice)
    assert _decisions(page_id) == []


# --------------------------------------------------------------------------- reopen and values

def test_reopened_row_shows_the_correction_and_saving_untouched_keeps_it(ws):
    workspace, _ = ws
    batch_id, page_id, _ = _batch(rows=1)
    alice, bob = _user(), _user()
    claim = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")
    _call(workspace.save_row, form=_form(ws, claim, values={"Surname": "Louis"}), user=alice)

    reopened = _call(workspace.claim_row, batch_id=batch_id, page_id=page_id, line=1, user=bob, tab_id="b1")
    assert isinstance(reopened, workspace.Claim) and reopened.reopened
    surname = next(f for f in reopened.fields if f.field_name == "Surname")
    assert (surname.value, surname.ai_value, surname.version, surname.can_defer) == ("Louis", "Surname-1", 1, False)
    with pytest.raises(ValueError, match="reopened"):
        _call(workspace.save_row, form=_form(ws, reopened, resolutions={"Surname": "deferred"}), user=bob)
    assert isinstance(_call(workspace.save_row, form=_form(ws, reopened), user=bob), workspace.Saved)
    latest = [d for d in _decisions(page_id) if d.reviewer == bob.email]
    assert {d.action for d in latest} == {"confirmed"}
    assert next(d for d in latest if d.candidate_id == surname.candidate_id).value == "Louis"
    assert _canonical(surname.candidate_id) == "Louis"
    assert _call(workspace.my_batches, user=bob)[0].my_rows_reviewed == 1


def test_changed_by_marks_my_fields_someone_else_later_changed(ws):
    workspace, _ = ws
    batch_id, page_id, _ = _batch(rows=1)
    alice, bob = _user(), _user()
    claim = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")
    _call(workspace.save_row, form=_form(ws, claim, values={"Surname": "Louis"}), user=alice)

    # Bob reopens and confirms Alice's values unchanged: not a change.
    reopened = _call(workspace.claim_row, batch_id=batch_id, page_id=page_id, line=1, user=bob, tab_id="b1")
    _call(workspace.save_row, form=_form(ws, reopened), user=bob)
    assert _call(workspace.my_batches, user=alice)[0].changed_fields == 0

    # Bob reopens again and corrects the surname: Alice sees one changed field by Bob; Bob sees none.
    reopened = _call(workspace.claim_row, batch_id=batch_id, page_id=page_id, line=1, user=bob, tab_id="b2")
    _call(workspace.save_row, form=_form(ws, reopened, values={"Surname": "Lewis"}), user=bob)
    mine = _call(workspace.my_batches, user=alice)[0]
    assert (mine.changed_fields, mine.changed_by) == (1, [bob.email])
    assert _call(workspace.my_batches, user=bob)[0].changed_fields == 0
    snapshot = _call(workspace.dashboard_snapshot, user=alice)
    assert next(b for b in snapshot["batches"] if b["batch_id"] == batch_id)["changed_fields"] == 1

    # Alice puts her value back: the newest value is hers again, so no marker.
    reopened = _call(workspace.claim_row, batch_id=batch_id, page_id=page_id, line=1, user=alice, tab_id="a2")
    _call(workspace.save_row, form=_form(ws, reopened, values={"Surname": "Louis"}), user=alice)
    assert _call(workspace.my_batches, user=alice)[0].changed_fields == 0


def test_canonical_value_follows_version_not_clock(ws):
    from workbench.db import FieldCandidate, ReviewDecision
    batch_id, page_id, run_id = _batch(rows=1, fields=("Surname",))
    with _session() as session:
        candidate = session.scalar(select(FieldCandidate).where(FieldCandidate.page_id == page_id))
        session.add_all([
            ReviewDecision(candidate_id=candidate.id, reviewer="a", action="corrected", value="First",
                           based_on_version=0, created_at=datetime(2026, 12, 3, 12, 0, 5)),
            ReviewDecision(candidate_id=candidate.id, reviewer="b", action="corrected", value="Second",
                           based_on_version=1, created_at=datetime(2026, 12, 3, 12, 0, 1)),
        ])
        session.commit()
        candidate_id = candidate.id
    assert _canonical(candidate_id) == "Second"


# --------------------------------------------------------------------------- pinning

def test_claim_pins_a_running_run_and_a_newer_run_only_offers_a_switch(ws):
    workspace, _ = ws
    from workbench.services import create_export
    batch_id, page_id, run_id = _batch(rows=2, run_status="running")
    alice = _user()
    claim = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")
    assert claim.lease_key.run_id == run_id
    newer = _add_run(batch_id, page_id, rows=2)
    snapshot = _call(workspace.batch_snapshot, batch_id=batch_id, since=None)
    assert (snapshot["review_run_id"], snapshot["newer_run_id"]) == (run_id, newer)
    nxt = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a2")
    assert nxt.lease_key.run_id == run_id
    assert isinstance(_call(workspace.save_row, form=_form(ws, claim, values={"Surname": "Kept"}), user=alice),
                      workspace.Saved)
    from workbench.db import Batch
    with _session() as session:
        export = create_export(session, session.get(Batch, batch_id))
        assert export.summary["extraction_run_id"] == run_id


def test_failed_run_is_pinned_and_reviewable(ws):
    workspace, _ = ws
    batch_id, _, run_id = _batch(rows=1, run_status="failed")
    alice = _user()
    claim = _call(workspace.claim_next_row, batch_id=batch_id, user=alice, tab_id="a1")
    assert claim.lease_key.run_id == run_id
    assert isinstance(_call(workspace.save_row, form=_form(ws, claim), user=alice), workspace.Saved)


def test_pinning_skips_comparison_only_runs(ws):
    workspace, _ = ws
    batch_id, page_id, run_id = _batch(rows=1, config={"comparison_only": False})
    _add_run(batch_id, page_id, config={"comparison_only": True}, value="Comparison")
    claim = _call(workspace.claim_next_row, batch_id=batch_id, user=_user(), tab_id="a1")
    assert claim.lease_key.run_id == run_id


# --------------------------------------------------------------------------- membership and dashboard

def test_dashboard_lists_uploads_and_reviewed_batches_as_mine(ws):
    workspace, _ = ws
    from workbench.db import Batch
    uploaded_id, _, _ = _batch(rows=1)
    reviewed_id, _, _ = _batch(rows=1)
    opened_id, _, _ = _batch(rows=1)
    alice, bob = _user(), _user()
    with _session() as session:
        workspace.record_upload(session, batch=session.get(Batch, uploaded_id), user=alice)
        session.commit()
    claim = _call(workspace.claim_next_row, batch_id=reviewed_id, user=alice, tab_id="a1")
    _call(workspace.save_row, form=_form(ws, claim), user=alice)
    _call(workspace.claim_next_row, batch_id=opened_id, user=alice, tab_id="a2")
    _call(workspace.claim_next_row, batch_id=uploaded_id, user=bob, tab_id="b1")

    mine = {b.batch_id: b for b in _call(workspace.my_batches, user=alice)}
    assert set(mine) == {uploaded_id, reviewed_id}
    assert mine[uploaded_id].uploaded_by_me and mine[uploaded_id].my_rows_reviewed == 0
    assert mine[reviewed_id].status == "reviewed" and mine[reviewed_id].rows_left == 0

    dashboard = _call(workspace.dashboard_snapshot, user=alice)
    assert {uploaded_id, reviewed_id} <= set(dashboard["mine"]) and opened_id not in dashboard["mine"]
    cards = {card["batch_id"]: card for card in dashboard["batches"]}
    assert cards[uploaded_id]["uploader_email"] == alice.email
    assert cards[uploaded_id]["present"] == [bob.email] and cards[uploaded_id]["status"] == "in_review"
    assert cards[opened_id]["rows_left"] == 1
    bob_view = _call(workspace.dashboard_snapshot, user=bob)
    assert next(c for c in bob_view["batches"] if c["batch_id"] == uploaded_id)["uploaded_by_me"] is False


# --------------------------------------------------------------------------- manifest lock (D12.1)

def test_manifest_locks_once_review_starts_and_admin_unlock_is_audited(ws):
    workspace, _ = ws
    from workbench.db import Page
    from workbench.services import ManifestLocked, lock_manifest, unlock_manifest, update_page_manifest
    batch_id, page_id, _ = _batch(rows=1)
    reviewer, admin = _user(), _user(role="admin")
    with _session() as session:
        page = session.get(Page, page_id)
        update_page_manifest(page, 5, "census")  # not pinned yet: free to change
        session.commit()
    _call(workspace.claim_next_row, batch_id=batch_id, user=reviewer, tab_id="r1")
    with _session() as session:
        page = session.get(Page, page_id)
        with pytest.raises(ManifestLocked):
            update_page_manifest(page, 6, "census", session=session, actor=reviewer)
        with pytest.raises(ManifestLocked):
            update_page_manifest(page, None, "cover", session=session, actor=reviewer)
        update_page_manifest(page, 5, "census", session=session, actor=reviewer)  # re-confirming is fine
        with pytest.raises(PermissionError):
            unlock_manifest(session, page.batch, reviewer)
        unlock_manifest(session, page.batch, admin)
        update_page_manifest(page, 6, "census", session=session, actor=admin)
        lock_manifest(session, page.batch, admin)
        session.commit()
        with pytest.raises(ManifestLocked):
            update_page_manifest(page, 7, "census", session=session, actor=admin)
    assert len(_audit("manifest_unlocked", f"batch:{batch_id}")) == 1
    assert len(_audit("manifest_locked", f"batch:{batch_id}")) == 1
    changed = _audit("manifest_changed", f"page:{page_id}")
    assert len(changed) == 1 and changed[0].before["page_number"] == 5 and changed[0].after["page_number"] == 6


def test_audit_events_are_append_only(ws):
    from sqlalchemy.exc import DatabaseError

    from workbench.db import AuditEvent
    from workbench.services import record_audit
    with _session() as session:
        event = record_audit(session, actor=None, action="test_event", target="test:1")
        session.commit()
        with pytest.raises(DatabaseError):
            session.execute(AuditEvent.__table__.update().where(AuditEvent.id == event.id).values(action="x"))
        session.rollback()
        with pytest.raises(DatabaseError):
            session.execute(AuditEvent.__table__.delete().where(AuditEvent.id == event.id))
        session.rollback()
        assert session.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.id == event.id)) == 1
