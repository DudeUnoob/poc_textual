"""Single-host worker ownership. The lease is an OS lock, never a timer."""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .config import DATA_DIR
from .db import engine

HEARTBEAT_INTERVAL = 5
STALE_SECONDS = 30


class WorkerBusy(RuntimeError):
    pass


def _paths():
    # Key ownership on the database, even if launchers use different working directories.
    name = engine.url.database if engine.dialect.name == "sqlite" else None
    db = Path(name).resolve() if name and name != ":memory:" else DATA_DIR / "workbench.db"
    return db.with_name(db.name + ".worker-lock"), db.with_name(db.name + ".heartbeat")


@contextmanager
def _reserve(path, timeout):
    # A separate SQLite file provides a cross-process, crash-released lock on
    # Windows and Linux without holding a transaction on the application DB.
    with closing(sqlite3.connect(path, timeout=timeout, isolation_level=None)) as connection:
        try:
            connection.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_BUSY:
                raise WorkerBusy("Another extraction worker owns this queue.") from None
            raise
        yield


def worker_health() -> dict:
    lock, pulse = _paths()
    result = {"status": "offline", "online": False, "heartbeat_at": None, "age_seconds": None}
    try:
        if pulse.is_file():
            stamp = pulse.stat().st_mtime
            result.update(heartbeat_at=datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
                          age_seconds=max(0, int(time.time() - stamp)))
        if lock.is_file():
            with _reserve(lock, timeout=0):
                pass
    except WorkerBusy:
        if result["age_seconds"] is not None and result["age_seconds"] < STALE_SECONDS:
            result.update(status="online", online=True)
        else:
            result["status"] = "stale"
    except (OSError, sqlite3.Error):
        result["status"] = "stale"
    return result


@contextmanager
def worker_owner():
    """Hold across startup recovery, idle polls, provider calls and commits."""
    lock, pulse = _paths()
    with _reserve(lock, timeout=.25):
        stop = threading.Event()

        def beat():
            while not stop.wait(HEARTBEAT_INTERVAL):
                try:
                    pulse.touch()
                except OSError:
                    logging.exception("Could not update worker heartbeat")

        pulse.touch()
        thread = threading.Thread(target=beat, daemon=True, name="queue-heartbeat")
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()
