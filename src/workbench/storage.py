"""Immutable S3 objects. Only committed artifact rows make a version visible."""
from base64 import b64encode
from contextlib import closing, contextmanager
from functools import cache
from hashlib import sha256
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from sqlalchemy import select

from .config import CLOUD, S3_BUCKET, S3_PREFIX
from .db import Artifact


@cache
def client():
    import boto3
    from botocore.config import Config
    return boto3.session.Session().client("s3", config=Config(
        connect_timeout=5, read_timeout=60, retries={"mode": "standard", "total_max_attempts": 3}))


@contextmanager
def operation():
    from botocore.exceptions import BotoCoreError, ClientError
    try:
        yield
    except (BotoCoreError, ClientError) as exc:
        raise OSError("Workbench object storage unavailable.") from exc


def check():
    if CLOUD:
        with operation():
            if client().get_bucket_versioning(Bucket=S3_BUCKET).get("Status") != "Enabled":
                raise OSError("Workbench requires S3 bucket versioning.")


def scope(kind, owner, name):
    if kind not in {"batch", "run", "layout", "export"} or not re.fullmatch(r"[\w-]+\.\w+", name):
        raise ValueError("Invalid artifact scope.")
    return f"{S3_PREFIX}/{kind}/{int(owner)}/{name}/"


def put(kind, owner, name, data):
    digest = sha256(data)
    key = scope(kind, owner, name) + uuid4().hex
    with operation():
        result = client().put_object(Bucket=S3_BUCKET, Key=key, Body=data, IfNoneMatch="*",
                                     ChecksumSHA256=b64encode(digest.digest()).decode())
    version = result.get("VersionId")
    if not version or version == "null":
        raise OSError("S3 did not return a version.")
    return Artifact(kind=kind, owner=owner, name=name, key=key, version=version, sha256=digest.hexdigest())


def address(obj):
    prefix = scope(obj.kind, obj.owner, obj.name)
    if (not obj.key.startswith(prefix) or not re.fullmatch("[0-9a-f]{32}", obj.key[len(prefix):])
            or not obj.version or obj.version == "null"):
        raise ValueError("Invalid artifact reference.")
    return dict(Bucket=S3_BUCKET, Key=obj.key, VersionId=obj.version)


def read(session, kind, owner, name, digest=None):
    obj = session.get(Artifact, (kind, owner, name))
    if obj is None:
        raise OSError("Missing artifact reference.")
    with operation():
        response = client().get_object(**address(obj))
        with closing(response["Body"]) as body:
            data = body.read()
    if (response.get("VersionId") != obj.version or sha256(data).hexdigest() != obj.sha256
            or (digest is not None and digest != obj.sha256)):
        raise ValueError("Artifact verification failed.")
    return data


def remove(session, job):
    for obj in session.scalars(select(Artifact).filter_by(kind=job.kind, owner=job.object_id)):
        with operation():
            client().delete_object(**address(obj))
        session.delete(obj)
    session.delete(job)


def layout_bytes(session, source):
    return read(session, "layout", source.id, "original.bin", source.sha256) if CLOUD else source.original


@contextmanager
def scan_path(page, data):
    if not CLOUD:
        yield page.stored_path
        return
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / ("scan" + Path(page.original_filename).suffix)
        path.write_bytes(data)
        yield str(path)
