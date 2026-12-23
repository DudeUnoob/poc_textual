from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from typing import Generator, Iterator

from sqlalchemy import (Boolean, DateTime, Float, ForeignKey, ForeignKeyConstraint, Index, Integer, JSON, LargeBinary, String, Text,
                        create_engine, event)
from sqlalchemy.engine import Engine
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

from .config import DATABASE_URL, ensure_directories


class Base(DeclarativeBase):
    pass


class IdentityCounter(Base):
    """A durable high-water mark independent of the lifetime of any draft."""
    __tablename__ = "identity_counter"
    key: Mapped[str] = mapped_column(primary_key=True)
    last_id: Mapped[int] = mapped_column(Integer)


def next_identity(context):
    # One atomic increment per inserted object, even for a multi-row flush.
    insert = pg_insert if context.connection.dialect.name == "postgresql" else sqlite_insert
    stmt = insert(IdentityCounter).values(key="workbench", last_id=1_000_000_001)
    return context.connection.scalar(stmt.on_conflict_do_update(
        index_elements=[IdentityCounter.key], set_={"last_id": IdentityCounter.last_id + 1}
    ).returning(IdentityCounter.last_id))


class Artifact(Base):
    __tablename__ = "artifacts"
    kind: Mapped[str] = mapped_column(primary_key=True)
    owner: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(unique=True)
    version: Mapped[str]
    sha256: Mapped[str]


class PendingRemoval(Base):
    """Committed with a deletion. Interrupted cleanup is retried on startup."""
    __tablename__ = "pending_removals"
    kind: Mapped[str] = mapped_column(primary_key=True)
    object_id: Mapped[int] = mapped_column(primary_key=True)


class Batch(Base):
    __tablename__ = "batches"
    id: Mapped[int] = mapped_column(primary_key=True, default=next_identity)
    name: Mapped[str] = mapped_column(String(200))
    county: Mapped[str] = mapped_column(String(120))
    state: Mapped[str] = mapped_column(String(80))
    # What the pages are, in the team's own words. census_year picks the printed form we know and
    # is 0 for every other kind of record, whose date (any text) is ``period``.
    record_type: Mapped[str] = mapped_column(String(80), default="U.S. census", server_default="U.S. census")
    census_year: Mapped[int] = mapped_column(Integer, default=0)
    period: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # The columns to read, in the order the spreadsheet should have. NULL means the form's own.
    columns: Mapped[list | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    enumeration_district: Mapped[str] = mapped_column(String(80))
    source_reference: Mapped[str | None] = mapped_column(Text, nullable=True)
    ground_truth_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    ground_truth_sheet: Mapped[str | None] = mapped_column(String(200), nullable=True)
    ground_truth_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    # Who uploaded the batch (NULL for batches created before uploads were recorded).
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    # The extraction run being reviewed. Set at the first claim (or backfilled) and only
    # changed by an explicit switch, so a newer run never silently replaces the queue.
    review_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("extraction_runs.id", use_alter=True, name="fk_batches_review_run_id"), nullable=True)
    # Page number/type are locked once review_run_id is set; an admin unlock (audited) lifts it.
    manifest_unlocked: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    pages: Mapped[list["Page"]] = relationship(back_populates="batch", cascade="all, delete-orphan")

    @property
    def when(self) -> str:
        return str(self.census_year) if self.census_year else self.period or ""


class Page(Base):
    __tablename__ = "pages"
    id: Mapped[int] = mapped_column(primary_key=True, default=next_identity)
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id"), index=True)
    original_filename: Mapped[str] = mapped_column(String(300))
    stored_path: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kind: Mapped[str] = mapped_column(String(20), default="census")
    metadata_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    import_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    batch: Mapped[Batch] = relationship(back_populates="pages")
    candidates: Mapped[list["FieldCandidate"]] = relationship(back_populates="page", cascade="all, delete-orphan")


class LayoutSource(Base):
    """One immutable upload or one reference to a verified page in a batch."""
    __tablename__ = "layout_sources"
    id: Mapped[int] = mapped_column(primary_key=True, default=next_identity)
    page_id: Mapped[int | None] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), unique=True)
    filename: Mapped[str] = mapped_column(String(300))
    original: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    sha256: Mapped[str] = mapped_column(String(64))
    detection: Mapped[dict] = mapped_column(JSON, deferred=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class FormTemplate(Base):
    __tablename__ = "form_templates"
    id: Mapped[int] = mapped_column(primary_key=True, default=next_identity)


class TemplateRevision(Base):
    __tablename__ = "template_revisions"
    template_id: Mapped[int] = mapped_column(ForeignKey("form_templates.id"), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    layout: Mapped[dict] = mapped_column(JSON)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("layout_sources.id", ondelete="SET NULL"))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class LayoutRevision(Base):
    __tablename__ = "layout_revisions"
    source_id: Mapped[int] = mapped_column(ForeignKey("layout_sources.id", ondelete="CASCADE"), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    template_id: Mapped[int | None] = mapped_column(Integer)
    template_version: Mapped[int | None] = mapped_column(Integer)
    layout: Mapped[dict] = mapped_column(JSON)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    __table_args__ = (ForeignKeyConstraint(
        ["template_id", "template_version"], ["template_revisions.template_id", "template_revisions.version"]
    ),)


class FormRun(Base):
    """One independently checkpointed pair per immutable layout revision."""
    __tablename__ = "form_runs"
    id: Mapped[int] = mapped_column(primary_key=True, default=next_identity)
    source_id: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer)
    models: Mapped[list] = mapped_column(JSON)
    digest: Mapped[str] = mapped_column(String(64))
    protocol: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))
    errors: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    __table_args__ = (
        ForeignKeyConstraint(["source_id", "version"],
                             ["layout_revisions.source_id", "layout_revisions.version"]),
        Index("uq_form_run_revision", "source_id", "version", unique=True),
    )


class FormReading(Base):
    __tablename__ = "form_readings"
    run_id: Mapped[int] = mapped_column(ForeignKey("form_runs.id"), primary_key=True)
    model_index: Mapped[int] = mapped_column(primary_key=True)
    tile: Mapped[int] = mapped_column(primary_key=True)
    readings: Mapped[dict] = mapped_column(JSON)
    provenance: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class FormDecision(Base):
    __tablename__ = "form_decisions"
    run_id: Mapped[int] = mapped_column(ForeignKey("form_runs.id"), primary_key=True)
    cell: Mapped[str] = mapped_column(String(161), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    choice: Mapped[str] = mapped_column(String(20))
    value: Mapped[str | None] = mapped_column(Text)
    reviewer: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ExtractionRun(Base):
    __tablename__ = "extraction_runs"
    id: Mapped[int] = mapped_column(primary_key=True, default=next_identity)
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    model: Mapped[str] = mapped_column(String(200))
    prompt_version: Mapped[str] = mapped_column(String(80), default="1950-v3")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class FieldCandidate(Base):
    __tablename__ = "field_candidates"
    id: Mapped[int] = mapped_column(primary_key=True, default=next_identity)
    run_id: Mapped[int] = mapped_column(ForeignKey("extraction_runs.id"), index=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id"), index=True)
    line_number: Mapped[int] = mapped_column(Integer, index=True)
    field_name: Mapped[str] = mapped_column(String(120), index=True)
    raw_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    normalized_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    model_confidence: Mapped[str] = mapped_column(String(12))
    source_pass: Mapped[str] = mapped_column(String(40))
    row_legibility: Mapped[str] = mapped_column(String(16))
    has_conflict: Mapped[bool] = mapped_column(Boolean, default=False)
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    validation_warnings: Mapped[list] = mapped_column(JSON, default=list)
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    priority: Mapped[int] = mapped_column(Integer, default=9, index=True)
    status: Mapped[str] = mapped_column(String(24), default="review_required", index=True)
    auto_accepted: Mapped[bool] = mapped_column(Boolean, default=False)
    qc_sampled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    # Optimistic version: every review decision bumps it by one (workspace.save_row), and
    # SQLAlchemy adds "WHERE version = <loaded>" to each UPDATE, raising StaleDataError
    # when another writer got there first.
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    page: Mapped[Page] = relationship(back_populates="candidates")
    decisions: Mapped[list["ReviewDecision"]] = relationship(back_populates="candidate", cascade="all, delete-orphan")

    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


class ReviewDecision(Base):
    __tablename__ = "review_decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("field_candidates.id"), index=True)
    reviewer: Mapped[str] = mapped_column(String(100))
    action: Mapped[str] = mapped_column(String(24))
    previous_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    value: Mapped[str | None] = mapped_column(Text, nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    # The candidate version the reviewer's form was rendered from; previous_value is the
    # current value at that version. Final values are ordered by this, never by created_at.
    based_on_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Random id per rendered form, so a resubmitted save is recognized and not re-applied.
    submission_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    candidate: Mapped[FieldCandidate] = relationship(back_populates="decisions")

    __table_args__ = (
        Index("uq_review_decisions_candidate_submission", "candidate_id", "submission_id", unique=True),
    )


class CalibrationBand(Base):
    __tablename__ = "calibration_bands"
    id: Mapped[int] = mapped_column(primary_key=True)
    census_year: Mapped[int] = mapped_column(Integer, index=True)
    field_name: Mapped[str] = mapped_column(String(120), index=True)
    confidence: Mapped[str] = mapped_column(String(12))
    total: Mapped[int] = mapped_column(Integer, default=0)
    correct: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    @property
    def precision(self) -> float:
        return self.correct / self.total if self.total else 0.0


class User(Base):
    """A reviewer account. Passwords are stored only as scrypt hashes."""
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Bumped on password change or disable so existing session cookies stop working.
    session_version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    role: Mapped[str] = mapped_column(String(20), default="reviewer", server_default="reviewer")
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class ReviewLease(Base):
    """A short reservation of one census row for one browser tab.

    Leases are never cleaned up: an expired lease is ignored everywhere and the next
    claim of that row overwrites it.
    """
    __tablename__ = "review_leases"
    run_id: Mapped[int] = mapped_column(ForeignKey("extraction_runs.id"), primary_key=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id"), primary_key=True)
    line_number: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    tab_id: Mapped[str] = mapped_column(String(64))
    token: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class BatchMember(Base):
    """A person's link to a batch: created by uploading it or by saving a decision in it."""
    __tablename__ = "batch_members"
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    uploaded: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    rows_reviewed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # distinct rows
    last_page_id: Mapped[int | None] = mapped_column(ForeignKey("pages.id"), nullable=True)
    last_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_active_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AuditEvent(Base):
    """Append-only record of admin actions, manifest unlocks and conflict outcomes."""
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(60), index=True)
    target: Mapped[str] = mapped_column(String(200))
    before: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class Export(Base):
    __tablename__ = "exports"
    id: Mapped[int] = mapped_column(primary_key=True, default=next_identity)
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    directory: Mapped[str] = mapped_column(Text)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    __table_args__ = (Index("uq_exports_batch_version", "batch_id", "version", unique=True),)


# Execution option set by write_tx(); the engine's "begin" hook turns it into BEGIN IMMEDIATE.
WRITE_TX_OPTION = "workbench_write_tx"


def _sqlite_connect(dbapi_connection, _record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=FULL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.close()


def _sqlite_begin(conn) -> None:
    # Ordinary sessions keep pysqlite's own transaction handling (BEGIN right before the
    # first write), so a read-then-write never fails on a stale WAL snapshot. Sessions
    # opened through write_tx() take the write lock up front, so their reads and writes
    # form one serialized unit (two tabs can't both claim the same row).
    if conn.get_execution_options().get(WRITE_TX_OPTION):
        conn.exec_driver_sql("BEGIN IMMEDIATE")


def install_sqlite_hooks(target: Engine) -> None:
    """WAL, foreign keys, a 5 s busy timeout, and BEGIN IMMEDIATE for write_tx()."""
    if not target.url.get_backend_name() == "sqlite":
        return
    if not event.contains(target, "connect", _sqlite_connect):
        event.listen(target, "connect", _sqlite_connect)
    if not event.contains(target, "begin", _sqlite_begin):
        event.listen(target, "begin", _sqlite_begin)


ensure_directories()
engine = create_engine(DATABASE_URL, **(
    dict(connect_args={"check_same_thread": False}) if DATABASE_URL.startswith("sqlite") else
    dict(pool_size=5, max_overflow=3, pool_pre_ping=True, isolation_level="READ COMMITTED")
))
install_sqlite_hooks(engine)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@contextmanager
def write_tx(session: Session) -> Iterator[Session]:
    """Run a block as one write transaction holding the database write lock from the start.

    Commits on success and rolls back on any error. The session must not already be in
    a transaction, otherwise the lock would be taken too late to protect earlier reads.
    """
    begin_write(session)
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise


def begin_write(session: Session):
    if session.in_transaction():
        raise RuntimeError("write_tx() needs a session with no open transaction; commit or roll back first.")
    conn = session.connection(execution_options={WRITE_TX_OPTION: True})
    if conn.dialect.name == "postgresql":
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(643859)")


def read_snapshot(session: Session):
    conn = session.connection()
    conn.exec_driver_sql("BEGIN" if conn.dialect.name == "sqlite" else
                         "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")


def init_db() -> None:
    """Create missing tables and apply pending schema migrations (one runner at a time)."""
    from .migrations import migrate
    ensure_directories()
    if engine.dialect.name == "postgresql":
        from .migrations import is_at_head
        if not is_at_head(engine):
            raise RuntimeError("Run python -m workbench.postgres before startup.")
    else:
        migrate(engine)


def session_scope() -> Generator:
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
