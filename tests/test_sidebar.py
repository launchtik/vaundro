"""The workspace's menu is a floating sidebar on the left: the workspace, its projects with the open one's sections,
Members, Collections and All tools. Admin pages sit on All tools, for owners only. On phones it slides in (side.js)."""
import re

from tests.helpers import make_project
from tests.test_auth import add_member


def _side(html: str) -> str:
    m = re.search(r'<nav class="side" id="side"[^>]*>(.*?)</nav>', html, re.S)
    assert m, "no sidebar"
    return m[1]


ADMIN = ("/audit", "/access", "/settings")


def test_owner_sees_admin_tools_and_others_do_not(client, new_client):
    ws, proj = make_project(client)
    slug = ws["slug"]
    page = client.get(f"/p/{proj['id']}").text
    side = _side(page)
    assert f'href="/w/{slug}/tools"' in side and not any(f'"/w/{slug}{a}"' in side for a in ADMIN)
    assert "side.js" in page and "menu.js" not in page and "admin-menu" not in page
    tools = client.get(f"/w/{slug}/tools").text
    assert all(f'href="/w/{slug}{a}"' in tools for a in ADMIN)
    assert f'href="/w/{slug}/tools" aria-current="page"' in _side(tools)

    editor = new_client()
    add_member(client, ws, editor.email, "editor")
    tools = editor.get(f"/w/{slug}/tools").text
    assert not any(f'href="/w/{slug}{a}"' in tools for a in ADMIN)
    assert f'/w/{slug}/members"' in _side(editor.get(f"/p/{proj['id']}").text)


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


def test_light_by_default_with_a_dark_switch(client):
    """Light is the default look (base.html renders data-mode="light"); the sidebar's Dark/Light switch keeps dark
    per browser. side-head.js applies a saved choice in <head>, before the page is drawn, so dark pages don't flash."""
    ws, proj = make_project(client)
    page = client.get(f"/p/{proj['id']}").text
    side = _side(page)
    assert re.search(r'<button type="button" data-mode-set="dark" aria-pressed="false">', side)
    assert re.search(r'<button type="button" data-mode-set="light" aria-pressed="true">', side)
    head = page.split("</head>", 1)[0]
    assert "side-head.js" in head and 'data-mode="light"' in head.split("<html", 1)[1].split(">", 1)[0]
    script = client.get("/static/side-head.js").text
    assert 'localStorage.getItem("vaundro:mode") === "dark"' in script and 'removeAttribute("data-mode")' in script
    assert 'localStorage.setItem("vaundro:mode", m)' in client.get("/static/side.js").text
