"""End-to-end customer journeys (master plan step 21a): eleven paths a customer takes through Vaundro, each walked
from start to finish through the same pages and API calls the browser uses.

These are the permanent regression net for the hosted service: one test per journey, written as the story a
customer lives through, so a red journey says which customer path broke. The finer rules each journey touches
are tested in their own files; these tests check that the steps still join up.

Outside services are always stand-ins: Polar is a fake that records requests and its webhooks are signed like the
real ones (never a real card), the AI provider is FakeProvider, transcription uses a fake speech model on a tiny
generated recording, email goes to the in-memory outbox and backups go to a fake S3 bucket on this machine.

A journey, or the part of one, whose feature isn't built yet is skipped with the reason, never faked.
The same journeys in a real browser live in tests/browser/ (they run in CI, see .github/workflows/browser.yml).
"""
import io
import math
import re
import struct
import uuid
import wave
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import select, text

from app import backups, restore
from app.ai import providers
from app.config import get_settings
from app.db import SessionLocal
from app.models import TranscriptionJob, User
from app.transcription import engine, jobs
from tests.conftest import ORIGIN
from tests.test_backup_restore import bucket_env, needs_tools, scratch_db  # noqa: F401 - fixtures
from tests.test_backups import _settings, clean, key, s3  # noqa: F401 - fixtures
from tests.test_billing import hosted, main_user_id, new_ws  # noqa: F401 - fixture
from tests.test_billing_lifecycle import Sub, export_ok, plan_state, research_counts, write
from tests.test_email import link_in, mail_on  # noqa: F401 - fixture
from tests.test_transcription import FakeTranscriber

ROOT = Path(__file__).resolve().parent.parent


def fresh(app):
    """A new browser: no cookies, sends Origin on posts like a real one."""
    from fastapi.testclient import TestClient
    return TestClient(app, headers=ORIGIN)


def flash(r) -> str:
    """The notice a redirect carries to the next page (?msg=...), decoded."""
    from urllib.parse import parse_qs, urlparse
    return parse_qs(urlparse(r.headers.get("location", "")).query).get("msg", [""])[0]


def new_project(c, workspace="Journey", project="Study"):
    """Make a workspace and a project the way the web pages do; returns (workspace slug, project id)."""
    r = c.post("/workspaces", data={"name": f"{workspace} {uuid.uuid4().hex[:6]}"}, follow_redirects=False)
    assert r.status_code == 303, r.text
    slug = r.headers["location"].split("/w/", 1)[1].split("?", 1)[0]
    r = c.post(f"/w/{slug}/projects", data={"name": project}, follow_redirects=False)
    assert r.status_code == 303, r.text
    pid = r.headers["location"].split("/p/", 1)[1].split("?", 1)[0]
    return slug, pid


def paste(c, pid, title, body, participant=None):
    r = c.post(f"/api/v1/projects/{pid}/transcripts", json={"title": title, "body": body, "participant": participant})
    assert r.status_code == 201, r.text
    return r.json()


def select_text(c, pid, tid, body, phrase, **extra):
    """What transcript.js sends when someone selects words and saves a highlight."""
    s = body.index(phrase)
    r = c.post(f"/p/{pid}/t/{tid}/highlights", json={"start": s, "end": s + len(phrase), **extra})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def found_at(page: str) -> int:
    """Character offset in the transcript text where the passage marked id="found" starts."""
    import html
    inner = page.split('class="body', 1)[1].split(">", 1)[1]
    before = inner.split('id="found"', 1)[0].rsplit("<span", 1)[0]
    return len(html.unescape(re.sub(r"<[^>]+>", "", before)))


def uid_of(email):
    with SessionLocal() as db:
        return str(db.scalar(select(User.id).where(User.email == email)))


INTERVIEW = ("Interviewer: How do you get paid by new clients?\n"
             "Priya: The first invoice is the scary one. I chase it by phone every single time.\n"
             "Interviewer: What would help?\n"
             "Priya: A reminder that goes out by itself, so I never have to be the bad guy.")


# --- 1. sign-up, then verification, then first project --------------------------------------------------------------

def test_journey_01_signup_verify_first_project(client, mail_on, monkeypatch):
    monkeypatch.setattr(get_settings(), "allow_signup", True)
    email = f"newcomer-{uuid.uuid4().hex[:8]}@example.com"
    with fresh(client.app) as c:
        assert c.get("/signup").status_code == 200
        r = c.post("/signup", data={"email": email, "name": "Newcomer", "password": "a long enough password"},
                   follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/confirm-email"
        # before the address is confirmed nothing else opens
        assert c.get("/", follow_redirects=False).headers["location"] == "/confirm-email"
        r = c.post("/workspaces", data={"name": "Too early"}, follow_redirects=False)
        assert r.headers.get("location") == "/confirm-email", r.status_code
        assert c.get("/api/v1/workspaces").status_code == 403

        # the email arrives, the link confirms the address
        assert [m.to for m in mail_on] == [email]
        r = c.get(link_in(mail_on[0], "confirm"), follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/?")
        assert "confirmed" in flash(r)

        # first workspace and first project
        slug, pid = new_project(c, "My research", "Invoicing interviews")
        assert "Invoicing interviews" in c.get(f"/w/{slug}").text
        page = c.get(f"/p/{pid}")
        assert page.status_code == 200 and "Invoicing interviews" in page.text
        me = c.get("/api/v1/me").json()
        assert me["email"] == email and [w["role"] for w in me["workspaces"]] == ["owner"]
        # and the new account can sign in again later
    with fresh(client.app) as again:
        r = again.post("/login", data={"email": email, "password": "a long enough password"}, follow_redirects=False)
        assert r.status_code == 303 and again.get(f"/p/{pid}").status_code == 200


# --- 2. upload, then highlight, then tag, then search ---------------------------------------------------------------

def test_journey_02_upload_highlight_tag_search(client):
    slug, pid = new_project(client)
    vtt = ("WEBVTT\n\n00:00:01.000 --> 00:00:05.000\n<v Interviewer>How do you share findings?\n\n"
           "00:00:06.000 --> 00:00:12.000\n<v Jonas>We paste quotes into a spreadsheet nobody opens.\n")
    r = client.post(f"/p/{pid}/transcripts/upload", files=[("files", ("jonas-call.vtt", vtt.encode(), "text/vtt"))],
                    follow_redirects=False)
    assert r.status_code == 303 and "Added 1 transcript" in flash(r)
    (t,) = client.get(f"/api/v1/projects/{pid}/transcripts").json()
    body = client.get(f"/api/v1/projects/{pid}/transcripts/{t['id']}").json()["body"]
    assert "spreadsheet nobody opens" in client.get(f"/p/{pid}/t/{t['id']}").text

    # select words in the transcript, save with a new tag (what transcript.js posts)
    hid = select_text(client, pid, t["id"], body, "a spreadsheet nobody opens", new_tags=["Sharing pain"],
                      note="Quotes die in spreadsheets")
    # tag it again from the highlight's own form
    r = client.post(f"/p/{pid}/h/{hid}/tag", data={"name": "Spreadsheets"}, follow_redirects=False)
    assert r.status_code == 303
    (h,) = client.get(f"/api/v1/projects/{pid}/highlights").json()
    assert h["text"] == "a spreadsheet nobody opens" and h["note"] == "Quotes die in spreadsheets"
    assert sorted(tag["name"] for tag in h["tags"]) == ["Sharing pain", "Spreadsheets"]
    assert h["start_ms"] == 6000  # the cue's time came along

    # find it again: project search, workspace search, the API, and the tag filter
    assert f"/p/{pid}/t/{t['id']}" in client.get(f"/p/{pid}/search", params={"q": "spreadsheet"}).text
    assert f"/p/{pid}/t/{t['id']}" in client.get(f"/w/{slug}/search", params={"q": "spreadsheet"}).text
    hits = client.get(f"/api/v1/projects/{pid}/search", params={"q": "spreadsheet"}).json()
    assert {(x["kind"], x["id"]) for x in hits} >= {("highlight", hid), ("transcript", t["id"])}
    tag_id = next(tag["id"] for tag in h["tags"] if tag["name"] == "Sharing pain")
    listed = client.get(f"/api/v1/projects/{pid}/highlights", params={"tag_id": tag_id}).json()
    assert [x["id"] for x in listed] == [hid]
    assert "a spreadsheet nobody opens" in client.get(f"/p/{pid}/highlights").text


# --- 3. recording, then transcription, then correction --------------------------------------------------------------

def tiny_wav(seconds=1.0, rate=16000) -> bytes:
    """A one-second 440 Hz tone: a real recording file, a few kilobytes, made here so no fixture file is needed."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
                               for i in range(int(seconds * rate))))
    return buf.getvalue()


def _have_audio_decoder():
    try:
        import av  # noqa: F401
        import numpy  # noqa: F401
        return True
    except ImportError:
        return False


@pytest.fixture
def transcription_on(monkeypatch):
    """Transcription on, with a fake speech model. Where the speech libraries are installed (CI installs them) the
    tiny recording is really decoded; elsewhere decoding is skipped and the fake model gets silence."""
    monkeypatch.setattr(get_settings(), "transcribe", "worker")
    if not _have_audio_decoder():
        monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: [0.0] * 16000)
    with SessionLocal() as db:  # the worker takes the oldest waiting recording, whoever's it is
        db.execute(text("DELETE FROM transcription_jobs"))
        db.commit()
    yield
    with SessionLocal() as db:  # leave no worker behind: other tests check the "nothing is transcribing" notice
        db.execute(text("DELETE FROM transcription_workers WHERE id = 'journey-worker'"))
        db.commit()


def test_journey_03_recording_transcription_correction(client, transcription_on):
    slug, pid = new_project(client)
    wav = tiny_wav()
    assert len(wav) < 40_000
    r = client.post(f"/p/{pid}/recordings", files={"file": ("call with ola.wav", wav, "audio/wav")},
                    data={"speakers": "2", "participant": "Ola"}, follow_redirects=False)
    assert r.status_code == 303 and "#recordings" in r.headers["location"]
    (queued,) = client.get(f"/p/{pid}/recordings.json").json()["jobs"]
    assert queued["status"] == "queued"

    fake = FakeTranscriber()
    worker = jobs.Worker(transcriber_factory=lambda model, language: fake, worker_id="journey-worker")
    assert worker.run_once() is True
    with SessionLocal() as db:
        job = db.get(TranscriptionJob, uuid.UUID(queued["id"]))
        assert job.status == "done", job.error
        tid = str(job.transcript_id)
    assert client.get(f"/p/{pid}/recordings.json").json()["jobs"] == []  # the recording itself is gone
    t = client.get(f"/api/v1/projects/{pid}/transcripts/{tid}").json()
    assert t["source"] == "audio" and t["participant"] == "Ola"
    assert "Mostly in slides on Friday." in t["body"]

    # highlight something, then fix a misheard line and name the speakers
    body = t["body"]
    hid = select_text(client, pid, tid, body, "Nobody reads them")
    page = client.get(f"/p/{pid}/t/{tid}/correct").text
    assert "Hard to make out: <mark>slides</mark>" in page
    r = client.post(f"/p/{pid}/t/{tid}/lines/1", data={"text": "Mostly in a slide deck on Fridays. Nobody reads them though.",
                                                       "speaker": "Speaker 2"}, follow_redirects=False)
    assert r.status_code == 303
    r = client.post(f"/p/{pid}/t/{tid}/speakers", data={"old": "Speaker 2", "new": "Ola"}, follow_redirects=False)
    assert r.status_code == 303
    t = client.get(f"/api/v1/projects/{pid}/transcripts/{tid}").json()
    assert "Ola: Mostly in a slide deck on Fridays. Nobody reads them though." in t["body"]
    h = next(x for x in client.get(f"/api/v1/projects/{pid}/highlights").json() if x["id"] == hid)
    assert t["body"][h["start_offset"]:h["end_offset"]] == "Nobody reads them"  # the highlight followed its words
    hits = client.get(f"/api/v1/projects/{pid}/search", params={"q": "deck"}).json()
    assert any(x.get("transcript_id") == tid for x in hits)


# --- 4. AI answer, then citation, then source transcript ------------------------------------------------------------

@pytest.fixture
def fake_ai():
    providers.set_provider_override(lambda db, ws_id: providers.FakeProvider())
    yield
    providers.set_provider_override(None)


@pytest.fixture
def answered(client, fake_ai):
    slug, pid = new_project(client)
    t = paste(client, pid, "Priya call", INTERVIEW, "Priya")
    r = client.post(f"/p/{pid}/ai/ask", data={"question": "What do they say about invoice reminders?"},
                    follow_redirects=False)
    assert r.status_code == 303 and "/ai?r=" in r.headers["location"], flash(r)
    rid = r.headers["location"].split("?r=", 1)[1].split("#", 1)[0]
    return pid, t, rid


def test_journey_04_ai_answer_citation_source(client, answered):
    pid, t, rid = answered
    page = client.get(f"/p/{pid}/ai", params={"r": rid}).text
    (ans,) = [a for a in client.get(f"/api/v1/projects/{pid}/ai/results", params={"kind": "answer"}).json()
              if a["id"] == rid]
    res = ans["result"]
    assert "[1]" in res["answer"] and res["citations"]
    c = res["citations"][0]
    assert c["verified"] and c["transcript_id"] == t["id"]
    assert c["quote"] in page  # the quote shows under the answer
    assert f"/p/{pid}/t/{t['id']}" in page  # with a way to its interview
    # the source transcript holds those exact words at those offsets, and opens marked there
    body = client.get(f"/api/v1/projects/{pid}/transcripts/{t['id']}").json()["body"]
    assert body[c["start_offset"]:c["end_offset"]] == c["quote"]
    src = client.get(f"/p/{pid}/t/{t['id']}", params={"at": f"{c['start_offset']}-{c['end_offset']}"}).text
    assert 'id="found"' in src and found_at(src) == c["start_offset"]


@pytest.mark.skipif(not (ROOT / "app" / "citations.py").exists(),
                    reason="citation navigation (open the transcript at a cited quote from the answer) is PR 80, "
                           "not merged yet")
def test_journey_04_citation_link_opens_the_quote(client, answered):
    pid, t, rid = answered
    (ans,) = [a for a in client.get(f"/api/v1/projects/{pid}/ai/results", params={"kind": "answer"}).json()
              if a["id"] == rid]
    c = ans["result"]["citations"][0]
    page = client.get(f"/p/{pid}/ai").text
    assert f'href="/p/{pid}/t/{t["id"]}?cite={rid}.1#found"' in page
    src = client.get(f"/p/{pid}/t/{t['id']}", params={"cite": f"{rid}.1"}).text
    assert found_at(src) == c["start_offset"]
    assert f'href="/p/{pid}/ai?r={rid}#ref-{rid}-1">Back to the answer' in src


# --- 5. invite, then accept, then collaborate -----------------------------------------------------------------------

def test_journey_05_invite_accept_collaborate(client):
    slug, pid = new_project(client, "Team research")
    t = paste(client, pid, "Priya call", INTERVIEW)
    email = f"colleague-{uuid.uuid4().hex[:8]}@example.com"
    r = client.post(f"/w/{slug}/members/invite", data={"email": email, "role": "editor"})
    assert r.status_code == 200
    link = re.search(r"http://testserver(/invite/[\w-]+)", r.text).group(1)
    assert email in client.get(f"/w/{slug}/members").text  # the invite waits on the members page

    with fresh(client.app) as colleague:
        assert email in colleague.get(link).text
        r = colleague.post("/signup", data={"email": email, "name": "Colleague", "password": "colleague password",
                                            "invite": link.rsplit("/", 1)[1]}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == f"/w/{slug}"
        assert [(w["slug"], w["role"]) for w in colleague.get("/api/v1/me").json()["workspaces"]] == [(slug, "editor")]
        assert fresh(client.app).get(link).status_code == 404  # the link works once

        # the colleague works in the owner's project
        body = colleague.get(f"/api/v1/projects/{pid}/transcripts/{t['id']}").json()["body"]
        hid = select_text(colleague, pid, t["id"], body, "I chase it by phone every single time",
                          new_tags=["Late payments"])
        colleague_paste = paste(colleague, pid, "Second call", "Sam: We send invoices from a spreadsheet.")

    # and the owner sees their work straight away
    mine = client.get(f"/api/v1/projects/{pid}/highlights").json()
    assert [h["id"] for h in mine] == [hid] and mine[0]["tags"][0]["name"] == "Late payments"
    assert "Second call" in client.get(f"/p/{pid}").text
    assert colleague_paste["id"] in {x["id"] for x in client.get(f"/api/v1/projects/{pid}/transcripts").json()}
    members = client.get(f"/w/{slug}/members").text
    assert email in members
    # the owner can take the access away again
    r = client.post(f"/w/{slug}/members/{uid_of(email)}/remove", follow_redirects=False)
    assert r.status_code == 303
    with fresh(client.app) as back:
        back.post("/login", data={"email": email, "password": "colleague password"})
        assert back.get(f"/p/{pid}").status_code == 404  # removed: not even a hint the project exists


# --- 6. private project, then permission restriction ----------------------------------------------------------------

SECRET = "zanzibarquokka"


def test_journey_06_private_project_restricts_access(client, new_client):
    slug, open_pid = new_project(client, "Agency", "Open study")
    r = client.post(f"/w/{slug}/projects", data={"name": "Client X study"}, follow_redirects=False)
    secret_pid = r.headers["location"].split("/p/", 1)[1].split("?", 1)[0]
    t = paste(client, secret_pid, f"Interview about {SECRET}", f"We talked about {SECRET} at length.")

    on_it, off_it = new_client(), new_client()
    for person in (on_it, off_it):  # people who already have an account are added straight away
        r = client.post(f"/w/{slug}/members/invite", data={"email": person.email, "role": "editor"},
                        follow_redirects=False)
        assert f"Added {person.email} as editor" in flash(r)
    assert on_it.get(f"/p/{secret_pid}").status_code == 200  # shared with the whole workspace at first

    r = client.post(f"/p/{secret_pid}/private", follow_redirects=False)
    assert r.status_code == 303
    r = client.post(f"/p/{secret_pid}/people", data={"user_id": uid_of(on_it.email)}, follow_redirects=False)
    assert r.status_code == 303

    def sees(c):
        ws_page = c.get(f"/w/{slug}").text
        return {
            "page": c.get(f"/p/{secret_pid}").status_code == 200,
            "transcript": c.get(f"/p/{secret_pid}/t/{t['id']}").status_code == 200,
            "listing": "Client X study" in ws_page,
            "search": f"/p/{secret_pid}/t/" in c.get(f"/w/{slug}/search", params={"q": SECRET}).text,
            "api": c.get(f"/api/v1/projects/{secret_pid}/transcripts").status_code == 200,
        }

    assert all(sees(client).values())
    assert all(sees(on_it).values())
    assert not any(sees(off_it).values())
    assert off_it.get(f"/p/{secret_pid}").status_code == 404  # no hint the project exists
    assert off_it.get(f"/p/{open_pid}").status_code == 200  # the rest of the workspace is unchanged
    assert off_it.post(f"/api/v1/projects/{secret_pid}/transcripts",
                       json={"title": "x", "body": "y"}).status_code == 404

    # taking someone off the project hides it from them at once
    r = client.post(f"/p/{secret_pid}/people/{uid_of(on_it.email)}/remove", follow_redirects=False)
    assert r.status_code == 303
    assert not any(sees(on_it).values())
    # and showing it to the whole workspace again brings it back
    client.post(f"/p/{secret_pid}/shared", follow_redirects=False)
    assert all(sees(off_it).values())


# --- 7. report, then publish, then revoke ---------------------------------------------------------------------------

@pytest.fixture
def report(client):
    slug, pid = new_project(client)
    t = paste(client, pid, "Priya call", INTERVIEW, "Priya")
    body = t["body"]
    h1 = select_text(client, pid, t["id"], body, "I chase it by phone every single time")
    h2 = select_text(client, pid, t["id"], body, "A reminder that goes out by itself")
    r = client.post(f"/p/{pid}/reports", data={"title": "Getting paid readout"}, follow_redirects=False)
    assert r.status_code == 303, r.text
    rid = re.search(r"/r/([0-9a-f-]{36})", r.headers["location"]).group(1)
    client.post(f"/p/{pid}/r/{rid}/edit", data={"title": "Getting paid readout",
                                                 "summary": "The first invoice is where owners feel exposed."})
    r = client.post(f"/p/{pid}/r/{rid}/findings", data={"title": "Chasing payment is personal"}, follow_redirects=False)
    fid = r.headers["location"].split("#f-")[1]
    client.post(f"/p/{pid}/r/{rid}/quotes", data={"h": [h1, h2], "to": fid, "stance": "supports"})
    return pid, rid, t


def test_journey_07_report_build_and_pdf(client, report):
    pid, rid, t = report
    page = client.get(f"/p/{pid}/r/{rid}").text
    for words in ("Getting paid readout", "The first invoice is where owners feel exposed.",
                  "Chasing payment is personal", "I chase it by phone every single time",
                  "2 highlights · 1 interview · 1 participant"):
        assert words in page
    assert re.search(rf'href="/p/{pid}/t/{t["id"]}\?at=\d+-\d+#found"', page)  # each quote leads to its interview
    pdf = client.get(f"/p/{pid}/r/{rid}/pdf")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF") and len(pdf.content) > 1000


@pytest.mark.skip(reason="publishing a report outside the workspace and revoking the link aren't built yet "
                         "(app/reports.py: no outside sharing). Journey 7 covers building the report and its PDF.")
def test_journey_07_report_publish_then_revoke(client, report):
    raise AssertionError("write this when report sharing lands")


# --- 8. trial, then payment, then renewal ---------------------------------------------------------------------------

def test_journey_08_trial_payment_renewal(client, hosted, monkeypatch):
    from datetime import datetime, timedelta, timezone
    monkeypatch.setattr(get_settings(), "hosted_trial_days", 14)
    r = client.post("/workspaces", data={"name": f"Trial {uuid.uuid4().hex[:6]}"}, follow_redirects=False)
    slug = r.headers["location"].split("/w/", 1)[1].split("?", 1)[0]
    ws_id = next(w["id"] for w in client.get("/api/v1/workspaces").json() if w["slug"] == slug)

    # the trial: everything works, and the page says until when
    assert "Free trial until" in client.get(f"/w/{slug}").text
    p = write(client, ws_id, "Trial study")
    assert p.status_code == 201
    paste(client, p.json()["id"], "Trial call", INTERVIEW)

    # payment: the owner picks Team and is sent to Polar's (sandbox) checkout
    r = client.post(f"/w/{slug}/billing/checkout", data={"plan": "team"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "https://sandbox.polar.sh/checkout/chk_1"
    assert hosted[-1][3]["metadata"]["vaundro_workspace_id"] == ws_id
    sub = Sub(client, ws_id, "team")
    sub.send("incomplete")  # Polar reports the checkout before the card goes through
    assert plan_state(ws_id).status == "trial"
    sub.send("active")
    st = plan_state(ws_id)
    assert (st.status, st.plan.key, st.writable) == ("active", "team", True)
    billing_page = client.get(f"/w/{slug}/billing").text
    assert "Team" in billing_page and "Manage billing" in billing_page

    # renewal: Polar reports the next period; the workspace carries on with nothing lost
    counts = research_counts(ws_id)
    sub.start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1)
    sub.send("active", period_start=sub.start)
    st = plan_state(ws_id)
    assert st.status == "active" and st.writable
    assert research_counts(ws_id) == counts
    assert write(client, ws_id, "After renewal").status_code == 201
    sub.end()


# --- 9. upgrade, then downgrade, then cancellation ------------------------------------------------------------------

def test_journey_09_upgrade_downgrade_cancel(client, hosted, new_client):
    ws = new_ws(client)
    sub = Sub(client, ws["id"], "starter")
    sub.send("active")
    assert plan_state(ws["id"]).plan.key == "starter"
    p = write(client, ws["id"], "Study").json()
    paste(client, p["id"], "Call", INTERVIEW)

    # upgrade to Team: room for more editors and private projects
    sub.send("active", plan="team")
    assert plan_state(ws["id"]).plan.key == "team"
    editors = [new_client() for _ in range(4)]
    for e in editors:
        r = client.post(f"/w/{ws['slug']}/members/invite", data={"email": e.email, "role": "editor"},
                        follow_redirects=False)
        assert f"Added {e.email} as editor" in flash(r)
    assert client.post(f"/p/{p['id']}/private", follow_redirects=False).status_code == 303

    # downgrade to Starter with five editors: read-only until an owner picks who stays active
    sub.send("active", plan="starter")
    st = plan_state(ws["id"])
    assert st.status == "over_members" and not st.writable
    assert write(client, ws["id"], "Blocked").status_code == 402
    counts = research_counts(ws["id"])
    choose = client.get(f"/w/{ws['slug']}/billing/editors").text
    assert all(e.email in choose for e in editors)
    r = client.post(f"/w/{ws['slug']}/billing/editors", data={"keep": [uid_of(editors[0].email),
                                                                       uid_of(editors[1].email)]},
                    follow_redirects=False)
    assert r.status_code == 303
    st = plan_state(ws["id"])
    assert st.status == "active" and st.writable
    assert editors[3].post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "x"}).status_code == 403
    assert research_counts(ws["id"]) == counts  # nothing deleted by the downgrade

    # cancellation: works to the end of the period, then read-only with everything kept and exportable
    sub.send("active", cancel=True)
    st = plan_state(ws["id"])
    assert st.status == "ending" and st.writable
    sub.end()
    st = plan_state(ws["id"])
    assert st.status == "lapsed" and not st.writable
    assert write(client, ws["id"], "After the end").status_code == 402
    assert research_counts(ws["id"]) == counts
    assert any(n.endswith("project.json") for n in export_ok(client, ws["id"]))
    assert client.get(f"/w/{ws['slug']}/billing").text.count("Choose ") >= 3  # and a plan can be picked again


# --- 10. export, then delete, then re-import ------------------------------------------------------------------------

def test_journey_10_export_delete_reimport(client):
    slug, pid = new_project(client, "Moving house", "Invoicing study")
    t = paste(client, pid, "Priya call", INTERVIEW, "Priya")
    select_text(client, pid, t["id"], t["body"], "I chase it by phone every single time", new_tags=["Late payments"])
    select_text(client, pid, t["id"], t["body"], "A reminder that goes out by itself", new_tags=["Automation"])
    ws_id = next(w["id"] for w in client.get("/api/v1/workspaces").json() if w["slug"] == slug)

    # export: one zip with the transcripts, the highlights and their tags
    r = client.get(f"/w/{slug}/export")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    r_export = r.content
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    txt = next(n for n in names if n.endswith(".txt") and "/transcripts/" in n)
    csv_name = next(n for n in names if n.endswith("highlights.csv"))
    assert z.read(txt).decode() == INTERVIEW
    assert "Late payments" in z.read(csv_name).decode()

    # delete the workspace: it and everything in it are gone
    r = client.post(f"/w/{slug}/delete", data={"confirm": slug}, follow_redirects=False)
    assert r.status_code == 303 and "Deleted" in flash(r)
    assert client.get(f"/w/{slug}").status_code == 404
    assert client.get(f"/api/v1/projects/{pid}/transcripts").status_code == 404
    assert all(w["id"] != ws_id for w in client.get("/api/v1/workspaces").json())

    # re-import: a new, empty workspace loads the whole export in one step from its settings
    r = client.post("/workspaces", data={"name": f"New home {uuid.uuid4().hex[:6]}"}, follow_redirects=False)
    slug2 = r.headers["location"].split("/w/", 1)[1].split("?", 1)[0]
    page = client.get(f"/w/{slug2}/settings").text
    assert f'action="/w/{slug2}/import"' in page
    upload = {"file": ("export.zip", r_export, "application/zip")}
    r = client.post(f"/w/{slug2}/import", data={"action": "check"}, files=upload)
    assert r.status_code == 200 and "Ready to import" in r.text and "Nothing has been written yet" in r.text
    r = client.post(f"/w/{slug2}/import", data={"action": "import"}, files=upload)
    assert r.status_code == 200 and "Import done" in r.text, r.text

    # everything is back, under the same addresses as before
    (t2,) = client.get(f"/api/v1/projects/{pid}/transcripts").json()
    assert t2["id"] == t["id"]
    assert client.get(f"/api/v1/projects/{pid}/transcripts/{t['id']}").json()["body"] == INTERVIEW
    back = client.get(f"/api/v1/projects/{pid}/highlights").json()
    assert sorted(h["text"] for h in back) == ["A reminder that goes out by itself", "I chase it by phone every single time"]
    assert sorted(tag["name"] for h in back for tag in h["tags"]) == ["Automation", "Late payments"]
    assert all(h["transcript_id"] == t["id"] for h in back)
    assert client.get(f"/p/{pid}/t/{t['id']}").status_code == 200

    # importing again is refused: it never overwrites a workspace that has research in it
    r = client.post(f"/w/{slug2}/import", data={"action": "import"}, files=upload)
    assert r.status_code == 422 and "overwrites" in r.text


# --- 11. backup, then restore, then verification --------------------------------------------------------------------

MARKER = "quetzalbackupmarker"


@needs_tools
def test_journey_11_backup_restore_verify(client, clean, bucket_env, key, scratch_db, capsys):
    slug, pid = new_project(client, "Backed up", "Kept safe")
    t = paste(client, pid, f"Call about {MARKER}", f"Ines: Losing our {MARKER} notes would end us.", "Ines")
    select_text(client, pid, t["id"], t["body"], f"Losing our {MARKER} notes", new_tags=["Trust"])

    # the nightly copy: encrypted, uploaded, read back and checked
    with SessionLocal() as db:
        run = backups.run_once(db, _settings(bucket_env, key[1]))
    assert run.ok, run.error

    # restore the newest copy into an empty database with the operator's key
    assert restore.main(["--latest", "--identity", str(key[0]), "--into", scratch_db]) == 0
    out = capsys.readouterr().out
    assert "SHA-256 matches" in out and "Every table matches the copy's manifest." in out

    # verification: the restored database holds this journey's interview, highlight and tag
    env = restore.pg_env(scratch_db)
    rows = restore._psql(env, f"SELECT title, participant FROM transcripts WHERE body LIKE '%{MARKER}%'")
    assert [tuple(r) for r in rows] == [(f"Call about {MARKER}", "Ines")]
    rows = restore._psql(env, "SELECT h.text, t.name FROM highlights h JOIN highlight_tags ht ON ht.highlight_id = h.id "
                              f"JOIN tags t ON t.id = ht.tag_id WHERE h.text LIKE '%{MARKER}%'")
    assert [tuple(r) for r in rows] == [(f"Losing our {MARKER} notes", "Trust")]
    rows = restore._psql(env, f"SELECT count(*) FROM transcripts WHERE search @@ plainto_tsquery('english', '{MARKER}')")
    assert int(rows[0][0]) == 1  # search works on the restored copy too
