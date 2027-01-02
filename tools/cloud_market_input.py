"""Read and verify the Market Data Engine publication from a hosted runner."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(path, size, sha):
    if path.stat().st_size != size or digest(path) != sha:
        raise ValueError("Market Data Engine publication checksum mismatch")


class Drive:
    def __init__(self, credentials_json=None, *, publish=False, credentials=None):
        from googleapiclient.discovery import build

        if credentials is None:
            from google.oauth2.service_account import Credentials

            scope = "drive" if publish else "drive.readonly"
            credentials = Credentials.from_service_account_info(
                json.loads(credentials_json), scopes=[f"https://www.googleapis.com/auth/{scope}"]
            )
        self.files = build("drive", "v3", credentials=credentials, cache_discovery=False).files()

    def find(self, folder, name, *, optional=False):
        def escape(value):
            return value.replace("\\", "\\\\").replace("'", "\\'")

        result = self.files.list(
            q=f"'{escape(folder)}' in parents and name = '{escape(name)}' and trashed = false",
            fields="nextPageToken,files(id,mimeType)", supportsAllDrives=True,
            includeItemsFromAllDrives=True, pageSize=100,
        ).execute(num_retries=2)
        entries = result.get("files", [])
        if not entries and optional and not result.get("nextPageToken"):
            return None
        if len(entries) != 1 or result.get("nextPageToken"):
            raise ValueError(f"Expected exactly one Drive entry: {name}")
        return entries[0]

    def download(self, item, path):
        from googleapiclient.http import MediaIoBaseDownload

        request = self.files.get_media(fileId=item["id"], supportsAllDrives=True)
        with path.open("wb") as output:
            downloader = MediaIoBaseDownload(output, request, chunksize=8 * 1024 * 1024)
            done = False
            while not done:
                _, done = downloader.next_chunk(num_retries=2)

    def publish(self, folder, path):
        from googleapiclient.http import MediaFileUpload

        current = self.find(folder, path.name, optional=True)
        if current:
            return current["id"]
        media = MediaFileUpload(str(path), mimetype="application/json", resumable=True)
        return self.files.create(
            body={"name": path.name, "parents": [folder]}, media_body=media,
            fields="id", supportsAllDrives=True,
        ).execute()["id"]

    def replace(self, folder, path):
        """Create or update a file by name in ``folder`` (service-account upload)."""
        from googleapiclient.http import MediaFileUpload

        media = MediaFileUpload(str(path), resumable=True)
        current = self.find(folder, path.name, optional=True)
        if current:
            return self.files.update(
                fileId=current["id"], media_body=media, fields="id", supportsAllDrives=True
            ).execute()["id"]
        return self.files.create(
            body={"name": path.name, "parents": [folder]},
            media_body=media,
            fields="id",
            supportsAllDrives=True,
        ).execute()["id"]


def drive_from_env(publish=False):
    """Drive client: OAuth del usuario si está configurado (necesario para escribir), si no service account.

    Las cuentas de servicio no tienen cuota en "Mi unidad": para escribir hace falta
    OAuth (GOOGLE_OAUTH_CLIENT_ID/SECRET/REFRESH_TOKEN) o una unidad compartida.
    """
    if os.environ.get("GOOGLE_OAUTH_REFRESH_TOKEN"):
        client_id = os.environ.get("GOOGLE_OAUTH_CLIENT_ID")
        client_secret = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET")
        refresh_token = os.environ.get("GOOGLE_OAUTH_REFRESH_TOKEN")
        if client_id and client_secret and refresh_token:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials

             # El refresh token se emitió con scope "drive" completo: pedir un
            # subconjunto (drive.readonly) hace que Google responda invalid_scope.
            credentials = Credentials(
                None,
                refresh_token=refresh_token,
                token_uri="https://oauth2.googleapis.com/token",
                client_id=client_id,
                client_secret=client_secret,
                scopes=["https://www.googleapis.com/auth/drive"],
            )
            credentials.refresh(Request())
            return Drive(credentials=credentials, publish=publish)
    return Drive(os.environ["ANALISTA_DRIVE_SERVICE_ACCOUNT"], publish=publish)


def stage_history(drive, folder, working, expected_date):
    working = Path(working).resolve()
    manifest_folder = drive.find(folder, "manifests")["id"]
    master = drive.find(folder, "master")["id"]
    manifest_item = drive.find(manifest_folder, "master_manifest.json")
    manifest_path = working / "master_manifest.json"
    drive.download(manifest_item, manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest["validation_status"] != "ok" or manifest.get("validation_errors"):
        raise ValueError("Market Data Engine validation failed")
    if manifest["latest_bar_date"] != expected_date:
        raise ValueError(f"Expected XNYS close {expected_date}; got {manifest['latest_bar_date']}")
    parts = manifest["archive_parts"]
    if not parts:
        raise ValueError("Missing archive parts")
    archive = working / "market.zip"
    with archive.open("wb") as output:
        for index, part in enumerate(parts):
            name = part["file"]
            if not re.fullmatch(r"us_market_5y\.db\.zip\.part\d{3}", name) or int(name[-3:]) != index:
                raise ValueError("Unexpected archive part name or order")
            path = working / "part"
            drive.download(drive.find(master, name), path)
            verify(path, part["size_bytes"], part["sha256"])
            with path.open("rb") as stream:
                shutil.copyfileobj(stream, output)
            path.unlink()
    verify(archive, manifest["archive_size_bytes"], manifest["archive_sha256"])
    db = working / "us_market_5y.db"
    with zipfile.ZipFile(archive) as bundle:
        if bundle.namelist() != [db.name] or bundle.getinfo(db.name).file_size != manifest["database_size_bytes"]:
            raise ValueError("Unexpected SQLite archive contents")
        with bundle.open(db.name) as source, db.open("wb") as output:
            shutil.copyfileobj(source, output)
    verify(db, manifest["database_size_bytes"], manifest["database_sha256"])
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        if conn.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("SQLite integrity check failed")
        if conn.execute("SELECT max(date) FROM daily_bars").fetchone() != (expected_date,):
            raise ValueError("SQLite date does not match the publication")
    return db
