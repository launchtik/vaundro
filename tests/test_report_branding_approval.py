"""Report branding (logo, colour, footer) and approval before publishing (step 77).

app/report_branding.py, app/report_review.py, app/report_settings_web.py. Hosted plan gating: both features are
Business only.
"""
import base64
import re
import zlib
import struct
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import report_branding
from app.db import SessionLocal
from app.models import AuditEvent, Report, ReportReviewer, ReportSettings, ReportVersion
from tests.test_billing import hosted, main_user_id, new_ws, put_on_plan  # noqa: F401
from tests.test_plan_features import end_plan
from tests.test_private_projects import join
from tests.test_report_collab import _anon, _report, _share, _turn_on, study  # noqa: F401


def _png(w=40, h=12, rgb=(26, 67, 212)) -> bytes:
    def chunk(kind, data):
        c = kind + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xffffffff)
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


SVG = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 30" width="120" height="30">'
       b'<rect width="30" height="30" fill="#1a43d4"/><text x="36" y="21" font-size="16">Northwind</text></svg>')


def _brand(client, ws, logo=None, **data):
    files = {"logo": logo} if logo else None
    return client.post(f"/w/{ws['slug']}/settings/report-branding", data=data, files=files, follow_redirects=False)


# --- branding -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [
    b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>',
    b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:x="http://www.w3.org/1999/xlink">'
    b'<image x:href="https://example.com/t.png"/></svg>',
    b'<!DOCTYPE svg [<!ENTITY x "y">]><svg xmlns="http://www.w3.org/2000/svg">&x;</svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg"><rect style="fill:url(https://example.com/a)"/></svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><p>hi</p></foreignObject></svg>',
    b'<html><body>not an svg</body></html>',
    b'GIF89a not allowed',
])
def test_unsafe_or_unknown_logos_are_refused(bad):
    with pytest.raises(report_branding.BrandError):
        report_branding.check_logo(bad)


def test_safe_logos_and_colours():
    assert report_branding.check_logo(_png()) == "image/png"
    assert report_branding.check_logo(SVG) == "image/svg+xml"
    assert report_branding.check_color("1A43D4") == "#1a43d4"
    with pytest.raises(report_branding.BrandError):
        report_branding.check_color("#ffee88")  # too light to read on white
    with pytest.raises(report_branding.BrandError):
        report_branding.check_color("blue")
    with pytest.raises(report_branding.BrandError):
        report_branding.check_logo(b"\x89PNG\r\n\x1a\n" + b"0" * (report_branding.LOGO_MAX + 1))


@pytest.mark.parametrize("logo", [("logo.png", _png(), "image/png"), ("logo.svg", SVG, "image/svg+xml")])
def test_branding_reaches_pdf_markdown_and_shared_page(app, client, study, new_client, logo):
    pid, rid, ws = study["pid"], study["rid"], study["ws"]
    plain = client.get(f"/p/{pid}/r/{rid}/pdf").content
    r = _brand(client, ws, logo=logo, color="#0b6e4f", footer="Prepared for Acme by Northwind Research")
    assert r.status_code == 303, r.text
    page = client.get(f"/w/{ws['slug']}/settings").text
    assert "Report branding" in page and "Prepared for Acme" in page and "data:image/" in page
    pdf = client.get(f"/p/{pid}/r/{rid}/pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert len(pdf.content) > len(plain)  # the logo and footer are drawn
    md = client.get(f"/p/{pid}/r/{rid}/md").text
    assert "*Prepared for Acme by Northwind Research*" in md
    _turn_on(client, ws)
    shared = _anon(app).get(_share(client, pid, rid)).text
    assert "--brand: #0b6e4f" in shared and "brand-logo" in shared and "Northwind Research" in shared
    with SessionLocal() as db:
        assert db.scalar(select(AuditEvent).where(AuditEvent.workspace_id == ws["id"],
                                                  AuditEvent.action == "report_settings.changed"))
    # only owners change it
    ed = new_client()
    join(ws["id"], ed.email, "editor")
    assert _brand(ed, ws, color="#000000").status_code == 403
    # removing the logo keeps the rest
    assert _brand(client, ws, remove_logo="on", color="#0b6e4f", footer="Acme").status_code == 303
    assert "brand-logo" not in _anon(app).get(_share(client, pid, rid)).text


def _saved(ws_id):
    with SessionLocal() as db:
        return db.get(ReportSettings, ws_id)


def test_bad_branding_is_refused_with_a_reason(client, study):
    ws = study["ws"]
    r = client.post(f"/w/{ws['slug']}/settings/report-branding", data={},
                    files={"logo": ("x.svg", b'<svg xmlns="http://www.w3.org/2000/svg" onload="x()"/>',
                                    "image/svg+xml")})
    assert "SVG" in r.text and _saved(ws["id"]) is None
    r = client.post(f"/w/{ws['slug']}/settings/report-branding", data={"color": "#fefefe"})
    assert "dark" in r.text.lower() and _saved(ws["id"]) is None


# --- approval -------------------------------------------------------------------------------------------

def _approval(client, ws, *reviewers, on=True):
    data = {"reviewer": list(reviewers)}
    if on:
        data["on"] = "on"
    return client.post(f"/w/{ws['slug']}/settings/report-approval", data=data, follow_redirects=False)


def _published(rid):
    with SessionLocal() as db:
        return db.get(Report, rid).published_at is not None


def _notes(rid):
    with SessionLocal() as db:
        return [v.note for v in db.scalars(select(ReportVersion).where(ReportVersion.report_id == rid)) if v.note]


def test_approval_blocks_publish_and_sharing_until_approved_and_resets_on_edit(app, client, study, new_client):
    pid, rid, ws = study["pid"], study["rid"], study["ws"]
    _turn_on(client, ws)
    old_link = _share(client, pid, rid)  # made before approval was turned on
    rv = new_client()
    rv_id = join(ws["id"], rv.email, "viewer")
    _approval(client, ws)  # on needs a reviewer
    assert _saved(ws["id"]) is None or not _saved(ws["id"]).approval_on
    assert _approval(client, ws, rv_id).status_code == 303

    page = client.get(f"/p/{pid}/r/{rid}").text
    assert "Waiting for approval" in page and "Approve this version" not in page
    client.post(f"/p/{pid}/r/{rid}/publish", data={"published": "on"})
    assert not _published(rid)
    assert client.post(f"/p/{pid}/r/{rid}/share", data={}).status_code == 400
    assert _anon(app).get(old_link).status_code == 404

    # only a named reviewer approves
    assert client.post(f"/p/{pid}/r/{rid}/approve").status_code == 403
    assert "Approve this version" in rv.get(f"/p/{pid}/r/{rid}").text
    assert rv.post(f"/p/{pid}/r/{rid}/approve", follow_redirects=False).status_code == 303
    assert "Approved" in client.get(f"/p/{pid}/r/{rid}").text
    assert _anon(app).get(old_link).status_code == 200
    client.post(f"/p/{pid}/r/{rid}/publish", data={"published": "on"})
    assert _published(rid)
    new_link = _share(client, pid, rid)

    # any edit sends it back to review
    client.post(f"/p/{pid}/r/{rid}/edit", data={"title": "Onboarding readout", "summary": "Import is very slow.",
                                                 "objectives": "Learn why."})
    with SessionLocal() as db:
        assert db.get(Report, rid).approved_at is None
        actions = set(db.scalars(select(AuditEvent.action).where(AuditEvent.workspace_id == ws["id"])))
    assert {"report.approved", "report.review_reset"} <= actions
    assert _anon(app).get(new_link).status_code == 404
    notes = _notes(rid)
    assert any(n.startswith("Approved by") for n in notes)
    assert any("Sent back to review" in n for n in notes)

    # approve again, then withdraw
    rv.post(f"/p/{pid}/r/{rid}/approve")
    assert _anon(app).get(new_link).status_code == 200
    rv.post(f"/p/{pid}/r/{rid}/withdraw")
    assert _anon(app).get(new_link).status_code == 404
    assert any(n.startswith("Approval withdrawn") for n in _notes(rid))

    # turning approval off lets links open again
    assert _approval(client, ws, on=False).status_code == 303
    assert _anon(app).get(new_link).status_code == 200


def test_saving_without_changes_keeps_the_approval(client, study, new_client):
    pid, rid, ws = study["pid"], study["rid"], study["ws"]
    rv = new_client()
    _approval(client, ws, join(ws["id"], rv.email, "editor"))
    rv.post(f"/p/{pid}/r/{rid}/approve")
    client.post(f"/p/{pid}/r/{rid}/edit", data={"title": "Onboarding readout", "summary": "Import is slow.",
                                                 "objectives": "Learn why."})
    with SessionLocal() as db:
        assert db.get(Report, rid).approved_at is not None


def test_approval_settings_need_an_owner_and_members(client, study, new_client):
    ws = study["ws"]
    ed = new_client()
    ed_id = join(ws["id"], ed.email, "editor")
    assert _approval(ed, ws, ed_id).status_code == 403
    _approval(client, ws, "00000000-0000-0000-0000-000000000000")
    with SessionLocal() as db:
        assert not db.scalars(select(ReportReviewer).where(ReportReviewer.workspace_id == ws["id"])).all()


def test_stranger_cannot_approve(client, study, new_client):
    stranger = new_client()
    assert stranger.post(f"/p/{study['pid']}/r/{study['rid']}/approve").status_code == 404


# --- hosted plans ---------------------------------------------------------------------------------------

def test_both_are_business_only(app, client, hosted):
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="team")
    _brand(client, ws, color="#0b6e4f")
    _approval(client, ws, str(main_user_id()))
    assert _saved(ws["id"]) is None
    later = datetime.now(timezone.utc) + timedelta(seconds=2)
    put_on_plan(client, ws["id"], plan="business", sid=sid, modified=later)
    assert _brand(client, ws, color="#0b6e4f", footer="Acme").status_code == 303
    assert _saved(ws["id"]).footer == "Acme"
    end_plan(client, ws["id"], sid, "business")
