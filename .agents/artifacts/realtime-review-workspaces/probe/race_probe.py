"""Two reviewers load the same row, then both submit. What does the DB end up with?"""
import os, sys, tempfile
os.environ["WORKBENCH_DATA_DIR"] = tempfile.mkdtemp()
sys.path[:0] = ["src"]
from sqlalchemy import select
from workbench.db import Base, Batch, Page, ExtractionRun, FieldCandidate, ReviewDecision, SessionLocal, engine
from workbench.services import apply_decision, QUEUE_STATUSES, queue_query, canonical_value
Base.metadata.create_all(engine)
with SessionLocal() as s:
    b = Batch(name="B", county="Bastrop", state="Texas", census_year=1950, enumeration_district="11-2A")
    p = Page(batch=b, original_filename="p.jpg", stored_path="x", sha256="x", page_number=1, metadata_confirmed=True)
    s.add_all([b, p]); s.flush()
    r = ExtractionRun(batch_id=b.id, model="m"); s.add(r); s.flush()
    c = FieldCandidate(run_id=r.id, page=p, line_number=1, field_name="Surname", normalized_value="Lewis",
                       raw_value="Lewis", model_confidence="low", source_pass="full", row_legibility="partial")
    s.add(c); s.commit(); cid, bid = c.id, b.id

# Both reviewers open /review/rows/next at the same moment.
a, bsess = SessionLocal(), SessionLocal()
qa = a.scalar(queue_query(bid)); qb = bsess.scalar(queue_query(bid))
print("same row served to both:", qa.id == qb.id)
# Both pass decide_row's status filter before either commits.
ca = a.scalar(select(FieldCandidate).where(FieldCandidate.id == cid, FieldCandidate.status.in_(QUEUE_STATUSES)))
cb = bsess.scalar(select(FieldCandidate).where(FieldCandidate.id == cid, FieldCandidate.status.in_(QUEUE_STATUSES)))
apply_decision(a, ca, "alice@utexas.edu", "corrected", "Louis", None); a.commit()
try:
    apply_decision(bsess, cb, "bob@utexas.edu", "corrected", "Lewes", None); bsess.commit()
    print("second commit: succeeded")
except Exception as e:
    print("second commit failed:", type(e).__name__, str(e).splitlines()[0])
with SessionLocal() as s:
    c = s.get(FieldCandidate, cid)
    print("decisions:", [(d.reviewer, d.value) for d in c.decisions], "canonical:", canonical_value(c))
