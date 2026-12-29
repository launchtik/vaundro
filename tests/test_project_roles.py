"""Project roles and custom roles (master plan step 74; auth.project_role, app/roles_web.py).

An owner can give a member another role on one project, and on Business make named roles from a fixed list of
permissions. Every route decides through auth.project_workspace_role, so the walks below hold every project route
to the same answer a plain viewer gets, except what a role allows. Downgrades (step 12a rules, as in step 23a):
without the plan a project role that lowers someone still applies, one that raises them and custom roles don't.
"""
import re
import uuid

import pytest
from sqlalchemy import select

from app import auth
from app.db import SessionLocal
from app.models import (AuditEvent, CustomRole, ProjectRole, ReportTemplate, Tag, TagRule, TagVersion,
                        WorkspaceMember)
from tests.helpers import make_project
from tests.test_billing import hosted, main_user_id, new_ws  # noqa: F401
from tests.test_billing_lifecycle import Sub
from tests.test_private_projects import fill, join
from tests.test_security_hardening import _walk

WRITES = {"POST", "PUT", "PATCH", "DELETE"}
PROJECT_ROUTE = re.compile(r"^(?:/api/v1/projects|/p)/\{project_id\}")


def project_writes(app):
    for r in _walk(app.routes):
        path = getattr(r, "path", "")
        if PROJECT_ROUTE.match(path):
            for m in sorted((getattr(r, "methods", None) or set()) & WRITES):
                yield m, path


def probe(c, method, path, pid):
    """Only the project id is real, so a route that lets someone in answers 404/422, not 403, and changes nothing."""
    url = re.sub(r"\{([^}:]+)(:[^}]+)?\}", lambda m: pid if m.group(1) == "project_id" else
                 (str(uuid.uuid4()) if m.group(1).endswith("id") else "x"), path)
    return c.request(method, url, follow_redirects=False).status_code


def let_in(code):
    return code != 403 and code < 500


def set_role(client, pid, uid, role):
    r = client.post(f"/p/{pid}/roles", data={"user_id": uid, "role": role}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return r


def make_custom_role(client, slug, name, perms):
    r = client.post(f"/w/{slug}/roles", data={"name": name, "permissions": perms}, follow_redirects=False)
    assert r.status_code == 303, r.text
    with SessionLocal() as db:
        return str(db.scalar(select(CustomRole.id).where(CustomRole.name == name).order_by(CustomRole.created_at.desc())))


def give(client, slug, uid, role):
    r = client.post(f"/w/{slug}/members/{uid}/role", data={"role": role}, follow_redirects=False)
    assert r.status_code == 303, r.text


@pytest.fixture
def team(client, new_client):
    ws, p = make_project(client, "Roles study")
    other = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Other study"}).json()
    t, _ = fill(client, p, "rolesword")
    ed, vi, cu = new_client(), new_client(), new_client()
    ed.uid, vi.uid, cu.uid = (join(ws["id"], ed.email, "editor"), join(ws["id"], vi.email, "viewer"),
                              join(ws["id"], cu.email, "viewer"))
    return {"ws": ws, "p": p, "other": other, "t": t, "ed": ed, "vi": vi, "cu": cu}


def test_area_for():
    pid = str(uuid.uuid4())
    assert auth.area_for(f"/p/{pid}") == "interviews"
    assert auth.area_for(f"/api/v1/projects/{pid}", "DELETE") is None and auth.area_for(f"/p/{pid}/", "PATCH") is None
    assert auth.area_for(f"/p/{pid}/t/x") == "highlights"
    assert auth.area_for(f"/p/{pid}/t/x/edit") == "interviews"
    assert auth.area_for(f"/p/{pid}/t/x/ai/summary") == "ai"
    assert auth.area_for(f"/api/v1/projects/{pid}/transcripts/x") == "interviews"
    assert auth.area_for(f"/api/v1/projects/{pid}/transcripts/x/ai/summary") == "ai"
    assert auth.area_for(f"/api/v1/projects/{pid}/highlights/x") == "highlights"
    assert auth.area_for(f"/p/{pid}/r/x/publish") == "reports"
    assert auth.area_for(f"/p/{pid}/d/x/edit") == "decisions"
    assert auth.area_for(f"/p/{pid}/r/x/history/v/restore") == "reports"
    for settings in ("edit", "delete", "private", "people", "shared", "roles"):
        assert auth.area_for(f"/p/{pid}/{settings}") is None
    assert auth.area_for("/w/team/tags") is None
    assert auth.area_for(f"/p/{pid}/h/x/collect", "POST") is None


def test_lowered_editor_gets_exactly_what_a_viewer_gets_on_every_route(app, client, team):
    p, ed, vi = team["p"], team["ed"], team["vi"]
    set_role(client, p["id"], ed.uid, "viewer")
    leaks, checked = [], 0
    for method, path in project_writes(app):
        v, e = probe(vi, method, path, p["id"]), probe(ed, method, path, p["id"])
        checked += 1
        if let_in(e) and not let_in(v):
            leaks.append((method, path, e, v))
    assert checked > 60 and not leaks, leaks
    # still an editor everywhere else
    assert ed.post(f"/api/v1/projects/{team['other']['id']}/transcripts",
                   json={"title": "Elsewhere", "body": "Still an editor here."}).status_code == 201
    assert ed.post(f"/api/v1/projects/{p['id']}/transcripts", json={"title": "No", "body": "x"}).status_code == 403
    page = ed.get(f"/p/{p['id']}").text
    assert 'action="/p/' + p["id"] + '/transcripts/paste"' not in page  # edit controls hidden
    # reading stays: pages, API and search
    assert ed.get(f"/api/v1/projects/{p['id']}/transcripts/{team['t']['id']}").status_code == 200


def test_raised_viewer_edits_only_that_project(client, team):
    p, vi = team["p"], team["vi"]
    set_role(client, p["id"], vi.uid, "editor")
    assert vi.post(f"/api/v1/projects/{p['id']}/transcripts", json={"title": "Yes", "body": "Now I can."}).status_code == 201
    assert vi.post(f"/api/v1/projects/{team['other']['id']}/transcripts",
                   json={"title": "No", "body": "Not here."}).status_code == 403
    assert vi.post(f"/p/{p['id']}/private", follow_redirects=False).status_code in (303, 402)  # an editor's setting
    # only owners set project roles
    assert vi.post(f"/p/{p['id']}/roles", data={"user_id": vi.uid, "role": "editor"},
                   follow_redirects=False).status_code == 403
    with SessionLocal() as db:
        assert db.scalar(select(AuditEvent.id).where(AuditEvent.action == "project.role_set")) is not None
    # taking it off gives the workspace role back; leaving the workspace forgets it
    assert client.post(f"/p/{p['id']}/roles/{vi.uid}/remove", follow_redirects=False).status_code == 303
    assert vi.post(f"/api/v1/projects/{p['id']}/transcripts", json={"title": "No", "body": "x"}).status_code == 403
    set_role(client, p["id"], vi.uid, "editor")
    with SessionLocal() as db:
        auth.forget_project_access(db, uuid.UUID(team["ws"]["id"]), uuid.UUID(vi.uid))
        db.commit()
        assert db.get(ProjectRole, (uuid.UUID(p["id"]), uuid.UUID(vi.uid))) is None


def test_owners_have_no_project_role_and_private_stays_private(client, team):
    p, vi = team["p"], team["vi"]
    r = client.post(f"/p/{p['id']}/roles", data={"user_id": main_user_id(), "role": "viewer"}, follow_redirects=False)
    assert r.status_code == 303
    with SessionLocal() as db:
        assert db.get(ProjectRole, (uuid.UUID(p["id"]), uuid.UUID(main_user_id()))) is None
    set_role(client, p["id"], vi.uid, "editor")
    assert client.post(f"/p/{p['id']}/private", follow_redirects=False).status_code == 303
    # an editor role here doesn't let them see a private project they aren't on
    assert vi.get(f"/api/v1/projects/{p['id']}").status_code == 404
    assert vi.post(f"/api/v1/projects/{p['id']}/transcripts", json={"title": "No", "body": "x"}).status_code == 404


def test_custom_role_changes_only_what_it_lists_on_every_route(app, client, team):
    ws, p, vi, cu = team["ws"], team["p"], team["vi"], team["cu"]
    rid = make_custom_role(client, ws["slug"], "Researcher", ["interviews", "highlights"])
    give(client, ws["slug"], cu.uid, f"custom:{rid}")
    page = client.get(f"/w/{ws['slug']}/members").text
    assert "Researcher" in page and f'value="custom:{rid}" selected' in page
    wrong, checked = [], 0
    for method, path in project_writes(app):
        area = auth.area_for(path.replace("{project_id}", p["id"]), method)
        v, c = probe(vi, method, path, p["id"]), probe(cu, method, path, p["id"])
        checked += 1
        if area in ("interviews", "highlights"):
            if c == 403:
                wrong.append(("refused", method, path))
        elif let_in(c) and not let_in(v):
            wrong.append(("let in", method, path, c))
    assert checked > 60 and not wrong, wrong
    t = cu.post(f"/api/v1/projects/{p['id']}/transcripts", json={"title": "Mine", "body": "A researcher wrote this."})
    assert t.status_code == 201
    assert cu.post(f"/p/{p['id']}/reports", data={"title": "Not mine"}, follow_redirects=False).status_code == 403
    # workspace-wide they are a viewer: tags, collections and the like
    assert cu.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "nope"}).status_code == 403
    # a project role overrides the custom role
    set_role(client, p["id"], cu.uid, "viewer")
    assert cu.post(f"/api/v1/projects/{p['id']}/transcripts", json={"title": "No", "body": "x"}).status_code == 403
    client.post(f"/p/{p['id']}/roles/{cu.uid}/remove")
    # promoting them clears the custom role (trigger); deleting the role makes its people viewers
    give(client, ws["slug"], cu.uid, "editor")
    give(client, ws["slug"], cu.uid, "viewer")
    with SessionLocal() as db:
        assert db.get(WorkspaceMember, (uuid.UUID(ws["id"]), uuid.UUID(cu.uid))).custom_role_id is None
    give(client, ws["slug"], cu.uid, f"custom:{rid}")
    assert client.post(f"/w/{ws['slug']}/roles/{rid}/delete", follow_redirects=False).status_code == 303
    assert cu.post(f"/api/v1/projects/{p['id']}/transcripts", json={"title": "No", "body": "x"}).status_code == 403


def _tags(client, team):
    ws, p = team["ws"], team["p"]
    made = [client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": n, "color": "#112233", "project_id": pid}).json()
            for n, pid in (("Shared original", None), ("Own original", p["id"]))]
    return [t["id"] for t in made]


def _tag_now(tag_id):
    with SessionLocal() as db:
        t = db.get(Tag, uuid.UUID(tag_id))
        return t.name, t.color


@pytest.mark.parametrize("how", ["project editor", "custom role"])
def test_shared_tags_need_a_workspace_editor(client, team, how):
    """Editing tags on a project page must not reach the tags every project shares, private ones included
    (reported by Erlend Røsvik, Intelliapp AS)."""
    ws, p = team["ws"], team["p"]
    shared, own = _tags(client, team)
    if how == "project editor":
        c = team["vi"]
        set_role(client, p["id"], c.uid, "editor")
    else:
        c = team["cu"]
        give(client, ws["slug"], c.uid, f"custom:{make_custom_role(client, ws['slug'], 'Highlighter', ['highlights'])}")

    def save(who, *rows):
        return who.post(f"/p/{p['id']}/tags", follow_redirects=False, data={
            "tag_id": list(rows), "name": [f"Renamed {i}" for i in rows], **{f"color-{i}": "#ff0000" for i in rows}})

    assert save(c, shared).status_code == 403 and save(c, own, shared).status_code == 403
    assert _tag_now(shared) == ("Shared original", "#112233") and _tag_now(own) == ("Own original", "#112233")
    assert save(c, own).status_code == 303 and _tag_now(own) == (f"Renamed {own}", "#ff0000")
    # the page offers what they can do and nothing that would be refused
    page = c.get(f"/p/{p['id']}").text
    assert f'name="tag_id" value="{own}"' in page and f'name="tag_id" value="{shared}"' not in page
    assert "/delete?next=" not in page.split('id="tags"')[1].split("</details>")[0] and "New project tag" not in page
    # a workspace editor still edits both here
    assert save(team["ed"], own, shared).status_code == 303 and _tag_now(shared)[0] == f"Renamed {shared}"
    page = team["ed"].get(f"/p/{p['id']}").text
    assert f'name="tag_id" value="{shared}"' in page and "New project tag" in page


def test_lowered_editor_cannot_change_the_projects_own_tags_through_the_workspace(client, team):
    ws, p, ed = team["ws"], team["p"], team["ed"]
    shared, own = _tags(client, team)
    set_role(client, p["id"], ed.uid, "viewer")
    w, api = f"/w/{ws['slug']}/tags", f"/api/v1/workspaces/{ws['id']}/tags"
    tries = [ed.post(w, data={"name": "New", "project_id": p["id"]}, follow_redirects=False),
             ed.post(f"{w}/{own}/edit", data={"name": "Changed"}, follow_redirects=False),
             ed.post(f"{w}/{own}/delete", follow_redirects=False),
             ed.post(f"{w}/{own}/history/{uuid.uuid4()}/restore", follow_redirects=False),
             ed.post(api, json={"name": "New", "project_id": p["id"]}),
             ed.patch(f"{api}/{own}", json={"name": "Changed"}), ed.delete(f"{api}/{own}")]
    assert [r.status_code for r in tries] == [403] * 7 and _tag_now(own) == ("Own original", "#112233")
    assert ed.get(f"{w}/{own}/history").status_code == 200  # reading stays
    # shared tags and other projects' tags are still theirs to change
    assert ed.patch(f"{api}/{shared}", json={"name": "Shared changed"}).status_code == 200
    assert ed.post(api, json={"name": "New", "project_id": team["other"]["id"]}).status_code == 201


def test_project_editor_cannot_change_the_workspaces_templates_or_collections(client, team):
    ws, p, vi, ed = team["ws"], team["p"], team["vi"], team["ed"]
    set_role(client, p["id"], vi.uid, "editor")
    r = client.post(f"/p/{p['id']}/reports", data={"title": "Shape"}, follow_redirects=False)
    report = r.headers["location"].split("?")[0].split("#")[0]
    hid = client.get(f"/api/v1/projects/{p['id']}/highlights").json()[0]["id"]

    def templates():
        with SessionLocal() as db:
            return {t.name: (t.id, t.project_id) for t in db.scalars(
                select(ReportTemplate).where(ReportTemplate.workspace_id == uuid.UUID(ws["id"])))}

    def save(who, name, scope):
        return who.post(f"{report}/template", data={"name": name, "scope": scope}, follow_redirects=False).status_code

    assert save(vi, "Mine", "workspace") == 403 and save(vi, "Mine", "project") == 303
    assert save(ed, "Everyone's", "workspace") == 303
    have = templates()
    assert have["Mine"][1] is not None and have["Everyone's"][1] is None

    def drop(who, name):
        return who.post(f"/p/{p['id']}/report-templates/{have[name][0]}/delete", follow_redirects=False).status_code

    everyones = have["Everyone's"][0]
    page = vi.get(f"/p/{p['id']}/reports").text
    assert f"{have['Mine'][0]}/delete" in page and f"{everyones}/delete" not in page
    assert 'name="scope" value="workspace"' not in vi.get(report).text
    assert drop(vi, "Everyone's") == 403 and "Everyone's" in templates()
    assert drop(vi, "Mine") == 303 and drop(ed, "Everyone's") == 303 and templates() == {}
    # collections are the workspace's too
    for url, data in ((f"/p/{p['id']}/h/{hid}/collect", {"name": "New"}),
                      (f"/p/{p['id']}/highlights/collect", {"name": "New", "untagged": "1"})):
        assert vi.post(url, data=data, follow_redirects=False).status_code == 403
        assert ed.post(url, data=data, follow_redirects=False).status_code == 303
    assert "Add to collection" not in vi.get(f"/p/{p['id']}/h/{hid}").text
    assert "Add to collection" in ed.get(f"/p/{p['id']}/h/{hid}").text


def test_lowered_editor_cannot_retag_the_project_through_the_workspace(client, team):
    """Applying a tagging rule and restoring a tag's version change highlights in many projects: not in one where
    this editor was made a viewer."""
    ws, p, ed = team["ws"], team["p"], team["ed"]
    fill(client, team["other"], "rolesword")
    shared, own = _tags(client, team)

    def tagged(tag_id):
        return {pid: len(client.get(f"/api/v1/projects/{pid}/highlights", params={"tag_id": tag_id}).json())
                for pid in (p["id"], team["other"]["id"])}

    set_role(client, p["id"], ed.uid, "viewer")
    rules = f"/w/{ws['slug']}/tag-rules"
    word = client.get(f"/api/v1/projects/{p['id']}/highlights").json()[0]["text"].split()[0]
    assert ed.post(rules, data={"tag_id": own, "phrases": word, "action": "add"}, follow_redirects=False).status_code == 403
    assert ed.post(rules, data={"tag_id": shared, "phrases": word, "action": "add"}, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        rule = db.scalar(select(TagRule).where(TagRule.workspace_id == uuid.UUID(ws["id"])))
        rid = rule.id
    page = ed.get(rules).text
    assert f'value="{shared}"' in page and f'value="{own}"' not in page  # offers only what they can change
    ed.post(f"{rules}/{rid}/apply")
    assert tagged(shared)[p["id"]] == 0 and tagged(shared)[team["other"]["id"]] > 0
    client.post(f"{rules}/{rid}/apply")  # an owner's reaches both
    assert tagged(shared)[p["id"]] > 0
    before = tagged(shared)
    with SessionLocal() as db:  # a version from before anything carried the tag
        v = TagVersion(tag_id=uuid.UUID(shared), saved_at=auth.now(), snapshot={"item": {"name": "Shared original"},
                                                                               "highlights": []})
        db.add(v)
        db.commit()
        vid = v.id
    r = ed.post(f"/w/{ws['slug']}/tags/{shared}/history/{vid}/restore", follow_redirects=False)
    assert r.status_code == 303, r.text
    assert tagged(shared) == {p["id"]: before[p["id"]], team["other"]["id"]: 0}


def test_custom_role_rules(client, new_client, team):
    ws = team["ws"]
    for name, perms, why in (("viewer", ["ai"], "built-in"), ("", ["ai"], "name"), ("Empty", [], "Tick")):
        r = client.post(f"/w/{ws['slug']}/roles", data={"name": name, "permissions": perms}, follow_redirects=False)
        assert r.status_code == 303
        with SessionLocal() as db:
            assert db.scalar(select(CustomRole.id).where(CustomRole.workspace_id == uuid.UUID(ws["id"]))) is None
    make_custom_role(client, ws["slug"], "Analyst", ["ai", "made-up"])
    with SessionLocal() as db:
        assert db.scalar(select(CustomRole.permissions).where(CustomRole.name == "Analyst")) == ["ai"]
    assert client.post(f"/w/{ws['slug']}/roles", data={"name": "analyst", "permissions": ["ai"]},
                       follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        assert len(db.scalars(select(CustomRole).where(CustomRole.workspace_id == uuid.UUID(ws["id"]))).all()) == 1
    # only owners; a role from another workspace can't be given
    assert team["ed"].post(f"/w/{ws['slug']}/roles", data={"name": "X", "permissions": ["ai"]},
                           follow_redirects=False).status_code == 403
    other, _ = make_project(client, "Other team")
    rid = make_custom_role(client, other["slug"], "Elsewhere", ["reports"])
    assert client.post(f"/w/{ws['slug']}/members/{team['cu'].uid}/role", data={"role": f"custom:{rid}"},
                       follow_redirects=False).status_code == 404


def test_export_and_import_keep_project_roles_and_custom_roles(client, team):
    from tests.test_workspace_import import do_import, empty_ws, export_zip
    ws, p, ed, cu = team["ws"], team["p"], team["ed"], team["cu"]
    set_role(client, p["id"], ed.uid, "viewer")
    rid = make_custom_role(client, ws["slug"], "Tagger", ["highlights"])
    give(client, ws["slug"], cu.uid, f"custom:{rid}")
    data = export_zip(client, ws)
    target = empty_ws(client)
    r = do_import(client, target, data)
    assert r.status_code in (200, 303), r.text
    with SessionLocal() as db:
        tid = uuid.UUID(target["id"])
        cr = db.scalar(select(CustomRole).where(CustomRole.workspace_id == tid))
        assert cr is not None and cr.name == "Tagger" and cr.permissions == ["highlights"]
        assert db.get(WorkspaceMember, (tid, uuid.UUID(cu.uid))).custom_role_id == cr.id
        roles = db.scalars(select(ProjectRole).where(ProjectRole.user_id == uuid.UUID(ed.uid))).all()
        assert len(roles) == 2 and {r.role for r in roles} == {"viewer"}


# --- plans and downgrades (step 12a rules, next to step 23a) -------------------------------------------------

def test_downgrades_never_open_anything_up(client, new_client, hosted):
    ws = new_ws(client)
    sub = Sub(client, ws["id"], "business")
    sub.send()
    p = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Study"}).json()
    ed, vi, cu = new_client(), new_client(), new_client()
    ed.uid, vi.uid, cu.uid = (join(ws["id"], ed.email, "editor"), join(ws["id"], vi.email, "viewer"),
                              join(ws["id"], cu.email, "viewer"))
    set_role(client, p["id"], ed.uid, "viewer")
    set_role(client, p["id"], vi.uid, "editor")
    rid = make_custom_role(client, ws["slug"], "Researcher", ["interviews"])
    give(client, ws["slug"], cu.uid, f"custom:{rid}")

    def can_add(c):
        return c.post(f"/api/v1/projects/{p['id']}/transcripts",
                      json={"title": "T", "body": f"Words here {uuid.uuid4()}."}).status_code

    assert (can_add(ed), can_add(vi), can_add(cu)) == (403, 201, 201)

    sub.send(plan="team")  # Team: project roles yes, custom roles no
    assert (can_add(ed), can_add(vi), can_add(cu)) == (403, 201, 403)
    page = client.get(f"/w/{ws['slug']}/members").text
    assert "custom role, which is not applied" in page
    assert client.post(f"/w/{ws['slug']}/roles", data={"name": "New", "permissions": ["ai"]},
                       follow_redirects=False).status_code in (402, 303)
    with SessionLocal() as db:
        assert db.scalar(select(CustomRole.id).where(CustomRole.name == "New")) is None

    sub.send(plan="starter")  # Starter: only the lowering project role still applies
    assert can_add(ed) == 403 and can_add(vi) == 403 and can_add(cu) == 403
    page = client.get(f"/p/{p['id']}").text
    assert "not applied" in page
    # narrowing still works without the plan; widening doesn't
    assert client.post(f"/p/{p['id']}/roles", data={"user_id": vi.uid, "role": "editor"},
                       follow_redirects=False).status_code in (402, 303)
    with SessionLocal() as db:
        assert db.get(ProjectRole, (uuid.UUID(p["id"]), uuid.UUID(cu.uid))) is None
    client.post(f"/p/{p['id']}/roles", data={"user_id": cu.uid, "role": "editor"})
    with SessionLocal() as db:
        assert db.get(ProjectRole, (uuid.UUID(p["id"]), uuid.UUID(cu.uid))) is None
    set_role(client, p["id"], cu.uid, "viewer")
    assert client.post(f"/p/{p['id']}/roles/{vi.uid}/remove", follow_redirects=False).status_code == 303
    assert client.post(f"/w/{ws['slug']}/roles/{rid}/delete", follow_redirects=False).status_code == 303
    # nothing was deleted by the plan changes themselves: the lowering role is still there
    with SessionLocal() as db:
        assert db.get(ProjectRole, (uuid.UUID(p["id"]), uuid.UUID(ed.uid))).role == "viewer"
