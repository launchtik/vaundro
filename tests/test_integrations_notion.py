"""Notion export (app/integrations/notion.py, master plan step 71c). Notion is never called: the sender is faked."""
import uuid

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.integrations import notion
from app.models import AuditEvent, IntegrationSetting
from tests.test_auth import add_member
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401
from tests.test_reports import _make, built, study  # noqa: F401

TOKEN = "ntn_abcdefghijklmnopqrstuvwxyz0123SECRET"
PARENT = "https://www.notion.so/Research-0123456789abcdef0123456789abcdef"


@pytest.fixture
def sent(monkeypatch):
    out = {"calls": [], "answers": []}

    def fake(method, path, token, body):
        out["calls"].append({"method": method, "path": path, "token": token, "body": body})
        return out["answers"].pop(0) if out["answers"] else (200, {"id": "page-1", "url": "https://www.notion.so/page-1"})

    monkeypatch.setattr(notion, "_sender", lambda: fake)
    monkeypatch.setattr(get_settings(), "secret_key", SecretStr("notion-test-secret"))
    return out


def _connect(client, slug, token=TOKEN, parent=PARENT):
    return client.post(f"/w/{slug}/integrations/notion", data={"token": token, "parent": parent},
                       follow_redirects=False)


def _text(block):
    kind = block["type"]
    return "".join(t["text"]["content"] for t in block[kind]["rich_text"])


def test_page_ids():
    assert notion.page_id(PARENT) == "01234567-89ab-cdef-0123-456789abcdef"
    assert notion.page_id("01234567-89ab-cdef-0123-456789abcdef") == "01234567-89ab-cdef-0123-456789abcdef"
    with pytest.raises(notion.NotionError):
        notion.page_id("https://www.notion.so/no-id-here")


def test_export_makes_a_page_with_findings_and_quotes(client, study, built, sent):  # noqa: F811
    ws, pid, rid = study["ws"], study["pid"], built["rid"]
    page = f"/p/{pid}/r/{rid}"
    assert "Export to Notion" not in client.get(page).text  # not connected yet
    assert _connect(client, ws["slug"]).status_code == 303
    settings = client.get(f"/w/{ws['slug']}/integrations").text
    assert TOKEN not in settings and "…CRET" in settings
    with SessionLocal() as db:
        row = db.get(IntegrationSetting, (uuid.UUID(ws["id"]), "notion"))
        assert TOKEN not in row.secret_enc

    assert "Export to Notion" in client.get(page).text
    r = client.post(f"{page}/notion", follow_redirects=False)
    assert r.status_code == 303 and "Exported%20to%20Notion" in r.headers["location"]
    [call] = sent["calls"]
    assert call["token"] == TOKEN and call["path"] == "/pages"
    body = call["body"]
    assert body["parent"] == {"page_id": "01234567-89ab-cdef-0123-456789abcdef"}
    assert body["properties"]["title"]["title"][0]["text"]["content"] == "Onboarding readout"
    texts = [(b["type"], _text(b)) for b in body["children"]]
    assert ("heading_3", "1. Imports stall without an owner") in texts
    assert any(k == "quote" and "Setup took three weeks" in t for k, t in texts)
    with SessionLocal() as db:
        assert db.scalars(select(AuditEvent).where(AuditEvent.action == "integration.notion_export")).first()

    # a Notion error is shown, and long reports go in pieces of 100 blocks
    sent["answers"] = [(404, {"message": "Could not find page"})]
    r = client.post(f"{page}/notion", follow_redirects=False)
    assert "share%20that%20page" in r.headers["location"]


def test_long_reports_are_sent_in_pieces(client, study, built, sent, monkeypatch):  # noqa: F811
    monkeypatch.setattr(notion, "blocks", lambda md: [notion._block("paragraph", str(i)) for i in range(250)])
    _connect(client, study["ws"]["slug"])
    client.post(f"/p/{study['pid']}/r/{built['rid']}/notion")
    assert [(c["method"], c["path"], len(c["body"]["children"])) for c in sent["calls"]] == [
        ("POST", "/pages", 100), ("PATCH", "/blocks/page-1/children", 100), ("PATCH", "/blocks/page-1/children", 50)]


def test_owners_only_and_bad_input(client, study, built, new_client, sent):  # noqa: F811
    ws = study["ws"]
    ed = new_client()
    add_member(client, ws, ed.email, "editor")
    assert _connect(ed, ws["slug"]).status_code == 403
    assert ed.post(f"/p/{study['pid']}/r/{built['rid']}/notion").status_code == 403
    assert "Export to Notion" not in ed.get(f"/p/{study['pid']}/r/{built['rid']}").text
    assert "look like a Notion integration token" in _connect(client, ws["slug"], token="short").text
    assert "32-character id" in _connect(client, ws["slug"], parent="nope").text
    assert client.post(f"/w/{ws['slug']}/integrations/notion/remove", follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        assert db.get(IntegrationSetting, (uuid.UUID(ws["id"]), "notion")) is None
    assert sent["calls"] == []


def test_the_plan_gate(client, hosted, sent):  # noqa: F811
    ws = new_ws(client)
    put_on_plan(client, ws["id"], plan="starter")
    assert "Not%20saved" in _connect(client, ws["slug"]).headers["location"]
    proj = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "P"}).json()
    rid = _make(client, proj["id"], "Gated")
    r = client.post(f"/p/{proj['id']}/r/{rid}/notion", follow_redirects=False)
    assert r.status_code == 303 and sent["calls"] == []


def test_export_waits_for_approval(client, study, built, sent, new_client):  # noqa: F811
    from tests.test_private_projects import join
    from tests.test_report_branding_approval import _approval
    ws, pid, rid = study["ws"], study["pid"], built["rid"]
    _connect(client, ws["slug"])
    rv = new_client()
    _approval(client, ws, join(ws["id"], rv.email, "viewer"))
    r = client.post(f"/p/{pid}/r/{rid}/notion", follow_redirects=False)
    assert "needs%20a%20reviewer" in r.headers["location"] and not sent["calls"]
    rv.post(f"/p/{pid}/r/{rid}/approve")
    client.post(f"/p/{pid}/r/{rid}/notion")
    assert len(sent["calls"]) == 1
