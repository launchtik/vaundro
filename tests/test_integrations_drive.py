"""Google Drive import (app/integrations/drive.py, master plan step 71d). Google is never called: the sender is faked."""
import json
import uuid
from urllib.parse import parse_qs, urlsplit

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.integrations import drive
from app.models import AuditEvent, Transcript
from tests.helpers import make_docx, make_project
from tests.test_auth import add_member
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401

VTT = b"WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n<v Mina>Setup took three weeks for us.\n"
FILES = [{"id": "vtt1", "name": "Mina call.vtt", "mimeType": "text/vtt", "modifiedTime": "2026-12-01T10:00:00Z"},
         {"id": "doc1", "name": "Ben interview", "mimeType": drive.GDOC, "modifiedTime": "2026-12-02T10:00:00Z"}]


@pytest.fixture
def google(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "google_client_id", "client-123.apps.googleusercontent.com")
    monkeypatch.setattr(s, "google_client_secret", SecretStr("google-test-secret"))
    monkeypatch.setattr(s, "secret_key", SecretStr("drive-test-secret"))
    out = {"calls": []}

    def fake(method, url, headers, body=None):
        out["calls"].append((method, url, headers, body))
        if url == drive.TOKEN:
            return 200, json.dumps({"access_token": "ya29.TOKEN"}).encode()
        assert headers["Authorization"] == "Bearer ya29.TOKEN"
        path = urlsplit(url).path.removeprefix("/drive/v3/files")
        if path == "":
            return 200, json.dumps({"files": FILES}).encode()
        fid = path.strip("/").split("/")[0]
        f = next(f for f in FILES if f["id"] == fid)
        if "alt=media" in url:
            return 200, VTT
        if path.endswith("/export"):
            return 200, make_docx(["Ben: We set it up in an afternoon."])
        return 200, json.dumps({"name": f["name"], "mimeType": f["mimeType"]}).encode()

    monkeypatch.setattr(drive, "_sender", lambda: fake)
    return out


def _connect(client, pid):
    r = client.get(f"/p/{pid}/drive", follow_redirects=False)
    assert r.status_code == 303
    to = urlsplit(r.headers["location"])
    assert to.netloc == "accounts.google.com"
    q = parse_qs(to.query)
    assert q["scope"] == [drive.SCOPE] and q["redirect_uri"][0].endswith(drive.CALLBACK)
    r = client.get(drive.CALLBACK, params={"code": "abc", "state": q["state"][0]}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/p/{pid}/drive"
    return r


def test_off_until_the_server_has_a_google_client(client):
    _, proj = make_project(client, "No Drive")
    assert client.get(f"/p/{proj['id']}/drive").status_code == 404
    assert "Import from Google Drive" not in client.get(f"/p/{proj['id']}").text


def test_import_from_drive(client, google):
    ws, proj = make_project(client, "Drive")
    pid = proj["id"]
    assert "Import from Google Drive" in client.get(f"/p/{pid}").text
    assert client.get(drive.CALLBACK, params={"code": "abc", "state": "forged"}).status_code == 400
    _connect(client, pid)
    cookie = client.cookies.get(drive.COOKIE)
    assert cookie and "ya29" not in cookie  # encrypted
    page = client.get(f"/p/{pid}/drive")
    assert "Mina call.vtt" in page.text and "Ben interview" in page.text
    r = client.post(f"/p/{pid}/drive", data={"file": ["vtt1", "doc1"]}, follow_redirects=False)
    assert r.status_code == 303 and "Added%202%20transcripts" in r.headers["location"]
    with SessionLocal() as db:
        titles = set(db.scalars(select(Transcript.title).where(Transcript.project_id == uuid.UUID(pid))))
        assert {"Mina call", "Ben interview"} <= titles
        assert db.scalars(select(AuditEvent).where(AuditEvent.action == "integration.drive_import",
                                                   AuditEvent.workspace_id == uuid.UUID(ws["id"]))).first()
    # the token is this person's only, and a strange file id never reaches Google
    with pytest.raises(drive.DriveError):
        drive.download("ya29.TOKEN", "../etc")
    assert drive.token_from(cookie, uuid.uuid4()) is None


def test_viewers_and_strangers_cannot(client, new_client, google):
    ws, proj = make_project(client, "Drive access")
    viewer = new_client()
    add_member(client, ws, viewer.email, "viewer")
    assert viewer.get(f"/p/{proj['id']}/drive", follow_redirects=False).status_code == 403
    assert new_client().get(f"/p/{proj['id']}/drive", follow_redirects=False).status_code == 404


def test_the_plan_gate(client, hosted, google):  # noqa: F811
    ws = new_ws(client)
    put_on_plan(client, ws["id"], plan="starter")
    proj = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "P"}).json()
    r = client.get(f"/p/{proj['id']}/drive", follow_redirects=False)
    assert "accounts.google.com" not in r.headers.get("location", "")
    assert google["calls"] == []
