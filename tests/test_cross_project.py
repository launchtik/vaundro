"""Questions across projects (app/ai/cross.py, app/cross_web.py, migration 0030).

Every test uses a stand-in for the AI provider: FakeProvider, or a small class that records the prompt and returns
a fixed answer. Nothing calls a real model.
"""
import uuid

import pytest
from sqlalchemy import select

from app import auth, demo_mode
from app.ai import providers
from app.ai.providers import FakeProvider
from app.config import get_settings
from app.db import SessionLocal
from app.models import CrossAnswer, User
from tests.helpers import api_token, make_project
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401
from tests.test_plan_features import end_plan

SECRET_WORD = "zeppelinmarmalade"


class Recorder:
    """Returns ``answer`` (or what ``make`` builds from the prompt) and keeps every prompt it was sent."""
    name, model = "fake", "recorder-1"

    def __init__(self, answer=None, make=None):
        self.answer, self.make, self.prompts = answer, make, []

    def generate_json(self, *, system, prompt, schema, max_tokens=16000):
        self.prompts.append(prompt)
        return self.make(prompt) if self.make else self.answer


@pytest.fixture
def use():
    """use(provider): every workspace gets this provider until the test ends."""
    def set_(p):
        providers.set_provider_override(lambda db, ws: p)
        return p
    yield set_
    providers.set_provider_override(None)


def add_interview(client, pid, title, body, participant=None, highlight=None):
    t = client.post(f"/api/v1/projects/{pid}/transcripts",
                    json={"title": title, "body": body, "participant": participant, "parse": False,
                          "allow_duplicate": True}).json()
    if highlight:
        s = body.index(highlight)
        r = client.post(f"/api/v1/projects/{pid}/highlights",
                        json={"transcript_id": t["id"], "start_offset": s, "end_offset": s + len(highlight)})
        assert r.status_code == 201, r.text
    return t


@pytest.fixture
def two(client):
    """A workspace with two projects that both talk about pricing, plus one with nothing in it."""
    ws, a = make_project(client, "Onboarding study")
    b = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Billing study"}).json()
    add_interview(client, a["id"], "Mina call", "We liked the setup. The pricing page confused our finance team.",
                  "Mina Park", highlight="The pricing page confused our finance team.")
    add_interview(client, a["id"], "Leo call", "Setup took a day. Nobody read the docs.", "Leo")
    add_interview(client, b["id"], "Ana call", "Honestly the pricing felt too high for a team of three.", "Ana")
    add_interview(client, b["id"], "Mina again", "Pricing is still the thing I worry about most.", "mina  park")
    return ws, a, b


def ask(client, ws, question="What do people say about pricing?", projects=None, **kw):
    data = {"question": question}
    if projects:
        data["project"] = [p["id"] for p in projects]
    return client.post(f"/w/{ws['slug']}/ask", data=data, **kw)


def answers(client, ws):
    r = client.get(f"/api/v1/workspaces/{ws['id']}/ai/answers")
    assert r.status_code == 200, r.text
    return r.json()


# --- asking --------------------------------------------------------------------------------------

def test_answer_cites_quotes_from_each_project(client, two, use):
    ws, a, b = two
    use(FakeProvider())
    r = ask(client, ws, follow_redirects=True)
    assert r.status_code == 200
    page = r.text
    assert "Ask across projects" in page and 'class="cite" href="#x1-1"' in page and 'id="x1-1"' in page
    assert "What each project gave" in page and "Onboarding study" in page and "Billing study" in page

    saved = answers(client, ws)[0]
    res = saved["result"]
    assert set(saved["project_ids"]) == {a["id"], b["id"]}
    kinds = {c["kind"] for c in res["citations"]}
    assert kinds == {"highlight", "passage"}, res["citations"]
    assert all(c["verified"] for c in res["citations"])
    assert {c["project_name"] for c in res["citations"]} == {"Onboarding study", "Billing study"}
    # every verified quote points at its place in the transcript, so the link opens on it
    for c in res["citations"]:
        t = client.get(f"/api/v1/projects/{c['project_id']}/transcripts/{c['transcript_id']}").json()
        assert t["body"][c["start_offset"]:c["end_offset"]] == c["quote"]
        assert f"?src=cite&amp;at={c['start_offset']}-{c['end_offset']}" in page
    # per project: quotes, interviews and participants; Mina Park counts once across both projects
    rows = {p["name"]: p for p in res["projects"]}
    assert rows["Billing study"]["quotes"] == 2 and rows["Billing study"]["participants"] == 2
    assert rows["Onboarding study"]["interviews_total"] == 2 and rows["Onboarding study"]["highlights_total"] == 1
    assert "Quoted from 3 interviews · 2 participants" in page
    # the model's own limits are shown, with item ids taken out
    assert res["limitations"] == ["The fake provider only matches words."]
    assert "What this answer can't tell you" in page and "[H1]" not in page


def test_choose_projects_and_need_two(client, two, use):
    ws, a, b = two
    rec = use(Recorder(answer={"answer": "Nothing.", "citations": [], "limitations": []}))
    third = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Empty study"}).json()
    r = ask(client, ws, projects=[a, b], follow_redirects=False)
    assert r.status_code == 303 and "r=" in r.headers["location"]
    head = rec.prompts[-1].split("\n")[2]
    assert "Empty study" not in rec.prompts[-1]
    assert head.startswith("PROJECTS:") and "Onboarding study" in head and "Billing study" in head, head
    r = ask(client, ws, projects=[a], follow_redirects=True)
    assert "Choose at least two projects" in r.text
    # two empty projects: nothing to send, so nothing is sent
    n = len(rec.prompts)
    other = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Also empty"}).json()
    r = ask(client, ws, projects=[third, other], follow_redirects=True)
    assert "no interviews or highlights yet" in r.text and len(rec.prompts) == n
    # an id that isn't a project of this workspace
    r = client.post(f"/api/v1/workspaces/{ws['id']}/ai/ask",
                    json={"question": "pricing?", "project_ids": [a["id"], str(uuid.uuid4())]})
    assert r.status_code == 404
    r = client.post(f"/w/{ws['slug']}/ask", data={"question": "x", "project": "not-an-id"})
    assert r.status_code == 422


def test_quotes_are_checked_not_trusted(client, two, use):
    ws, a, b = two

    def make(prompt):
        return {"answer": "Pricing worries people [1] [2] [3] [9]. See [P1].",
                "citations": [
                    {"source_id": "H1", "quote": "The pricing page confused our finance team."},
                    # right words, wrong id: found again in the material
                    {"source_id": "H1", "quote": "Pricing is still the thing I worry about most."},
                    {"source_id": "P2", "quote": "Our CEO said pricing is perfect."},  # made up
                ],
                "limitations": ["Only [H1] talks about finance teams.", "", "x" * 900]}
    use(Recorder(make=make))
    r = client.post(f"/api/v1/workspaces/{ws['id']}/ai/ask", json={"question": "What about pricing?"})
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert res["answer"] == "Pricing worries people [1] [2] [3] . See."
    assert [c["verified"] for c in res["citations"]] == [True, True, False]
    assert res["citations"][1]["kind"] == "passage" and res["citations"][1]["project_name"] == "Billing study"
    assert res["unverified"] == 1
    assert res["limitations"][0] == "Only talks about finance teams." and len(res["limitations"]) == 2
    assert len(res["limitations"][1]) == 400
    page = client.get(f"/w/{ws['slug']}/ask").text
    assert "1 of 3 quotes in this answer was not found" in page and "not found word for word" in page


def test_answer_text_is_escaped(client, two, use):
    ws, *_ = two
    use(Recorder(answer={"answer": "<script>alert(1)</script> [1]", "citations": [],
                         "limitations": ["<b>bold</b>"]}))
    page = ask(client, ws, follow_redirects=True).text
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page and "<b>bold</b>" not in page


def test_large_projects_are_read_in_part_and_say_so(client, use, monkeypatch):
    ws, a = make_project(client, "Big A")
    b = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Big B"}).json()
    filler = "We talked about the weather and lunch. " * 60
    for i in range(4):
        add_interview(client, a["id"], f"A{i}", filler + ("Invoices are slow." if i == 3 else ""))
        add_interview(client, b["id"], f"B{i}", filler + ("Invoices break every month." if i == 0 else ""))
    monkeypatch.setattr(get_settings(), "ai_max_input_chars", 5000 + 6000)
    rec = use(Recorder(answer={"answer": "Slow invoices.", "citations": [], "limitations": []}))
    r = client.post(f"/api/v1/workspaces/{ws['id']}/ai/ask", json={"question": "invoices"})
    assert r.status_code == 200, r.text
    scope = r.json()["result"]["scope"]
    assert scope["interviews_sent"] == 2 and scope["interviews_total"] == 8
    # one from each project, the two that mention invoices
    assert "Interview: A3" in rec.prompts[-1] and "Interview: B0" in rec.prompts[-1]
    assert "only the parts that best match" in rec.prompts[-1]
    page = client.get(f"/w/{ws['slug']}/ask").text
    assert "too large to read in full" in page and "2 of 8 interviews" in page
    r = client.post(f"/api/v1/workspaces/{ws['id']}/ai/ask", json={"question": "zebras"})
    assert r.status_code == 422 and "Try other words" in r.json()["detail"]


# --- who may ask and read ------------------------------------------------------------------------

def _join(ws_id, email, role):
    with SessionLocal() as db:
        auth.add_member(db, ws_id, db.scalar(select(User.id).where(User.email == email)), role)
        db.commit()


def test_roles_and_tokens(client, two, new_client, use):
    ws, a, b = two
    use(FakeProvider())
    vi = new_client()
    _join(ws["id"], vi.email, "viewer")
    ask(client, ws)
    page = vi.get(f"/w/{ws['slug']}/ask").text
    assert "Viewers can read saved answers" in page and "What each project gave" in page
    assert vi.post(f"/w/{ws['slug']}/ask", data={"question": "pricing"}).status_code == 403
    assert vi.post(f"/api/v1/workspaces/{ws['id']}/ai/ask", json={"question": "pricing"}).status_code == 403
    assert len(answers(vi, ws)) == 1
    # a read token reads but can't ask
    tok = {"authorization": f"Bearer {api_token('owner@example.com')}"}
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as raw:
        assert raw.get(f"/api/v1/workspaces/{ws['id']}/ai/answers", headers=tok).status_code == 200
        assert raw.post(f"/api/v1/workspaces/{ws['id']}/ai/ask", headers=tok,
                        json={"question": "pricing"}).status_code == 403
    # outsiders don't learn the workspace exists
    out = new_client()
    assert out.get(f"/w/{ws['slug']}/ask").status_code == 404
    assert out.get(f"/api/v1/workspaces/{ws['id']}/ai/answers").status_code == 404


def test_private_projects_stay_private(client, two, new_client, use):
    ws, a, b = two
    secret = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Secret study"}).json()
    add_interview(client, secret["id"], "Hidden call", f"The pricing of {SECRET_WORD} was fine.", "Zed")
    assert client.post(f"/p/{secret['id']}/private", follow_redirects=False).status_code == 303
    ed = new_client()
    _join(ws["id"], ed.email, "editor")
    rec = use(Recorder(make=lambda prompt: FakeProvider()._cross(prompt)))

    # the editor's question never reads the private project
    page = ed.get(f"/w/{ws['slug']}/ask").text
    assert "Secret study" not in page
    ask(ed, ws)
    assert SECRET_WORD not in rec.prompts[-1] and "Secret study" not in rec.prompts[-1]
    assert secret["id"] not in answers(ed, ws)[0]["project_ids"]
    # naming it outright is answered as if it didn't exist
    r = ed.post(f"/api/v1/workspaces/{ws['id']}/ai/ask",
                json={"question": "pricing", "project_ids": [a["id"], secret["id"]]})
    assert r.status_code == 404

    # the owner's question uses it, and that answer is shown only to people who can see it
    page = client.get(f"/w/{ws['slug']}/ask").text
    assert "Secret study" in page and "shown only to people who can see that project" in page
    ask(client, ws)
    assert SECRET_WORD in rec.prompts[-1]
    mine = answers(client, ws)[0]
    assert secret["id"] in mine["project_ids"] and len(answers(client, ws)) == 2
    assert [x["id"] for x in answers(ed, ws)] != [mine["id"]] and mine["id"] not in {x["id"] for x in answers(ed, ws)}
    assert SECRET_WORD not in ed.get(f"/w/{ws['slug']}/ask").text

    # once the editor is put on the project, they see it
    ed_id = None
    with SessionLocal() as db:
        ed_id = db.scalar(select(User.id).where(User.email == ed.email))
    r = client.post(f"/p/{secret['id']}/people", data={"user_id": str(ed_id)}, follow_redirects=False)
    assert r.status_code == 303, r.text
    assert mine["id"] in {x["id"] for x in answers(ed, ws)}

    # making an open project private later hides the answers that used it
    client.post(f"/p/{b['id']}/private")
    vi = new_client()
    _join(ws["id"], vi.email, "viewer")
    assert answers(vi, ws) == []


def test_deleting_a_project_deletes_its_answers(client, two, use):
    ws, a, b = two
    use(FakeProvider())
    ask(client, ws)
    assert len(answers(client, ws)) == 1
    r = client.delete(f"/api/v1/projects/{b['id']}")
    assert r.status_code == 204, r.text
    assert answers(client, ws) == []
    with SessionLocal() as db:
        assert db.scalar(select(CrossAnswer).where(CrossAnswer.workspace_id == uuid.UUID(ws["id"]))) is None
    # restoring the project from the bin brings its answers back with it
    from tests.test_recycle_bin import _entry
    e = _entry(client, ws["id"], b["id"])
    assert client.post(f"/api/v1/workspaces/{ws['id']}/bin/{e['id']}/restore").status_code == 200
    assert len(answers(client, ws)) == 1


def test_an_answer_stays_gone_when_its_other_project_went_meanwhile(client, two, use):
    ws, a, b = two
    use(FakeProvider())
    ask(client, ws)
    from tests.test_recycle_bin import _entry
    assert client.delete(f"/api/v1/projects/{b['id']}").status_code == 204
    assert client.delete(f"/api/v1/projects/{a['id']}").status_code == 204
    e = _entry(client, ws["id"], b["id"])
    assert client.post(f"/api/v1/workspaces/{ws['id']}/bin/{e['id']}/restore").status_code == 200
    assert answers(client, ws) == []


def test_in_the_workspace_export(client, two, use):
    import io
    import json
    import zipfile
    ws, *_ = two
    use(FakeProvider())
    ask(client, ws)
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/w/{ws['slug']}/export").content))
    data = json.loads(z.read("workspace.json"))
    assert [x["question"] for x in data["cross_project_answers"]] == ["What do people say about pricing?"]


def test_links_appear_with_two_projects(client, two):
    ws, a, _ = two
    page = client.get(f"/w/{ws['slug']}").text
    assert f'href="/w/{ws["slug"]}/ask"' in page
    lone, _ = make_project(client, "Only one")
    page = client.get(f"/w/{lone['slug']}").text
    assert f'/w/{lone["slug"]}/ask' not in page
    assert "needs at least two projects" in client.get(f"/w/{lone['slug']}/ask").text


def test_blocked_in_the_demo():
    assert demo_mode.blocked("POST", "/w/acme/ask") and not demo_mode.blocked("GET", "/w/acme/ask")
    assert demo_mode.blocked("POST", "/api/v1/workspaces/x/ai/ask")


# --- plans (hosted) ------------------------------------------------------------------------------

def test_starter_refuses_team_allows(client, hosted, use):  # noqa: F811
    use(FakeProvider())
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="starter")
    for name in ("One", "Two"):
        p = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": name}).json()
        add_interview(client, p["id"], f"{name} call", "The pricing is fine.", name)
    r = client.post(f"/api/v1/workspaces/{ws['id']}/ai/ask", json={"question": "pricing"})
    assert r.status_code == 402 and r.json()["feature"] == "cross_project_ai"
    r = ask(client, ws, question="pricing", follow_redirects=False)
    assert r.status_code == 303 and "Not+saved" in r.headers["location"].replace("%20", "+")
    page = client.get(f"/w/{ws['slug']}/ask").text
    assert "AI questions across projects come with the" in page and f'action="/w/{ws["slug"]}/ask"' not in page
    end_plan(client, ws["id"], sid, "starter")

    ws2 = new_ws(client)
    sid = put_on_plan(client, ws2["id"], plan="team")
    for name in ("Three", "Four"):
        p = client.post(f"/api/v1/workspaces/{ws2['id']}/projects", json={"name": name}).json()
        add_interview(client, p["id"], f"{name} call", "The pricing is fine.", name)
    r = client.post(f"/api/v1/workspaces/{ws2['id']}/ai/ask", json={"question": "pricing"})
    assert r.status_code == 200, r.text
    end_plan(client, ws2["id"], sid, "team")
