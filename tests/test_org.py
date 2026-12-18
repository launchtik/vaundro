"""Organization admin for Business plans (master plan step 72): /org."""
import uuid

from sqlalchemy import select

from app.db import SessionLocal
from app.models import AuditEvent, BillingSubscription, User, Workspace, WorkspaceMember
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401  (fixture)


def _business(client, n=2):
    """The main account's Business plan covering ``n`` new workspaces. Returns (sub id, workspaces)."""
    wss = [new_ws(client) for _ in range(n)]
    put_on_plan(client, wss[0]["id"], plan="business")
    with SessionLocal() as db:
        sub_id = db.get(Workspace, wss[0]["id"]).billing_subscription_id
    for w in wss[1:]:
        r = client.post(f"/w/{w['slug']}/billing/use/{sub_id}", follow_redirects=False)
        assert r.status_code == 303, r.text
    return sub_id, wss


def _user(email):
    with SessionLocal() as db:
        return db.scalar(select(User).where(User.email == email))


def _email(c):
    return c.get("/api/v1/me").json()["email"]


def _audit(ws_id, action):
    with SessionLocal() as db:
        return db.scalars(select(AuditEvent).where(AuditEvent.workspace_id == ws_id,
                                                   AuditEvent.action == action)).all()


def test_only_payer_and_org_admins(client, hosted, new_client):
    sub_id, wss = _business(client)
    assert client.get("/org").status_code == 200
    other = new_client()
    assert other.get("/org").status_code == 404
    assert other.post(f"/org/{sub_id}/add", data={"email": _email(other), "ws": wss[0]["id"]}).status_code == 404
    # a member of a covered workspace isn't an organization admin either
    client.post(f"/w/{wss[0]['slug']}/members/invite", data={"email": _email(other), "role": "owner"})
    assert other.get("/org").status_code == 404

    admin = new_client()
    r = client.post(f"/org/{sub_id}/admins", data={"email": _email(admin)}, follow_redirects=False)
    assert r.status_code == 303
    assert len(_audit(uuid.UUID(wss[1]["id"]), "org_admin.added")) == 1
    page = admin.get("/org")
    assert page.status_code == 200 and wss[1]["name"] in page.text
    # only the payer adds admins; an admin may step down
    assert admin.post(f"/org/{sub_id}/admins", data={"email": _email(other)}).status_code == 403
    admin.post(f"/org/{sub_id}/admins/{_user(_email(admin)).id}/remove")
    assert admin.get("/org").status_code == 404


def test_off_when_not_hosted(client):
    assert client.get("/org").status_code == 404


def test_team_plan_has_no_org(client, hosted, new_client):
    from tests.test_billing import send_webhook, sub_event
    c = new_client()
    ws = new_ws(c)
    assert send_webhook(c, sub_event(ws["id"], plan="team", user_id=str(_user(_email(c)).id))).status_code == 202
    assert c.get("/org").status_code == 404


def test_add_change_remove_across_workspaces(client, hosted, new_client):
    sub_id, wss = _business(client, 3)
    admin, person = new_client(), new_client()
    client.post(f"/org/{sub_id}/admins", data={"email": _email(admin)})
    pid = _user(_email(person)).id

    r = admin.post(f"/org/{sub_id}/add", data={"email": _email(person), "role": "viewer",
                                                "ws": [wss[0]["id"], wss[1]["id"]]}, follow_redirects=False)
    assert "added%20as%20viewer" in r.headers["location"]
    with SessionLocal() as db:
        roles = {m.workspace_id: m.role for m in db.scalars(select(WorkspaceMember).where(WorkspaceMember.user_id == pid))}
    assert roles == {uuid.UUID(wss[0]["id"]): "viewer", uuid.UUID(wss[1]["id"]): "viewer"}
    for w in wss[:2]:
        assert len(_audit(uuid.UUID(w["id"]), "member.added")) == 1
    page = admin.get("/org").text
    assert "in 2 workspaces" in page and "In more than one workspace" in page

    admin.post(f"/org/{sub_id}/role", data={"ws_id": wss[0]["id"], "user_id": str(pid), "role": "editor"})
    with SessionLocal() as db:
        assert db.get(WorkspaceMember, (uuid.UUID(wss[0]["id"]), pid)).role == "editor"
    assert len(_audit(uuid.UUID(wss[0]["id"]), "member.role_changed")) == 1

    # the payer stays an owner everywhere
    main = _user(_email(client)).id
    r = admin.post(f"/org/{sub_id}/role", data={"ws_id": wss[0]["id"], "user_id": str(main), "role": "viewer"},
                   follow_redirects=False)
    with SessionLocal() as db:
        assert db.get(WorkspaceMember, (uuid.UUID(wss[0]["id"]), main)).role == "owner"

    admin.post(f"/org/{sub_id}/people/{pid}/remove")
    with SessionLocal() as db:
        assert db.scalars(select(WorkspaceMember).where(WorkspaceMember.user_id == pid)).all() == []
    for w in wss[:2]:
        assert len(_audit(uuid.UUID(w["id"]), "member.removed")) == 1

    # a workspace outside the plan can't be touched through it
    outside = new_ws(client)
    assert admin.post(f"/org/{sub_id}/add", data={"email": _email(person), "ws": outside["id"]}).status_code == 404


def test_org_admin_gets_no_content(client, hosted, new_client):
    sub_id, wss = _business(client)
    secret = client.post(f"/api/v1/workspaces/{wss[0]['id']}/projects", json={"name": "Secret plans"}).json()
    assert client.post(f"/p/{secret['id']}/private", follow_redirects=False).status_code == 303
    client.post(f"/api/v1/workspaces/{wss[0]['id']}/projects", json={"name": "Open roadmap"})
    admin = new_client()
    client.post(f"/org/{sub_id}/admins", data={"email": _email(admin)})
    page = admin.get("/org").text
    assert "Secret plans" not in page and "Open roadmap" not in page
    assert admin.get(f"/w/{wss[0]['slug']}").status_code == 404
    # as a member they see the workspace, but private projects stay private
    admin.post(f"/org/{sub_id}/add", data={"email": _email(admin), "role": "editor", "ws": wss[0]["id"]})
    page = admin.get(f"/w/{wss[0]['slug']}").text
    assert "Open roadmap" in page and "Secret plans" not in page


def test_workspace_that_leaves_the_plan_drops_off(client, hosted):
    sub_id, wss = _business(client)
    assert wss[1]["name"] in client.get("/org").text
    with SessionLocal() as db:
        db.get(Workspace, wss[1]["id"]).billing_subscription_id = None
        db.commit()
    assert wss[1]["name"] not in client.get("/org").text
    assert client.post(f"/org/{sub_id}/add", data={"email": _email(client), "ws": wss[1]["id"]}).status_code == 404


def test_lapsed_plan_closes_org(client, hosted):
    sub_id, wss = _business(client, 1)
    assert f"org-{sub_id}" in client.get("/org").text
    with SessionLocal() as db:
        db.get(BillingSubscription, sub_id).status = "canceled"
        db.commit()
    page = client.get("/org")
    assert page.status_code == 404 or f"org-{sub_id}" not in page.text
