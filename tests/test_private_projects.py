"""Private projects (auth.can_see_project, auth.hidden_project_ids).

Only the workspace's owners and the people on a private project see it, in every listing, search, tag count,
API call and MCP tool. Billing feature "private_projects": Team and Business on the hosted service; every
self-hosted server has it.
"""
import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from sqlalchemy import select

from app import auth
from app.db import SessionLocal
from app.mcp_server import mcp
from app.models import AuditEvent, ProjectMember, User
from tests.helpers import api_token, make_project
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401
from tests.test_plan_features import end_plan

SECRET_WORD = "zeppelinmarmalade"


def join(ws_id, email, role):
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.email == email))
        auth.add_member(db, ws_id, uid, role)
        db.commit()
        return str(uid)


def leave(ws_id, uid):
    with SessionLocal() as db:
        from app.models import WorkspaceMember
        auth.forget_project_access(db, ws_id, uid)
        db.delete(db.get(WorkspaceMember, (ws_id, uid)))
        db.commit()


def fill(client, proj, word):
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts",
                    json={"title": f"Interview about {word}", "body": f"We talked about {word} for a while."}).json()
    tag = client.post(f"/api/v1/workspaces/{proj['workspace_id']}/tags",
                      json={"name": f"tag-{word}", "project_id": proj["id"]}).json()
    client.post(f"/api/v1/projects/{proj['id']}/highlights",
                json={"transcript_id": t["id"], "start_offset": 0, "end_offset": 20, "tag_ids": [tag["id"]]})
    return t, tag


def mcp_call(token, name, **args):
    os.environ["VAUNDRO_TOKEN"] = token

    async def go():
        async with Client(mcp) as c:
            return (await c.call_tool(name, args)).data
    try:
        return asyncio.run(go())
    finally:
        os.environ.pop("VAUNDRO_TOKEN", None)


@pytest.fixture
def setup(client, new_client):
    ws, open_p = make_project(client, "Open study")
    secret = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Secret study"}).json()
    fill(client, open_p, "openword")
    t, tag = fill(client, secret, SECRET_WORD)
    ed, vi = new_client(), new_client()
    ed.uid, vi.uid = join(ws["id"], ed.email, "editor"), join(ws["id"], vi.email, "viewer")
    r = client.post(f"/p/{secret['id']}/private", follow_redirects=False)
    assert r.status_code == 303
    return {"ws": ws, "open": open_p, "secret": secret, "t": t, "tag": tag, "ed": ed, "vi": vi}


def sees(c, s):
    """Every way a member could come across the secret project, and whether each shows it."""
    ws, secret = s["ws"], s["secret"]
    return {
        "page": c.get(f"/p/{secret['id']}").status_code == 200,
        "workspace": "Secret study" in c.get(f"/w/{ws['slug']}").text,
        "search": f"/p/{secret['id']}/t/" in c.get(f"/w/{ws['slug']}/search", params={"q": SECRET_WORD}).text,
        "highlights": SECRET_WORD in c.get(f"/w/{ws['slug']}/highlights").text,
        "api_list": "Secret study" in c.get(f"/api/v1/workspaces/{ws['id']}/projects").text,
        "api_transcripts": c.get(f"/api/v1/projects/{secret['id']}/transcripts").status_code == 200,
        "api_search": SECRET_WORD in c.get(f"/api/v1/workspaces/{ws['id']}/search", params={"q": SECRET_WORD}).text,
        "api_tags": f"tag-{SECRET_WORD}" in c.get(f"/api/v1/workspaces/{ws['id']}/tags").text,
    }


def test_private_project_is_hidden_from_everyone_not_on_it(client, setup):
    s = setup
    assert all(sees(client, s).values())  # the owner sees everything
    assert not any(sees(s["ed"], s).values()), sees(s["ed"], s)
    assert not any(sees(s["vi"], s).values())
    # the open project is unaffected
    assert "Open study" in s["ed"].get(f"/w/{s['ws']['slug']}").text
    # no way in through tags or the transcript either
    ws_id, tag_id = s["ws"]["id"], s["tag"]["id"]
    assert s["ed"].patch(f"/api/v1/workspaces/{ws_id}/tags/{tag_id}", json={"name": "x"}).status_code == 404
    assert s["ed"].get(f"/w/{s['ws']['slug']}/highlights", params={"tag": tag_id}).status_code == 404
    assert s["ed"].get(f"/p/{s['secret']['id']}/t/{s['t']['id']}").status_code == 404
    assert s["ed"].post(f"/p/{s['secret']['id']}/shared", follow_redirects=False).status_code == 404
    # the tags endpoint answers the same for a private project as for one that doesn't exist
    assert s["ed"].get(f"/api/v1/workspaces/{ws_id}/tags", params={"project_id": s["secret"]["id"]}).status_code == 404
    assert s["ed"].get(f"/api/v1/workspaces/{ws_id}/tags",
                       params={"project_id": "00000000-0000-0000-0000-000000000000"}).status_code == 404
    # the workspaces overview counts only what they can see: one project, its one tag
    from app.web import _workspace_overview
    wid = uuid.UUID(ws_id)
    with SessionLocal() as db:
        hidden = auth.hidden_project_ids(db, db.get(User, uuid.UUID(s["ed"].uid)), [wid])
        o = _workspace_overview(db, [wid], hidden)[wid]
        everything = _workspace_overview(db, [wid], [])[wid]
    assert (o["projects"], o["tags"]) == (1, 1) and (everything["projects"], everything["tags"]) == (2, 2)
    # the owner's page says it is private; the editor who made it private would be listed, the owner isn't
    page = client.get(f"/p/{s['secret']['id']}").text
    assert "Private</span>" in page and "Workspace owners only." in page


def test_mcp_tools_hide_it_too(client, setup):
    s = setup
    tok = api_token(s["ed"].email)
    listed = mcp_call(tok, "list_projects", workspace=s["ws"]["slug"])
    assert [p["name"] for p in listed["workspaces"][0]["projects"]] == ["Open study"]
    assert not mcp_call(tok, "search", query=SECRET_WORD, workspace=s["ws"]["slug"])["results"]
    with pytest.raises(ToolError):
        mcp_call(tok, "get_transcript", transcript_id=s["t"]["id"])
    with pytest.raises(ToolError):
        mcp_call(tok, "list_transcripts", project_id=s["secret"]["id"])
    tags = mcp_call(tok, "list_tags", workspace=s["ws"]["slug"])["tags"]
    assert f"tag-{SECRET_WORD}" not in {t["name"] for t in tags}
    owner = mcp_call(api_token("owner@example.com"), "list_projects", workspace=s["ws"]["slug"])
    assert {p["name"]: p["private"] for p in owner["workspaces"][0]["projects"]} == {"Open study": False,
                                                                                   "Secret study": True}


def test_adding_and_removing_people(client, setup):
    s = setup
    pid = s["secret"]["id"]
    page = client.get(f"/p/{pid}").text
    assert s["ed"].email in page and s["vi"].email in page  # both can be added
    client.post(f"/p/{pid}/people", data={"user_id": s["vi"].uid})
    assert all(sees(s["vi"], s).values()) and not any(sees(s["ed"], s).values())
    # a viewer on the project still only reads it
    assert s["vi"].post(f"/api/v1/projects/{pid}/transcripts", json={"title": "x", "body": "y"}).status_code == 403
    client.post(f"/p/{pid}/people", data={"user_id": s["ed"].uid})
    assert all(sees(s["ed"], s).values())
    # an editor on the project can take themselves off
    r = s["ed"].post(f"/p/{pid}/people/{s['ed'].uid}/remove", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(f"/w/{s['ws']['slug']}?")
    assert not any(sees(s["ed"], s).values())
    # leaving the workspace takes someone off its private projects for good
    leave(s["ws"]["id"], s["vi"].uid)
    join(s["ws"]["id"], s["vi"].email, "viewer")
    assert not any(sees(s["vi"], s).values())
    with SessionLocal() as db:
        actions = set(db.scalars(select(AuditEvent.action).where(AuditEvent.workspace_id == s["ws"]["id"])))
    assert {"project.made_private", "project.person_added", "project.person_removed"} <= actions


def test_an_editor_who_makes_it_private_stays_on_it(client, setup):
    s = setup
    pid = s["open"]["id"]
    s["ed"].post(f"/p/{pid}/private")
    assert s["ed"].get(f"/p/{pid}").status_code == 200
    assert s["vi"].get(f"/p/{pid}").status_code == 404
    assert s["ed"].email in client.get(f"/p/{pid}").text


def test_showing_it_to_the_whole_workspace(client, setup):
    s = setup
    pid = s["secret"]["id"]
    client.post(f"/p/{pid}/people", data={"user_id": s["ed"].uid})
    client.post(f"/p/{pid}/shared")
    assert all(sees(s["vi"], s).values())
    with SessionLocal() as db:
        assert db.scalar(select(ProjectMember).where(ProjectMember.project_id == pid)) is None


def test_owners_are_never_listed_or_hidden(client, setup):
    s = setup
    with SessionLocal() as db:
        owner_id = str(db.scalar(select(User.id).where(User.email == "owner@example.com")))
    client.post(f"/p/{s['secret']['id']}/people", data={"user_id": owner_id})
    with SessionLocal() as db:
        assert db.scalar(select(ProjectMember).where(ProjectMember.project_id == s["secret"]["id"])) is None
    # an editor made owner sees it without being added
    join(s["ws"]["id"], s["ed"].email, "owner")
    assert all(sees(s["ed"], s).values())


def test_hosted_plans(client, hosted, new_client):
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="starter")
    p = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Plans study"}).json()
    page = client.get(f"/p/{p['id']}").text
    assert "Make private" not in page and "Team plan</span>" in page
    # a form post is sent back to the page with the reason (billing.FeatureLocked)
    r = client.post(f"/p/{p['id']}/private")
    assert "Private projects are on the Team and Business plans" in r.text and "Private</span>" not in r.text

    later = datetime.now(timezone.utc) + timedelta(seconds=5)
    put_on_plan(client, ws["id"], plan="team", sid=sid, modified=later)
    ed = new_client()
    ed.uid = join(ws["id"], ed.email, "editor")
    assert client.post(f"/p/{p['id']}/private", follow_redirects=False).status_code == 303
    assert ed.get(f"/p/{p['id']}").status_code == 404

    # back on Starter, the project stays private: a plan change never shows anyone more than before
    put_on_plan(client, ws["id"], plan="starter", sid=sid, modified=later + timedelta(seconds=5))
    assert ed.get(f"/p/{p['id']}").status_code == 404
    client.post(f"/p/{p['id']}/people", data={"user_id": ed.uid})
    assert ed.get(f"/p/{p['id']}").status_code == 404
    page = client.get(f"/p/{p['id']}").text
    assert "Adding people" in page and "Show to the whole workspace" in page
    # after the plan ends the workspace is read-only, but access can still be narrowed and opened again
    client.post(f"/p/{p['id']}/private")
    end_plan(client, ws["id"], sid, "starter")
    page = client.get(f"/p/{p['id']}").text
    assert "Show to the whole workspace" in page
    assert client.post(f"/p/{p['id']}/shared", follow_redirects=False).status_code == 303
    assert ed.get(f"/p/{p['id']}").status_code == 200
