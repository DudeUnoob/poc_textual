"""Offline backup, verification, and isolated restore for the local SQLite workbench."""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile

DATABASE = "workbench.db"
TREES = ("storage", "exports", "runs")
RECEIPT = "snapshot.json"


def check(condition, message):
    if not condition:
        raise ValueError(message)


def regular(path):
    check(not path.is_symlink() and not getattr(path, "is_junction", lambda: False)(),
          f"Refusing linked path {path}")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def files(root):
    """Enumerate the actual tree. Never follow a path supplied by a manifest."""
    for entry in root.iterdir():
        regular(entry)
        check(not entry.name.endswith(".tmp") and entry.name != ".uploading",
              f"Unfinished operation at {entry}. Reconcile it before backup.")
        if entry.is_dir():
            yield from files(entry)
        else:
            check(entry.is_file(), f"Expected a regular file at {entry}")
            yield entry


def inventory(root):
    return {p.relative_to(root).as_posix(): digest(p) for p in files(root) if p != root / RECEIPT}


def copy_trees(source, stage):
    for name in TREES:
        folder = source / name
        regular(folder)
        check(folder.is_dir(), f"Missing directory {name}")
        (stage / name).mkdir()
        for item in files(folder):
            destination = stage / item.relative_to(source)
            destination.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(item, destination)


def inspect(root, original, *, relocate=None):
    """Resolve every referenced file under the staged copy, never under the original."""
    mode = "rw" if relocate else "ro&immutable=1"
    uri = (root / DATABASE).as_uri() + "?mode=" + mode
    with closing(sqlite3.connect(uri, uri=True)) as db, db:
        check(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "SQLite integrity failure")
        check(db.execute("PRAGMA foreign_key_check").fetchone() is None, "Broken database references")
        check(not db.execute("SELECT 1 FROM pending_removals").fetchone(), "Pending file cleanup")
        for table in ("extraction_runs", "form_runs"):
            check(not db.execute(f"SELECT 1 FROM {table} WHERE status IN "
                                 "('running', 'queued', 'cancel_requested')").fetchone(),
                  "Finish or cancel active jobs before creating a snapshot.")
        scans = {}
        for pid, bid, stored, expected in db.execute(
                "SELECT id,batch_id,stored_path,sha256 FROM pages WHERE import_error IS NULL"):
            relative = Path("storage", f"batch_{bid}", Path(stored).name)
            check(Path(stored) == original / relative and digest(root / relative) == expected,
                  f"Wrong owner or checksum for scan {pid}")
            scans[pid] = expected
            if relocate:
                db.execute("UPDATE pages SET stored_path=? WHERE id=?", (str(relocate / relative), pid))
        for sid, pid, blob, expected in db.execute("SELECT id,page_id,original,sha256 FROM layout_sources"):
            actual = scans.get(pid) if pid is not None else hashlib.sha256(blob or b"").hexdigest()
            check(actual == expected, f"Form source {sid} does not match its checksum")
        for eid, bid, version, directory, raw in db.execute(
                "SELECT id,batch_id,version,directory,summary FROM exports"):
            relative = Path("exports", f"batch_{bid}", f"v{version:03d}")
            summary = json.loads(raw)
            check(Path(directory) == original / relative and summary.get("status") != "writing",
                  f"Export {eid} is incomplete or belongs to another batch")
            actual = {item.name: digest(item) for item in (root / relative).iterdir()}
            check("audit.json" in actual and actual == summary.get("files", actual),
                  f"Export {eid} has missing or changed artifacts")
            if relocate:
                db.execute("UPDATE exports SET directory=? WHERE id=?", (str(relocate / relative), eid))


@contextmanager
def publish(source, destination):
    regular(destination)
    check(not destination.exists() and not destination.is_symlink(), "Destination must be new.")
    check(not destination.is_relative_to(source), "Choose a destination outside the source.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".snapshot-", dir=destination.parent) as temp:
        stage = Path(temp) / "data"
        stage.mkdir()
        yield stage
        for path in files(stage):
            with path.open("r+b") as handle:
                os.fsync(handle.fileno())
        check(not destination.exists(), "Destination now exists.")
        stage.rename(destination)


def create(source, destination):
    source, destination = Path(source).resolve(), Path(destination)
    destination = destination.parent.resolve() / destination.name
    database = source / DATABASE
    regular(database)
    check(database.is_file(), "Expected a workbench.db file.")
    with publish(source, destination) as stage:
        # Block application writes until the SQLite snapshot and its files agree.
        # A second connection reads the committed state, including pending WAL pages.
        with closing(sqlite3.connect(database, timeout=0, isolation_level=None)) as guard:
            guard.execute("BEGIN IMMEDIATE")
            with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as reader, \
                    closing(sqlite3.connect(stage / DATABASE)) as target:
                reader.backup(target)
                target.execute("PRAGMA journal_mode=DELETE")
            copy_trees(source, stage)
            inspect(stage, source)
        receipt = {"version": 1, "original": str(source), "files": inventory(stage)}
        (stage / RECEIPT).write_text(json.dumps(receipt, sort_keys=True), encoding="utf-8")
        checksum = digest(stage / RECEIPT)
    return checksum


def verify(backup, checksum):
    backup = Path(backup).resolve()
    check(all((backup / name).is_dir() for name in TREES), "Snapshot directory missing.")
    regular(backup / RECEIPT)
    check(digest(backup / RECEIPT) == checksum, "Wrong or damaged snapshot receipt")
    receipt = json.loads((backup / RECEIPT).read_bytes())
    check(receipt["version"] == 1 and receipt["files"] == inventory(backup),
          "Snapshot is incomplete or a file changed.")
    inspect(backup, Path(receipt["original"]))
    return receipt


def restore(backup, destination, checksum):
    backup, destination = Path(backup).resolve(), Path(destination)
    destination = destination.parent.resolve() / destination.name
    receipt = verify(backup, checksum)
    with publish(backup, destination) as stage:
        copy_trees(backup, stage)
        shutil.copyfile(backup / DATABASE, stage / DATABASE)
        check(receipt["files"] == inventory(stage), "Snapshot changed during restore.")
        inspect(stage, Path(receipt["original"]), relocate=destination)
        inspect(stage, destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for op in ("create", "verify", "restore"):
        action = commands.add_parser(op)
        action.add_argument("source", type=Path)
        if op != "verify":
            action.add_argument("destination", type=Path)
        if op != "create":
            action.add_argument("--sha256", required=True)
    args = parser.parse_args()
    try:
        if args.command == "create":
            print(create(args.source, args.destination))
        elif args.command == "verify":
            verify(args.source, args.sha256)
            print("Snapshot verified.")
        else:
            restore(args.source, args.destination, args.sha256)
            print("Verified restore available at", args.destination)
    except (OSError, ValueError, sqlite3.Error, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
