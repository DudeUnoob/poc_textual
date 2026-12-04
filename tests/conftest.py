import os
import re
import sys
import tempfile
from html import unescape
from pathlib import Path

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


def hidden_inputs(html):
    """name -> value (list when repeated) for the hidden inputs of the first row/claim form in a page."""
    values = {}
    for name, value in re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', html):
        value = unescape(value)
        if name in values:
            values[name] = values[name] if isinstance(values[name], list) else [values[name]]
            values[name].append(value)
        else:
            values[name] = value
    return values


def row_form(html):
    """The claimed row form: action URL, hidden fields and the prefilled values per candidate."""
    match = re.search(r'<form class="row-review-form" method="post" action="([^"]+)"(.*?)</form>', html, re.S)
    assert match, html[:2000]
    body = match.group(2)
    fields = hidden_inputs(body)
    ids = fields["candidate_id"] if isinstance(fields["candidate_id"], list) else [fields["candidate_id"]]
    values = {cid: unescape(re.search(rf'name="value_{cid}" value="([^"]*)"', body).group(1)) for cid in ids}
    names = dict(re.findall(r'<label for="value-(\d+)">([^<]+)</label>', body))
    return {"action": match.group(1), "fields": fields, "ids": ids, "values": values,
            "names": {cid: unescape(names[cid]) for cid in ids}}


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
