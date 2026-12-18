"""Shared AI history, custom AI instructions and research question templates (app/ai/team.py, app/ai_team_web.py,
master plan step 62)."""
import uuid

from sqlalchemy import select

from app.ai import team
from app.ai.analysis import SYSTEM
from app.db import SessionLocal
from app.models import AIQuestionTemplate, AIResult, AuditEvent
from tests.test_cross_project import add_interview, ask, two, use  # noqa: F401


class Seen:
    """A provider that answers every question the same way and keeps each system prompt."""
    name, model = "fake", "seen-1"

    def __init__(self):
        self.systems = []

    def generate_json(self, *, system, prompt, schema, max_tokens=16000):
        self.systems.append(system)
        return {"answer": "People find pricing confusing.", "citations": [], "limitations": []}


def test_instructions_reach_every_ai_call(client, two, use):  # noqa: F811
    ws, a, b = two
    p = use(Seen())
    r = client.post(f"/w/{ws['slug']}/team-ai/instructions", data={"body": "Call them customers, not users."},
                    follow_redirects=True)
    assert "Instructions saved" in r.text and "Call them customers" in r.text
    client.post(f"/p/{a['id']}/ai/ask", data={"question": "What about pricing?"})
    ask(client, ws)
    assert len(p.systems) == 2
    for s in p.systems:
        assert s.startswith(SYSTEM) and "<team_notes>\nCall them customers, not users.\n</team_notes>" in s
        assert "the rules win" in s
    # empty removes them
    client.post(f"/w/{ws['slug']}/team-ai/instructions", data={"body": "  "})
    client.post(f"/p/{a['id']}/ai/ask", data={"question": "And setup?"})
    assert p.systems[-1] == SYSTEM
    with SessionLocal() as db:
        acts = set(db.scalars(select(AuditEvent.action).where(AuditEvent.workspace_id == uuid.UUID(ws["id"]))))
    assert {"ai.instructions_changed", "ai.instructions_removed"} <= acts


def test_only_owners_change_instructions(client, two, new_client):  # noqa: F811
    from tests.test_private_projects import join
    ws, _, _ = two
    ed = new_client()
    join(ws["id"], ed.email, "editor")
    assert ed.post(f"/w/{ws['slug']}/team-ai/instructions", data={"body": "x"}).status_code == 403
    assert "Only a workspace owner" in ed.get(f"/w/{ws['slug']}/team-ai").text or \
        "A workspace owner can add them" in ed.get(f"/w/{ws['slug']}/team-ai").text
    # editors may add and delete templates
    r = ed.post(f"/w/{ws['slug']}/team-ai/templates", data={"question": "What do admins say about roles?"},
                follow_redirects=True)
    assert "Template added" in r.text
    r = ed.post(f"/w/{ws['slug']}/team-ai/templates", data={"question": "what do admins  say about roles?"})
    assert "already a template" in r.text
    with SessionLocal() as db:
        tid = db.scalar(select(AIQuestionTemplate.id).where(AIQuestionTemplate.workspace_id == uuid.UUID(ws["id"])))
    ed.post(f"/w/{ws['slug']}/team-ai/templates/{tid}/delete")
    with SessionLocal() as db:
        assert db.get(AIQuestionTemplate, tid) is None


def test_templates_fill_the_question_box(client, two):  # noqa: F811
    ws, a, _ = two
    client.post(f"/w/{ws['slug']}/team-ai/templates", data={"question": "What do admins say about roles?"})
    page = client.get(f"/p/{a['id']}/ai").text
    assert "Start from a template" in page and "What do admins say about roles?" in page
    assert page.index("What do admins say about roles?") < page.index(team.BUILT_IN[0].replace("'", "&#39;")[:20])
    page = client.get(f"/p/{a['id']}/ai", params={"q": "Why <b>churn</b>?"}).text
    assert ">Why &lt;b&gt;churn&lt;/b&gt;?</textarea>" in page
    page = client.get(f"/w/{ws['slug']}/ask", params={"q": "Across?"}).text
    assert ">Across?</textarea>" in page and "Start from a template" in page


def test_shared_history_lists_who_asked(client, two, use, new_client):  # noqa: F811
    from tests.test_private_projects import join
    ws, a, b = two
    use(Seen())
    client.post(f"/p/{a['id']}/ai/ask", data={"question": "Project question about setup"})
    ask(client, ws, question="Cross question about pricing")
    with SessionLocal() as db:
        r = db.scalars(select(AIResult).where(AIResult.project_id == uuid.UUID(a["id"]))).one()
        assert r.asked_by is not None
    page = client.get(f"/w/{ws['slug']}/ai-history").text
    assert "Project question about setup" in page and "Cross question about pricing" in page
    assert "Onboarding study" in page and "across 2 projects" in page and "Ask again" in page
    only = client.get(f"/w/{ws['slug']}/ai-history", params={"q": "pricing"}).text
    assert "Cross question about pricing" in only and "Project question about setup" not in only
    # an older cross answer opens from its link
    with SessionLocal() as db:
        from app.models import CrossAnswer
        cid = db.scalar(select(CrossAnswer.id).where(CrossAnswer.workspace_id == uuid.UUID(ws["id"])))
    assert "Cross question about pricing" in client.get(f"/w/{ws['slug']}/ask", params={"r": str(cid)}).text

    # a viewer who can't see one project doesn't see questions about it
    vi = new_client()
    join(ws["id"], vi.email, "viewer")
    client.post(f"/p/{a['id']}/private")
    page = vi.get(f"/w/{ws['slug']}/ai-history").text
    assert "Project question about setup" not in page and "Cross question about pricing" not in page
    assert "Ask again" not in page
    assert "Cross question" not in vi.get(f"/w/{ws['slug']}/ask", params={"r": str(cid)}).text


# --- plans -----------------------------------------------------------------------------------------------------------

from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: E402,F401
from tests.test_plan_features import end_plan  # noqa: E402


def test_starter_gets_built_in_templates_only(client, hosted, use):  # noqa: F811
    from app.models import AIInstructions
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="starter")
    pid = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Starter study"}).json()["id"]
    add_interview(client, pid, "Call", "Pricing felt high.", "Ana")
    with SessionLocal() as db:  # kept from a bigger plan
        db.add(AIInstructions(workspace_id=uuid.UUID(ws["id"]), body="Say customers."))
        db.add(AIQuestionTemplate(workspace_id=uuid.UUID(ws["id"]), question="Our own question?"))
        db.commit()
    p = use(Seen())
    client.post(f"/p/{pid}/ai/ask", data={"question": "Pricing?"})
    assert p.systems == [SYSTEM]  # kept but not sent
    page = client.get(f"/p/{pid}/ai").text
    assert team.BUILT_IN[2] in page and "Our own question?" not in page
    settings = client.get(f"/w/{ws['slug']}/team-ai").text
    assert "Remove instructions" in settings and "Add template" not in settings
    assert client.post(f"/w/{ws['slug']}/team-ai/instructions", data={"body": "New"},
                       follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        assert db.get(AIInstructions, uuid.UUID(ws["id"])).body == "Say customers."
    client.post(f"/w/{ws['slug']}/team-ai/instructions", data={"body": ""})
    with SessionLocal() as db:
        assert db.get(AIInstructions, uuid.UUID(ws["id"])) is None
    hist = client.get(f"/w/{ws['slug']}/ai-history").text
    assert "Team plan" in hist and "Pricing?" not in hist
    end_plan(client, ws["id"], sid, "starter")


def test_team_plan_history(client, hosted, use):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="team")
    pid = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Team study"}).json()["id"]
    add_interview(client, pid, "Call", "Pricing felt high.", "Ana")
    use(Seen())
    client.post(f"/p/{pid}/ai/ask", data={"question": "Team pricing?"})
    assert "Team pricing?" in client.get(f"/w/{ws['slug']}/ai-history").text
    end_plan(client, ws["id"], sid, "team")
