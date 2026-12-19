"""First run: the getting-started sheets carry a new team from an empty workspace to a first project, upload,
highlight and AI question (master plan item 35), and a sample project lets them try it before they have
interviews of their own."""
import uuid

from sqlalchemy import select

from app import auth
from app.db import SessionLocal
from app.models import AIResult, Project, Transcript, User, Workspace


def _ws(client, name):
    url = client.post("/workspaces", data={"name": name}, follow_redirects=False).headers["location"]
    return url, url.rsplit("/", 1)[1]


def _pid(url):
    return uuid.UUID(url.split("?")[0].rsplit("/", 1)[1])


def test_empty_workspace_offers_the_sample_project(client):
    ws_url, _ = _ws(client, "Onboarding empty")
    page = client.get(ws_url).text
    assert 'id="guide-2"' in page
    assert f'action="{ws_url}/sample-project"' in page and "Open a sample project" in page


def test_sample_project_has_the_six_interviews_and_no_highlights(client):
    ws_url, slug = _ws(client, "Onboarding sample")
    r = client.post(f"{ws_url}/sample-project", follow_redirects=False)
    assert r.status_code == 303
    pid = _pid(r.headers["location"])
    with SessionLocal() as db:
        p = db.get(Project, pid)
        assert p.name == "Sample study: invoicing interviews"
        assert db.get(Workspace, p.workspace_id).slug == slug
        titles = db.scalars(select(Transcript.title).where(Transcript.project_id == pid)).all()
    assert len(titles) == 6
    # Pressed again (a double click, or Back and again), it opens the same project instead of a second copy.
    again = client.post(f"{ws_url}/sample-project", follow_redirects=False)
    assert _pid(again.headers["location"]) == pid
    with SessionLocal() as db:
        assert db.scalar(select(Project.id).where(Project.workspace_id == p.workspace_id).limit(2).offset(1)) is None
    # Transcripts but no highlights yet: sheet 4 points at an interview to highlight in.
    page = client.get(f"/p/{pid}").text
    assert 'id="guide-4"' in page and "Next: highlight what people said." in page
    assert f'href="/p/{pid}/t/' in page[page.index('id="guide-4"'):]


def test_sheets_follow_the_project_from_upload_to_question(client):
    ws_url, _ = _ws(client, "Onboarding steps")
    p_url = client.post(f"{ws_url}/projects", data={"name": "Study"}, follow_redirects=False).headers["location"]
    page = client.get(p_url).text
    assert 'id="guide-3"' in page and "Open a sample project" in page
    client.post(f"{p_url}/transcripts/paste", data={"title": "Call with Ines", "body": "Ines: Invoices take me a whole day."})
    pid = _pid(p_url)
    page = client.get(p_url).text
    assert 'id="guide-4"' in page and 'id="guide-3"' not in page
    with SessionLocal() as db:
        t = db.scalar(select(Transcript).where(Transcript.project_id == pid))
        start = t.body.index("Invoices")
    r = client.post(f"{p_url}/t/{t.id}/highlights", json={"start": start, "end": start + 21, "new_tags": ["Time"]})
    assert r.status_code < 400, r.text
    page = client.get(p_url).text
    assert 'id="guide-5"' in page and "All four steps done" in page and "You&#39;re set up." in page
    # No AI settings on this server: the owner is pointed at them.
    assert f'href="{ws_url}/ai-settings"' in page
    with SessionLocal() as db:
        db.add(AIResult(project_id=pid, kind="answer", question="Why?", result={}, provider="fake", model="fake"))
        db.commit()
    page = client.get(p_url).text
    assert 'class="empty guide"' not in page and "data-guide-slot" not in page


def test_viewers_get_no_sheets_or_sample_button(client, new_client):
    ws_url, _ = _ws(client, "Onboarding viewer")
    client.post(f"{ws_url}/sample-project")
    viewer = new_client()
    with SessionLocal() as db:
        ws = db.scalar(select(Workspace).where(Workspace.slug == ws_url.rsplit("/", 1)[1]))
        u = db.scalar(select(User).where(User.email == viewer.email))
        auth.add_member(db, ws.id, u.id, "viewer")
        pid = db.scalar(select(Project.id).where(Project.workspace_id == ws.id))
        db.commit()
    page = viewer.get(f"/p/{pid}").text
    assert 'class="empty guide"' not in page
    assert viewer.post(f"{ws_url}/sample-project", follow_redirects=False).status_code == 403


def test_sample_project_is_blocked_in_the_demo():
    from app import demo_mode
    assert demo_mode.blocked("POST", "/w/anything/sample-project")


# --- progress records (migration 0025) ---------------------------------------------------------

def _progress(slug):
    from app.models import WorkspaceOnboarding
    with SessionLocal() as db:
        ws = db.scalar(select(Workspace).where(Workspace.slug == slug))
        return db.get(WorkspaceOnboarding, ws.id), ws.id


def test_progress_is_recorded_step_by_step_and_never_moves_later(client):
    from app import onboarding
    ws_url, slug = _ws(client, "Onboarding progress")
    row, _ = _progress(slug)
    assert onboarding.step_reached(row) == 0
    p_url = client.post(f"{ws_url}/projects", data={"name": "Study"}, follow_redirects=False).headers["location"]
    row, ws_id = _progress(slug)
    assert row.first_project_at is not None and row.first_transcript_at is None
    first_project = row.first_project_at
    client.post(f"{ws_url}/projects", data={"name": "Second study"})
    client.post(f"{p_url}/transcripts/paste", data={"title": "Call", "body": "Bo: Invoices are slow."})
    pid = _pid(p_url)
    with SessionLocal() as db:
        t = db.scalar(select(Transcript).where(Transcript.project_id == pid))
    client.post(f"{p_url}/t/{t.id}/highlights", json={"start": 4, "end": 12, "new_tags": ["Speed"]})
    row, _ = _progress(slug)
    assert row.first_project_at == first_project
    assert row.first_transcript_at and row.first_highlight_at and row.first_question_at is None
    with SessionLocal() as db:  # a theme run is not a question; an answer is
        db.add(AIResult(project_id=pid, kind="themes", result={}, provider="fake", model="fake"))
        db.commit()
        assert onboarding.step_reached(db.get(type(row), ws_id)) == 3
        db.add(AIResult(project_id=pid, kind="answer", question="Why?", result={}, provider="fake", model="fake"))
        db.commit()
    row, _ = _progress(slug)
    assert row.first_question_at is not None and onboarding.step_reached(row) == 4
    assert row.sample_opened_at is None
    client.post(f"{ws_url}/sample-project")
    row, _ = _progress(slug)
    opened = row.sample_opened_at
    assert opened is not None
    client.post(f"{ws_url}/sample-project")
    assert _progress(slug)[0].sample_opened_at == opened


def test_progress_goes_with_the_workspace(client):
    from app.models import WorkspaceOnboarding
    ws_url, slug = _ws(client, "Onboarding deleted")
    client.post(f"{ws_url}/projects", data={"name": "Study"})
    row, ws_id = _progress(slug)
    assert row is not None
    with SessionLocal() as db:
        db.delete(db.get(Workspace, ws_id))
        db.commit()
        assert db.get(WorkspaceOnboarding, ws_id) is None


def test_onboarding_command_prints_the_funnel(client, capsys):
    from app import cli
    ws_url, slug = _ws(client, "Onboarding cli")
    client.post(f"{ws_url}/projects", data={"name": "Study"})
    cli.main(["onboarding", "--days", "1"])
    out = capsys.readouterr().out
    assert "First project" in out and "First AI question answered" in out and "Opened the sample project" in out
    line = next(ln for ln in out.splitlines() if f"\t{slug}\t" in ln)
    assert "\t1/4\t" in line
    # Times only: no project names in the output.
    assert "Study" not in out


def test_first_interview_walks_through_highlight_then_question(client):
    # The step-by-step tutorial on the interview itself: step 1 (select) until the first highlight, step 3 (ask)
    # after it, gone once the project has an AI answer. Step 2 is marked in the browser by walk.js.
    ws_url, _ = _ws(client, "Onboarding walk")
    p_url = client.post(f"{ws_url}/projects", data={"name": "Study"}, follow_redirects=False).headers["location"]
    client.post(f"{p_url}/transcripts/paste", data={"title": "Call with Ines", "body": "Ines: Invoices take me a whole day."})
    pid = _pid(p_url)
    with SessionLocal() as db:
        t = db.scalar(select(Transcript).where(Transcript.project_id == pid))
        start = t.body.index("Invoices")
    t_url = f"{p_url}/t/{t.id}"
    page = client.get(t_url).text
    assert 'data-walk="1"' in page and "Your first highlight" in page
    assert '<li class="now" aria-current="step">Select a sentence' in page
    assert "/static/walk.js?v=" in page
    client.post(f"{t_url}/highlights", json={"start": start, "end": start + 21, "new_tags": ["Time"]})
    page = client.get(t_url).text
    assert 'data-walk="3"' in page and "First highlight saved" in page
    assert '<li class="done">Select a sentence' in page and '<li class="done">Pick a tag' in page
    assert f'href="/p/{pid}#ask"' in page and f'href="{ws_url}/ai-settings"' in page
    assert 'id="ask"' in client.get(p_url).text  # the link's target on the project page
    with SessionLocal() as db:
        db.add(AIResult(project_id=pid, kind="answer", question="Why?", result={}, provider="fake", model="fake"))
        db.commit()
    page = client.get(t_url).text
    assert "data-walk" not in page and "walk.js" not in page


def test_viewers_get_no_walkthrough(client, new_client):
    ws_url, _ = _ws(client, "Onboarding walk viewer")
    client.post(f"{ws_url}/sample-project")
    viewer = new_client()
    with SessionLocal() as db:
        ws = db.scalar(select(Workspace).where(Workspace.slug == ws_url.rsplit("/", 1)[1]))
        auth.add_member(db, ws.id, db.scalar(select(User.id).where(User.email == viewer.email)), "viewer")
        t = db.scalar(select(Transcript).join(Project).where(Project.workspace_id == ws.id).limit(1))
        db.commit()
    assert "data-walk" not in viewer.get(f"/p/{t.project_id}/t/{t.id}").text
    assert "data-walk" in client.get(f"/p/{t.project_id}/t/{t.id}").text
