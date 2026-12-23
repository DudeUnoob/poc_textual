import os
import sys
import tempfile
from pathlib import Path

from bs4 import BeautifulSoup

# Make src importable in tests without installing the package.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
# Legacy unit tests mock Gemini; catalog-model integration tests pass @model
# explicitly. Never let a developer's local .env redirect mocked tests to a live API.
os.environ.setdefault("CENSUS_PROVIDER", "gemini")

# Configure an isolated database before any test module can import
# ``workbench.db``. Individual tests may override this path before their first
# import, but no import order can ever point the suite at the live workbench.
os.environ.setdefault("WORKBENCH_DATA_DIR", tempfile.mkdtemp(prefix="census-workbench-tests-"))

TEST_PASSWORD = "a-long-test-password"


def add_ready_user(email, role="reviewer"):
    """Create an account that already replaced its temporary password; returns TEST_PASSWORD."""
    from sqlalchemy import select
    from workbench import accounts, auth
    from workbench.db import SessionLocal, User
    with SessionLocal() as session:
        accounts.add_user(session, email, role=role)
    with SessionLocal() as session:
        user = session.scalar(select(User).where(User.email == auth.normalize_email(email)))
        user.password_hash, user.must_change_password = auth.hash_password(TEST_PASSWORD), False
        session.commit()
    return TEST_PASSWORD


def csrf_token(client):
    """This TestClient's CSRF token (the cookie the app issued), fetching a page if needed."""
    token = client.cookies.get("census_csrf")
    if not token:
        client.get("/login")
        token = client.cookies.get("census_csrf")
    return token


def use_csrf(client):
    """Send the CSRF token as X-CSRF-Token on every later request from this client."""
    client.headers["X-CSRF-Token"] = csrf_token(client)
    return client


def sign_in(client, email, password=TEST_PASSWORD):
    response = client.post("/login", data={"email": email, "password": password, "next": "/"},
                           follow_redirects=False)
    assert response.status_code == 303, response.text
    use_csrf(client)
    return response


def sign_in_new_user(client, email=None, role="reviewer"):
    """Create an account (reviewer by default), sign the TestClient in and attach CSRF."""
    import uuid
    email = email or f"reviewer-{uuid.uuid4().hex[:8]}@example.edu"
    sign_in(client, email, add_ready_user(email, role=role))
    return email


def hidden_inputs(form):
    """Read the submitted fields independent of React's HTML attribute ordering."""
    values = {}
    for element in form.select('input[type="hidden"][name]'):
        name, value = element["name"], element["value"]
        if name in values:
            if not isinstance(values[name], list):
                values[name] = [values[name]]
            values[name].append(value)
        else:
            values[name] = value
    return values


def keep_mine_form(html):
    form = BeautifulSoup(html, "html.parser").select_one(
        'form[method="post"][data-review-form]:has(input[name="conflict_choice"][value="keep_mine"])')
    assert form
    return form["action"], hidden_inputs(form)


def row_form(html):
    """The claimed row form: action URL, hidden fields and the prefilled values per candidate."""
    form = BeautifulSoup(html, "html.parser").select_one('form.row-review-form[method="post"]')
    assert form
    fields = hidden_inputs(form)
    ids = fields["candidate_id"] if isinstance(fields["candidate_id"], list) else [fields["candidate_id"]]
    values = {cid: form.select_one(f'input[name="value_{cid}"]')["value"] for cid in ids}
    names = {cid: form.select_one(f'label[for="value-{cid}"]').get_text() for cid in ids}
    # A browser posts the text box of every column still to fill in, next to its hidden name.
    fields["added_value"] = [box["value"] for box in form.select('input[name="added_value"]')]
    return {"action": form["action"], "fields": fields, "ids": ids, "values": values, "names": names}


def row_post_data(form, values=None, resolutions=None, **extra):
    """Form data to save a claimed row; ``values`` / ``resolutions`` keyed by field name."""
    data = {k: v for k, v in form["fields"].items() if k != "candidate_id"}
    data["candidate_id"] = form["ids"]
    by_name = {name: cid for cid, name in form["names"].items()}
    for cid in form["ids"]:
        data[f"value_{cid}"] = form["values"][cid]
        data[f"resolution_{cid}"] = "value"
    for name, value in (values or {}).items():
        data[f"value_{by_name[name]}"] = value
    for name, resolution in (resolutions or {}).items():
        data[f"resolution_{by_name[name]}"] = resolution
    data.update(extra)
    return data
