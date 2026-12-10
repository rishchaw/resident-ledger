"""Private CAS manifests and immutable scan objects. Keys contain only opaque IDs."""
from contextlib import closing
from datetime import datetime, timezone
from functools import lru_cache
import os
from pathlib import Path
import sqlite3
import tempfile

from ticketpilot import storage


class Precondition(Exception):
    """The expected object revision differs from the current one."""


class Absent(Exception):
    """No object at this exact key."""


class LocalObjects:
    def __init__(self, directory):
        from cryptography.fernet import Fernet
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.database = directory / "documents.db"
        keyfile = directory / "storage.key"
        if not keyfile.exists() and self.database.exists():
            raise OSError("Restore document encryption key")
        if not keyfile.exists():
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as pending:
                pending.write(Fernet.generate_key())
                pending.flush()
                os.fsync(pending.fileno())
            try:
                os.link(pending.name, keyfile)
            except FileExistsError:
                pass
            finally:
                os.unlink(pending.name)
        self.cipher = Fernet(keyfile.read_bytes())
        with closing(self.connect()) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS objects (
                name TEXT PRIMARY KEY, revision INTEGER NOT NULL, modified INTEGER NOT NULL,
                ciphertext BLOB NOT NULL)""")

    def connect(self):
        return sqlite3.connect(self.database, timeout=15)

    def get(self, key):
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT ciphertext, revision FROM objects WHERE name=?", (key,)).fetchone()
        if row is None:
            raise Absent
        return self.cipher.decrypt(row[0]), row[1]

    def put(self, key, data, previous=None):
        sealed = self.cipher.encrypt(data)
        now = int(datetime.now(timezone.utc).timestamp())
        with closing(self.connect()) as conn, conn:
            conn.execute("PRAGMA secure_delete=ON")
            if previous is None:
                count = conn.execute("INSERT OR IGNORE INTO objects VALUES (?, 1, ?, ?)",
                                     (key, now, sealed)).rowcount
            else:
                count = conn.execute("""UPDATE objects SET ciphertext=?, revision=revision+1,
                    modified=? WHERE name=? AND revision=?""", (sealed, now, key, previous)).rowcount
            if count != 1:
                raise Precondition

    def delete(self, key):
        with closing(self.connect()) as conn, conn:
            conn.execute("PRAGMA secure_delete=ON")
            conn.execute("DELETE FROM objects WHERE name=?", (key,))

    def keys(self, prefix):
        with closing(self.connect()) as conn:
            return list(conn.execute("SELECT name, modified FROM objects WHERE name LIKE ?", (prefix + "%",)))


class S3Objects:
    def __init__(self, bucket, region):
        import boto3
        from botocore.config import Config
        self.bucket = bucket
        self.client = boto3.Session(region_name=region).client("s3", config=Config(
            connect_timeout=3, read_timeout=10, retries={"mode": "standard", "total_max_attempts": 3},
            ignore_configured_endpoint_urls=True))

    def get(self, key):
        try:
            item = self.client.get_object(Bucket=self.bucket, Key=key)
        except self.client.exceptions.NoSuchKey as exc:
            raise Absent from exc
        with closing(item["Body"]) as body:
            return body.read(), item["ETag"]

    def put(self, key, data, previous=None):
        from botocore.exceptions import ClientError
        condition = {"IfMatch": previous} if previous is not None else {"IfNoneMatch": "*"}
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=data,
                                   ServerSideEncryption="AES256", **condition)
        except ClientError as exc:
            if exc.response["Error"]["Code"] in {"PreconditionFailed", "ConditionalRequestConflict", "412", "409"}:
                raise Precondition from exc
            raise

    def delete(self, key):
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def keys(self, prefix):
        pages = self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix)
        return [(obj["Key"], int(obj["LastModified"].timestamp()))
                for page in pages for obj in page.get("Contents", [])]


class GCSObjects:
    def __init__(self, bucket, project):
        from google.cloud import storage as gcs
        self.bucket = gcs.Client(project=project).bucket(bucket)

    def get(self, key):
        from google.api_core.exceptions import NotFound, PreconditionFailed
        for _ in range(5):
            blob = self.bucket.blob(key)
            try:
                blob.reload(timeout=8)
            except NotFound as exc:
                raise Absent from exc
            try:
                return blob.download_as_bytes(if_generation_match=blob.generation, timeout=12), blob.generation
            except (PreconditionFailed, NotFound):
                continue
        raise RuntimeError("Private object changed repeatedly")

    def put(self, key, data, previous=None):
        from google.api_core.exceptions import PreconditionFailed
        try:
            self.bucket.blob(key).upload_from_string(
                data, content_type="application/octet-stream", if_generation_match=previous or 0, timeout=12)
        except PreconditionFailed as exc:
            raise Precondition from exc

    def delete(self, key):
        from google.api_core.exceptions import NotFound
        try:
            self.bucket.blob(key).delete(timeout=8)
        except NotFound:
            pass

    def keys(self, prefix):
        return [(blob.name, int(blob.updated.timestamp())) for blob in self.bucket.list_blobs(prefix=prefix)]


@lru_cache(maxsize=4)
def _objects(mode, location, region):
    if mode == "sqlite":
        return LocalObjects(Path(location))
    if not location:
        raise RuntimeError("Private document bucket is unconfigured")
    if mode == "dynamodb":
        return S3Objects(location, region)
    if mode == "firestore":
        return GCSObjects(location, region)
    raise RuntimeError("Document storage is disabled")


def backend():
    mode = storage.mode()
    if mode == "sqlite":
        return _objects(mode, str(storage.PATH.resolve().with_name("." + storage.PATH.name + ".ticketpilot-documents")), "")
    if mode == "dynamodb":
        region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
    else:
        region = os.getenv("GOOGLE_CLOUD_PROJECT")
    return _objects(mode, os.getenv("DOCUMENT_BUCKET"), region)
