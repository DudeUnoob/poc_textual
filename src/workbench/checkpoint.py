"""Durable handoff between a paid page read and its candidate transaction."""
from __future__ import annotations

import hashlib
import json
import os

from sqlalchemy.orm import object_session

from . import storage
from .db import Artifact, write_tx
from .services import sync_directory


class CheckpointError(ValueError):
    pass


def identity(run, page):
    return {
        "batch_id": run.batch_id, "page_id": page.id, "run_id": run.id,
        "sha256": page.sha256, "source_image": page.stored_path,
        "census_year": page.batch.census_year, "page_number": page.page_number,
        "model": run.model, "prompt_version": run.prompt_version,
        "review_layout": (run.config or {}).get("review_layouts", {}).get(str(page.id)),
        "comparison_group": (run.config or {}).get("comparison_group"),
    }


def _digest(payload):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def _validate(payload, run, page, schema):
    if any(payload.get(k) != expected for k, expected in identity(run, page).items()):
        raise CheckpointError("Invalid checkpoint identity for this scan, run or prompt.")
    diagnostics = payload["diagnostics"]
    if diagnostics.get("image_sha256", page.sha256) != page.sha256 or diagnostics.get("page_schema") != schema:
        raise CheckpointError("Invalid checkpoint scan or layout revision.")
    rows = {r["Line Number"]: r for r in payload["records"]}
    if not rows or len(rows) != len(payload["records"]):
        raise CheckpointError("Invalid checkpoint with missing or duplicate records.")
    keys = set()
    for cell in payload["field_candidates"]:
        line, field = cell["line_number"], cell["field"]
        if (not isinstance(line, int) or line <= 0 or not isinstance(field, str) or not field
                or line not in rows or (line, field) in keys
                or rows[line].get(field) != cell.get("normalized_value")):
            raise CheckpointError("Invalid checkpoint with conflicting field candidates.")
        keys.add((line, field))
    if {line for line, _ in keys} != rows.keys():
        raise CheckpointError("Invalid checkpoint missing review candidates.")
    if schema and keys != {(line, field) for line in rows for field in schema["fields"]}:
        raise CheckpointError("Invalid checkpoint field mapping.")


def _publish(path):
    path.with_suffix(".tmp").replace(path)
    sync_directory(path.parent)
    sync_directory(path.parent.parent)


def save(path, payload, run, page, schema):
    # Normalize integer dictionary keys and e.g. enum values before checksumming.
    payload = json.loads(json.dumps(payload, default=str, allow_nan=False))
    _validate(payload, run, page, schema)
    payload["checkpoint_sha256"] = _digest(payload)
    if path is None:
        obj = storage.put("run", run.id, f"page_{page.id}.json", json.dumps(payload).encode())
        session = object_session(run)
        with write_tx(session):
            session.add(obj)
        return payload
    with path.with_suffix(".tmp").open("x", encoding="utf-8") as handle:
        json.dump(payload, handle)
        handle.flush()
        os.fsync(handle.fileno())
    _publish(path)
    return payload


def load(path, run, page, schema):
    """Reject damaged or unrelated files without overwriting them or calling a model."""
    if path is None:
        session = object_session(run)
        name = f"page_{page.id}.json"
        if session.get(Artifact, ("run", run.id, name)) is None:
            return None
        try:
            return decode(storage.read(session, "run", run.id, name), run, page, schema)
        except (ValueError, OSError) as exc:
            raise CheckpointError("Invalid checkpoint in object storage.") from exc
    temporary = path.with_suffix(".tmp")
    if any(p.is_symlink() for p in (path.parent, path, temporary)):
        raise CheckpointError("Invalid checkpoint path.")
    candidate = path if path.exists() else temporary
    if not candidate.exists():
        return None
    payload = decode(candidate.read_bytes(), run, page, schema)
    if candidate == temporary:
        # A crash after the final byte but before the rename can leave a valid
        # staging file. Sync it again before exposing the canonical name.
        with temporary.open("r+b") as handle:
            os.fsync(handle.fileno())
        _publish(path)
    return payload


def decode(data, run, page, schema):
    try:
        payload = json.loads(data)
        if payload.pop("checkpoint_sha256") != _digest(payload):
            raise CheckpointError("Invalid checkpoint checksum.")
        _validate(payload, run, page, schema)
    except CheckpointError:
        raise
    except (TypeError, ValueError, KeyError, AttributeError, OSError) as exc:
        raise CheckpointError("Invalid checkpoint. The saved response is unreadable or incomplete.") from exc
    return payload
