"""The workspace's menu is a sidebar on the left: the workspace, its projects, Members, and for owners an Admin
list. Other members don't see the Admin list. On phones it slides in from the left (side.js)."""
import re

from tests.helpers import make_project
from tests.test_auth import add_member


def _side(html: str) -> str:
    m = re.search(r'<nav class="side" id="side"[^>]*>(.*?)</nav>', html, re.S)
    assert m, "no sidebar"
    return m[1]


def _admin_links(html: str) -> list[str]:
    m = re.search(r'<ul class="side-list side-admin">(.*?)</ul>', _side(html), re.S)
    return re.findall(r'<a href="([^"]+)"', m[1]) if m else []


def test_owner_sees_admin_list_and_others_do_not(client, new_client):
    ws, proj = make_project(client)
    slug = ws["slug"]
    page = client.get(f"/p/{proj['id']}").text
    assert _admin_links(page) == [f"/w/{slug}/audit", f"/w/{slug}/access", f"/w/{slug}/settings"]
    assert "side.js" in page and "menu.js" not in page and "admin-menu" not in page
    settings = client.get(f"/w/{slug}/settings").text
    assert f'<a href="/w/{slug}/settings" aria-current="page">Settings</a>' in _side(settings)

    editor = new_client()
    add_member(client, ws, editor.email, "editor")
    page = editor.get(f"/p/{proj['id']}").text
    assert _admin_links(page) == [] and "side-admin" not in page
    assert f'/w/{slug}/members"' in _side(page)


def test_sidebar_lists_projects_and_marks_the_current_one(client, new_client):
    ws, proj = make_project(client, name="Zebra study")
    client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "alpha study"})
    side = _side(client.get(f"/p/{proj['id']}").text)
    names = re.findall(r'<a href="/p/[^"]+" title="([^"]+)"', side)
    assert "Zebra study" in names
    assert names.index("alpha study") < names.index("Zebra study")      # by name, case ignored
    assert re.search(rf'<a href="/p/{proj["id"]}" title="Zebra study" aria-current="page">', side)
    assert "+ New project" in side
    # a project's sub-page keeps the project marked, as "true" rather than "page"
    hl = _side(client.get(f"/p/{proj['id']}/highlights").text)
    assert re.search(rf'<a href="/p/{proj["id"]}" title="Zebra study" aria-current="true">', hl)

    viewer = new_client()
    add_member(client, ws, viewer.email, "viewer")
    side = _side(viewer.get(f"/p/{proj['id']}").text)
    assert "Zebra study" in side and "+ New project" not in side


def test_menu_button_and_fold_button(client):
    _, proj = make_project(client)
    page = client.get(f"/p/{proj['id']}").text
    assert re.search(r'<button[^>]*class="side-menu"[^>]*aria-controls="side"[^>]*aria-expanded="false"', page)
    assert re.search(r'<button[^>]*class="side-fold"[^>]*aria-controls="side"', page)
    assert "side-head.js" in page


def test_signed_out_pages_have_no_sidebar(app, client):
    from fastapi.testclient import TestClient
    with TestClient(app) as anon:
        page = anon.get("/login").text
    assert 'id="side"' not in page and "has-side" not in page
