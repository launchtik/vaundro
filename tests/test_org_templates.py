"""Organization templates for Business plans (master plan step 76): /org/templates."""
import uuid

from sqlalchemy import select

from app.db import SessionLocal
from app.models import AIQuestionTemplate, AuditEvent, OrgTemplate, Project, ReportTemplate, Tag
from tests.test_billing import hosted, new_ws  # noqa: F401  (fixture)
from tests.test_org import _business, _email


def _set_up(ws_id, project_id):
    """Workspace tags, a project tag, a question template and report templates (one project-only) in ``ws_id``."""
    with SessionLocal() as db:
        db.add_all([Tag(workspace_id=ws_id, name="Pricing", color="#aa0000", description="Money talk"),
                    Tag(workspace_id=ws_id, name="Onboarding"),
                    Tag(workspace_id=ws_id, project_id=project_id, name="Secret tag"),
                    AIQuestionTemplate(workspace_id=ws_id, question="What do admins say about seats?"),
                    ReportTemplate(workspace_id=ws_id, name="Monthly readout", sections={"objectives": "Goals"},
                                   findings=[{"title": "Top problem", "body": ""}]),
                    ReportTemplate(workspace_id=ws_id, project_id=project_id, name="Private readout")])
        db.commit()


def _state(ws_id):
    """Everything the template can add to ``ws_id``, as comparable values."""
    with SessionLocal() as db:
        tags = {(t.project_id, t.name, t.color, t.description) for t in db.scalars(select(Tag).where(Tag.workspace_id == ws_id))}
        qs = sorted(q.question for q in db.scalars(select(AIQuestionTemplate).where(AIQuestionTemplate.workspace_id == ws_id)))
        rts = {(r.project_id, r.name) for r in db.scalars(select(ReportTemplate).where(ReportTemplate.workspace_id == ws_id))}
    return tags, qs, rts


def _audit(ws_id, action):
    with SessionLocal() as db:
        return db.scalars(select(AuditEvent).where(AuditEvent.workspace_id == ws_id, AuditEvent.action == action)).all()


def test_save_and_apply_round_trip(client, hosted):
    sub_id, wss = _business(client)
    src, dst = uuid.UUID(wss[0]["id"]), uuid.UUID(wss[1]["id"])
    private = client.post(f"/api/v1/workspaces/{src}/projects", json={"name": "Hidden"}).json()
    assert client.post(f"/p/{private['id']}/private", follow_redirects=False).status_code == 303
    _set_up(src, uuid.UUID(private["id"]))
    with SessionLocal() as db:  # dst already has a tag by one of the names, in another case and colour
        db.add(Tag(workspace_id=dst, name="pricing", color="#00aa00"))
        db.commit()

    assert client.get("/org").text.count("/org/templates") >= 1
    r = client.post(f"/org/{sub_id}/templates", data={"ws_id": str(src), "name": "Research set-up"},
                    follow_redirects=False)
    assert r.status_code == 303
    with SessionLocal() as db:
        t = db.scalar(select(OrgTemplate).where(OrgTemplate.billing_subscription_id == sub_id))
        tid = t.id
        assert [g["name"] for g in t.tags] == ["Onboarding", "Pricing"]  # no project tags
        assert t.questions == ["What do admins say about seats?"]
        assert [x["name"] for x in t.report_templates] == ["Monthly readout"]  # nothing kept in one project
    page = client.get("/org/templates").text
    assert "Research set-up" in page and "Secret tag" not in page and "Private readout" not in page
    assert len(_audit(dst, "org_template.saved")) == 1

    client.post(f"/org/{sub_id}/templates/{tid}/apply", data={"ws_id": str(dst)})
    tags, qs, rts = _state(dst)
    assert tags == {(None, "pricing", "#00aa00", None), (None, "Onboarding", None, None)}  # existing one untouched
    assert qs == ["What do admins say about seats?"]
    assert rts == {(None, "Monthly readout")}
    with SessionLocal() as db:
        r = db.scalar(select(ReportTemplate).where(ReportTemplate.workspace_id == dst))
        assert r.sections == {"objectives": "Goals"} and r.findings == [{"title": "Top problem", "body": ""}]
    assert _audit(dst, "org_template.applied")[0].details["tags"] == 1

    # applying twice changes nothing, and applying to the source changes nothing either
    before, before_src = _state(dst), _state(src)
    client.post(f"/org/{sub_id}/templates/{tid}/apply", data={"ws_id": str(dst)})
    client.post(f"/org/{sub_id}/templates/{tid}/apply", data={"ws_id": str(src)})
    assert _state(dst) == before and _state(src) == before_src


def test_apply_to_a_new_project(client, hosted):
    sub_id, wss = _business(client)
    src, dst = uuid.UUID(wss[0]["id"]), uuid.UUID(wss[1]["id"])
    _set_up(src, None)  # no project: the "Secret tag" and "Private readout" become workspace-wide here
    with SessionLocal() as db:
        db.add(Tag(workspace_id=dst, name="Onboarding"))
        db.commit()
    client.post(f"/org/{sub_id}/templates", data={"ws_id": str(src), "name": "Set-up"})
    with SessionLocal() as db:
        tid = db.scalar(select(OrgTemplate.id).where(OrgTemplate.billing_subscription_id == sub_id))

    client.post(f"/org/{sub_id}/templates/{tid}/apply", data={"ws_id": str(dst), "project": "  Q1   study "})
    with SessionLocal() as db:
        p = db.scalar(select(Project).where(Project.workspace_id == dst, Project.name == "Q1 study"))
        assert p is not None and not p.private
    tags, qs, rts = _state(dst)
    names = {(scope, name) for scope, name, *_ in tags}
    assert names == {(None, "Onboarding"), (p.id, "Pricing"), (p.id, "Secret tag")}  # workspace tag not repeated
    assert {x for x in rts} == {(p.id, "Monthly readout"), (p.id, "Private readout")}
    assert qs == ["What do admins say about seats?"]  # question templates are workspace-wide


def test_access(client, hosted, new_client):
    sub_id, wss = _business(client)
    src = uuid.UUID(wss[0]["id"])
    _set_up(src, None)
    client.post(f"/org/{sub_id}/templates", data={"ws_id": str(src), "name": "Set-up"})
    with SessionLocal() as db:
        tid = db.scalar(select(OrgTemplate.id).where(OrgTemplate.billing_subscription_id == sub_id))

    other = new_client()
    assert other.get("/org/templates").status_code == 404
    for path, data in ((f"/org/{sub_id}/templates", {"ws_id": str(src), "name": "x"}),
                       (f"/org/{sub_id}/templates/{tid}/apply", {"ws_id": str(src)}),
                       (f"/org/{sub_id}/templates/{tid}/delete", {})):
        assert other.post(path, data=data).status_code == 404
    # a member of a covered workspace isn't an organization admin
    client.post(f"/w/{wss[0]['slug']}/members/invite", data={"email": _email(other), "role": "owner"})
    assert other.get("/org/templates").status_code == 404

    # an organization admin who isn't a member of the workspace can't save its set-up, but can apply and delete
    admin = new_client()
    client.post(f"/org/{sub_id}/admins", data={"email": _email(admin)})
    assert admin.get("/org/templates").status_code == 200
    r = admin.post(f"/org/{sub_id}/templates", data={"ws_id": str(src), "name": "Mine"}, follow_redirects=False)
    assert "Only%20members" in r.headers["location"]
    with SessionLocal() as db:
        assert db.scalar(select(OrgTemplate).where(OrgTemplate.name == "Mine")) is None
    admin.post(f"/org/{sub_id}/templates/{tid}/apply", data={"ws_id": wss[1]["id"]})
    assert _state(uuid.UUID(wss[1]["id"]))[1] == ["What do admins say about seats?"]

    # a workspace outside the plan can't be saved from or added to
    outside = new_ws(client)
    assert client.post(f"/org/{sub_id}/templates", data={"ws_id": outside["id"], "name": "x"}).status_code == 404
    assert client.post(f"/org/{sub_id}/templates/{tid}/apply", data={"ws_id": outside["id"]}).status_code == 404
    # another organization's template can't be reached through this one
    sub2, _ = _business(client, 1)
    assert client.post(f"/org/{sub2}/templates/{tid}/apply", data={"ws_id": wss[1]["id"]}).status_code == 404

    admin.post(f"/org/{sub_id}/templates/{tid}/delete")
    with SessionLocal() as db:
        assert db.get(OrgTemplate, tid) is None
    assert _state(uuid.UUID(wss[1]["id"]))[1] == ["What do admins say about seats?"]  # what it added stays
    assert len(_audit(uuid.UUID(wss[1]["id"]), "org_template.deleted")) == 1


def test_off_without_business(client, hosted, new_client):
    from tests.test_billing import send_webhook, sub_event
    from tests.test_org import _user
    c = new_client()
    ws = new_ws(c)
    assert send_webhook(c, sub_event(ws["id"], plan="team", user_id=str(_user(_email(c)).id))).status_code == 202
    assert c.get("/org/templates").status_code == 404


def test_off_when_not_hosted(client):
    assert client.get("/org/templates").status_code == 404
