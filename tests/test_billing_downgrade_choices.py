"""The two choices a smaller plan can leave a workspace with, and that neither one exposes or deletes anything.

- Team to Starter with ten editors: an owner picks who stays active (up to three). The others become viewers
  for now, keep reading what they could, and get their role back when the plan has room again.
- Business to Team: the person who pays picks which workspace the plan covers. The others stay read-only,
  with everything kept, and their owners are emailed.
"""
from urllib.parse import unquote

import pytest
from sqlalchemy import select

from app import billing
from app.db import SessionLocal
from app.models import AuditEvent, User, Workspace, WorkspaceMember
from tests.test_billing import hosted, main_user_id, new_ws  # noqa: F401
from tests.test_billing_lifecycle import Sub, export_ok, plan_state, research_counts, write
from tests.test_email import mail_on  # noqa: F401
from tests.test_private_projects import SECRET_WORD, fill, join, sees


@pytest.fixture(autouse=True)
def no_redirects(client):
    """Read where each form sends the owner (its message) instead of following it."""
    client.follow_redirects = False
    yield
    client.follow_redirects = True


def location(r):
    assert r.status_code == 303, r.text
    return unquote(r.headers["location"])


def member(ws_id, uid):
    with SessionLocal() as db:
        m = db.get(WorkspaceMember, (ws_id, uid))
        return (m.role, m.paused_role) if m else None


def actions(ws_id, action):
    with SessionLocal() as db:
        return list(db.scalars(select(AuditEvent).where(AuditEvent.workspace_id == ws_id, AuditEvent.action == action)))


def uid_of(email):
    with SessionLocal() as db:
        return db.scalar(select(User.id).where(User.email == email))


def team_with_editors(client, new_client, n):
    ws = new_ws(client)
    sub = Sub(client, ws["id"], "team")
    sub.send("active")
    people = []
    for _ in range(n):
        c = new_client()
        c.uid = join(ws["id"], c.email, "editor")
        people.append(c)
    return ws, sub, people


def test_team_to_starter_with_ten_editors_owner_picks_three(client, hosted, new_client):
    ws, sub, people = team_with_editors(client, new_client, 9)  # the owner plus nine editors
    secret = write(client, ws["id"], "Secret study").json()
    fill(client, secret, SECRET_WORD)
    assert client.post(f"/p/{secret['id']}/private", follow_redirects=False).status_code == 303
    on_it, off_it = people[3], people[4]
    client.post(f"/p/{secret['id']}/people", data={"user_id": on_it.uid})
    s = {"ws": ws, "secret": secret}
    assert all(sees(on_it, s).values()) and not any(sees(off_it, s).values())
    counts = research_counts(ws["id"])

    sub.send("active", plan="starter")
    st = plan_state(ws["id"])
    assert st.status == "over_members" and st.members == 10 and not st.writable
    assert "choose which editors stay active" in st.message
    page = client.get(f"/w/{ws['slug']}/billing").text
    assert "Choose who stays active" in page
    choose = client.get(f"/w/{ws['slug']}/billing/editors").text
    assert all(p.email in choose for p in people) and "Pick up to 3" in choose

    keep = [people[0].uid, people[1].uid]  # plus the owner, who always stays
    r = client.post(f"/w/{ws['slug']}/billing/editors", data={"keep": keep})
    assert "7 people are viewers for now" in location(r)
    st = plan_state(ws["id"])
    assert st.status == "active" and st.writable and st.members == 3
    assert write(client, ws["id"]).status_code == 201
    for p in people[:2]:
        assert member(ws["id"], p.uid) == ("editor", None)
    for p in people[2:]:
        assert member(ws["id"], p.uid) == ("viewer", "editor")
    assert len(actions(ws["id"], "member.paused")) == 7
    # paused people lose nothing they could read, and gain nothing they couldn't
    assert all(sees(on_it, s).values()) and not any(sees(off_it, s).values())
    assert on_it.get(f"/w/{ws['slug']}").status_code == 200
    assert on_it.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "x"}).status_code == 403
    assert research_counts(ws["id"])[1:] == counts[1:]  # nothing deleted (one project added above)
    assert "Paused editor" in client.get(f"/w/{ws['slug']}/members").text

    # back on Team: everyone gets their role back by themselves
    sub.send("active", plan="team")
    for p in people:
        assert member(ws["id"], p.uid) == ("editor", None)
    assert len(actions(ws["id"], "member.restored")) == 7
    assert all(sees(on_it, s).values()) and not any(sees(off_it, s).values())
    sub.end()


def test_the_choice_must_fit_the_plan(client, hosted, new_client):
    ws, sub, people = team_with_editors(client, new_client, 4)
    sub.send("active", plan="starter")
    r = client.post(f"/w/{ws['slug']}/billing/editors", data={"keep": [p.uid for p in people[:3]]})
    assert "you picked 4" in location(r)
    outsider = new_client()
    r = client.post(f"/w/{ws['slug']}/billing/editors", data={"keep": [str(uid_of(outsider.email))]})
    assert "current owners and editors" in location(r)
    r = client.post(f"/w/{ws['slug']}/billing/editors", data={"keep": ["not-an-id"]})
    assert "current owners and editors" in location(r)
    assert all(member(ws["id"], p.uid) == ("editor", None) for p in people)
    assert plan_state(ws["id"]).status == "over_members"
    # an editor can't make the choice
    assert people[0].get(f"/w/{ws['slug']}/billing/editors").status_code in (403, 404)
    assert people[0].post(f"/w/{ws['slug']}/billing/editors", data={"keep": [people[0].uid]}).status_code in (403, 404)
    assert all(member(ws["id"], p.uid) == ("editor", None) for p in people)
    sub.end()


def test_the_owner_choosing_and_the_payer_always_stay_active(client, hosted, new_client):
    ws = new_ws(client)
    payer, ed1, ed2, ed3 = new_client(), new_client(), new_client(), new_client()
    payer.uid = join(ws["id"], payer.email, "owner")
    sub = Sub(client, ws["id"], "team", user_id=payer.uid)
    sub.send("active")
    for e in (ed1, ed2, ed3):
        e.uid = join(ws["id"], e.email, "editor")
    sub.send("active", plan="starter")  # five editors on a three-editor plan
    choose = client.get(f"/w/{ws['slug']}/billing/editors").text
    assert "pays for the plan" in choose
    r = client.post(f"/w/{ws['slug']}/billing/editors", data={})  # ticks nobody: only the fixed two stay
    assert "3 people are viewers" in location(r)
    assert member(ws["id"], str(main_user_id())) == ("owner", None)
    assert member(ws["id"], payer.uid) == ("owner", None)
    assert all(member(ws["id"], e.uid) == ("viewer", "editor") for e in (ed1, ed2, ed3))
    # Starter has room for one more now; an owner can give a role back by hand
    r = client.post(f"/w/{ws['slug']}/members/{ed2.uid}/role", data={"role": "editor"})
    assert member(ws["id"], ed2.uid) == ("editor", None)
    r = client.post(f"/w/{ws['slug']}/members/{ed3.uid}/role", data={"role": "editor"})
    assert "includes 3 editors" in location(r) and member(ws["id"], ed3.uid) == ("viewer", "editor")
    # with room again, the earliest paused person gets their role back first
    client.post(f"/w/{ws['slug']}/members/{ed2.uid}/remove")
    with SessionLocal() as db:
        w = db.get(Workspace, ws["id"])
        restored = billing.restore_paused(db, w)
        db.commit()
        assert [m.user_id for m in restored] == [uid_of(ed1.email)]
    assert member(ws["id"], ed1.uid) == ("editor", None) and member(ws["id"], ed3.uid) == ("viewer", "editor")
    sub.end()


def test_nothing_to_choose_when_the_plan_has_room(client, hosted, new_client):
    ws, sub, people = team_with_editors(client, new_client, 4)
    r = client.get(f"/w/{ws['slug']}/billing/editors", follow_redirects=False)
    assert "room for everyone" in location(r)
    r = client.post(f"/w/{ws['slug']}/billing/editors", data={"keep": []})
    assert "room for everyone" in location(r)
    assert all(member(ws["id"], p.uid) == ("editor", None) for p in people)
    sub.end()


def test_paused_people_wait_while_the_plan_has_ended(client, hosted, new_client):
    ws, sub, people = team_with_editors(client, new_client, 4)
    sub.send("active", plan="starter")
    client.post(f"/w/{ws['slug']}/billing/editors", data={"keep": [people[0].uid]})
    sub.end()
    assert plan_state(ws["id"]).status == "lapsed"
    assert all(member(ws["id"], p.uid) == ("viewer", "editor") for p in people[1:])
    again = Sub(client, ws["id"], "business")
    again.send("active")
    assert all(member(ws["id"], p.uid) == ("editor", None) for p in people)
    again.end()


def test_business_to_team_payer_chooses_the_covered_workspace(client, hosted, new_client, mail_on):
    first = new_ws(client)
    sub = Sub(client, first["id"], "business")
    sub.send("active")
    with SessionLocal() as db:
        sub_id = db.get(Workspace, first["id"]).billing_subscription_id
    second = new_ws(client)
    client.post(f"/w/{second['slug']}/billing/use/{sub_id}")
    for ws in (first, second):
        fill(client, write(client, ws["id"]).json(), "coverword")
    counts = {w["id"]: research_counts(w["id"]) for w in (first, second)}
    other_owner = new_client()
    other_owner.follow_redirects = False
    join(second["id"], other_owner.email, "owner")

    sub.send("active", plan="team")
    assert plan_state(first["id"]).status == "active"
    assert plan_state(second["id"]).status == "over_workspaces"
    assert "can choose this workspace instead" in plan_state(second["id"]).message
    page = client.get(f"/w/{second['slug']}/billing").text
    assert "Cover this workspace" in page and f"Your plan covers {first['name']} now." in page
    # only the person who pays can move the plan
    assert "Cover this workspace" not in other_owner.get(f"/w/{second['slug']}/billing").text
    r = other_owner.post(f"/w/{second['slug']}/billing/cover")
    assert "Only the person who pays" in location(r)
    assert plan_state(second["id"]).status == "over_workspaces"

    mail_on.clear()
    r = client.post(f"/w/{second['slug']}/billing/cover")
    assert f"now covers {second['name']}" in location(r) and f"{first['name']} is read-only now" in location(r)
    assert plan_state(second["id"]).writable
    st = plan_state(first["id"])
    assert st.status == "over_workspaces" and not st.writable
    assert write(client, first["id"]).status_code == 402
    assert export_ok(client, first["id"])
    assert {w["id"]: research_counts(w["id"]) for w in (first, second)} == counts
    assert actions(second["id"], "billing.workspace_chosen") and actions(first["id"], "billing.workspace_uncovered")
    mails = [m for m in mail_on if first["slug"] in m.body]
    assert len(mails) == 1 and "read-only" in mails[0].subject and "Nothing has been deleted" in mails[0].body
    assert not [m for m in mail_on if f"/w/{second['slug']}/" in m.body]

    # choosing it again changes nothing; back on Business both work again
    r = client.post(f"/w/{second['slug']}/billing/cover")
    assert "already covers" in location(r)
    sub.send("active", plan="business")
    assert plan_state(first["id"]).writable and plan_state(second["id"]).writable
    sub.end()
