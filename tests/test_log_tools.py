"""Filters and CSV download for the activity and transcript access logs (app/log_tools.py).

Billing feature "log_tools": Team and Business on the hosted service; every self-hosted server has them.
"""
import csv
import io
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select, text

from app.db import SessionLocal
from app.log_tools import LogFilter, _cell
from app.models import AuditEvent
from tests.helpers import make_project
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401


def rows_of(r):
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    return list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))


def add_event(ws_id, action, email, when=None, target=None):
    with SessionLocal() as db:
        ev = AuditEvent(workspace_id=ws_id, action=action, actor_email=email, target=target, details={})
        if when:
            ev.created_at = when
        db.add(ev)
        db.commit()


def test_filter_query_round_trip():
    f = LogFilter(who="dana", what="member.added", since=date(2026, 12, 1), until=date(2026, 12, 15))
    assert f.query == "who=dana&what=member.added&from=2026-12-01&to=2026-12-15" and f.active
    assert LogFilter().query == "" and not LogFilter().active


def test_csv_cells_never_start_a_formula():
    assert _cell("=HYPERLINK(1)") == "'=HYPERLINK(1)" and _cell("@x") == "'@x" and _cell("-1") == "'-1"
    assert _cell("dana@example.com") == "dana@example.com" and _cell(None) == ""


def test_self_hosted_filters_and_downloads_the_activity_log(client):
    ws, _ = make_project(client)
    old = datetime(2026, 1, 5, 12, tzinfo=timezone.utc)
    add_event(ws["id"], "member.added", "dana@example.com", when=old, target="ola@example.com")
    add_event(ws["id"], "member.removed", "dana@example.com", target="=cmd()")
    add_event(ws["id"], "member.added", "sam@example.com", target="kim@example.com")
    base = f"/w/{ws['slug']}/audit"

    page = client.get(base).text
    assert 'class="log-filter' in page and "Download the log as CSV" in page
    page = client.get(base, params={"who": "DANA", "what": "member.added"}).text
    assert "ola@example.com" in page and "kim@example.com" not in page and "=cmd()" not in page
    assert "Download these entries as CSV" in page and "who=DANA&amp;what=member.added" in page
    page = client.get(base, params={"from": "2026-01-05", "to": "2026-01-05"}).text
    assert "ola@example.com" in page and "kim@example.com" not in page
    assert "No entries match" in client.get(base, params={"who": "nobody-at-all"}).text
    # a bad date is ignored rather than an error
    assert client.get(base, params={"from": "yesterday"}).status_code == 200

    rows = rows_of(client.get(f"{base}.csv", params={"who": "dana"}))
    assert rows[0] == ["when_utc", "what", "action", "target", "who", "details", "ip"]
    assert [r[3] for r in rows[1:]] == ["'=cmd()", "ola@example.com"]  # newest first, formula defused
    # the download is itself in the log
    with SessionLocal() as db:
        ev = db.scalar(select(AuditEvent).where(AuditEvent.workspace_id == ws["id"], AuditEvent.action == "log.exported"))
    assert ev.target == "Activity log" and ev.details["entries"] == 2 and ev.details["filter"] == "who=dana"
    assert "Log downloaded as CSV" in client.get(base).text


def test_access_log_filters_by_how_and_keeps_the_transcript(client):
    ws, proj = make_project(client)
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts",
                    json={"title": "Call with Ola", "body": "Ola: hi"}).json()
    client.get(f"/p/{proj['id']}/t/{t['id']}")
    client.get(f"/api/v1/projects/{proj['id']}/transcripts/{t['id']}")
    base = f"/w/{ws['slug']}/access"
    page = client.get(base, params={"what": "web"}).text
    assert page.count("Call with Ola</a>") == 1
    rows = rows_of(client.get(f"{base}.csv"))
    assert rows[0] == ["when_utc", "transcript", "transcript_id", "who", "how", "ip"]
    assert sorted(r[4] for r in rows[1:]) == ["API", "web"]
    rows = rows_of(client.get(f"{base}.csv", params={"transcript": t["id"], "what": "API"}))
    assert len(rows) == 2 and rows[1][1] == "Call with Ola"
    page = client.get(base, params={"transcript": t["id"]}).text
    assert f"access.csv?transcript={t['id']}" in page


def test_only_owners(client, new_client):
    ws, _ = make_project(client)
    other = new_client()
    assert other.get(f"/w/{ws['slug']}/audit.csv").status_code in (403, 404)


def test_hosted_starter_gets_a_note_and_no_download(client, hosted):
    ws = new_ws(client)
    put_on_plan(client, ws["id"], plan="starter")
    add_event(ws["id"], "member.added", "dana@example.com", target="ola@example.com")
    add_event(ws["id"], "member.added", "sam@example.com", target="kim@example.com")
    page = client.get(f"/w/{ws['slug']}/audit", params={"who": "dana"}).text
    assert 'class="log-filter' not in page and "Team plan</span>" in page
    assert "kim@example.com" in page  # filters are ignored, nothing is hidden
    r = client.get(f"/w/{ws['slug']}/audit.csv", headers={"accept": "text/html"})
    assert r.status_code == 402 and "Billing" in r.text
    assert client.get(f"/w/{ws['slug']}/access.csv").status_code == 402


def test_hosted_team_has_them(client, hosted):
    ws = new_ws(client)
    put_on_plan(client, ws["id"], plan="team")
    page = client.get(f"/w/{ws['slug']}/audit").text
    assert 'class="log-filter' in page and "plan-note" not in page
    assert rows_of(client.get(f"/w/{ws['slug']}/audit.csv"))[0][0] == "when_utc"
    other = new_ws(client)  # the plan table shows while a workspace has no plan
    billing_page = client.get(f"/w/{other['slug']}/billing").text
    assert "Filters and CSV export for the activity and access logs" in billing_page
