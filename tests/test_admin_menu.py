"""The owner's workspace pages sit under one Admin menu in the top bar; other members don't see it."""
import re

from tests.helpers import make_project
from tests.test_auth import add_member


def _admin_links(html: str) -> list[str]:
    m = re.search(r'<details class="admin-menu"[^>]*>(.*?)</details>', html, re.S)
    return re.findall(r'<a href="([^"]+)"', m[1]) if m else []


def test_owner_sees_admin_menu_and_others_do_not(client, new_client):
    ws, proj = make_project(client)
    slug = ws["slug"]
    page = client.get(f"/p/{proj['id']}").text
    assert _admin_links(page) == [f"/w/{slug}/audit", f"/w/{slug}/access", f"/w/{slug}/settings"]
    assert "data-current" not in page                         # a project page isn't an admin page
    settings = client.get(f"/w/{slug}/settings").text
    assert "<details class=\"admin-menu\" data-current>" in settings
    assert f'<a href="/w/{slug}/settings" aria-current="page">Settings</a>' in settings
    assert "menu.js" in settings

    editor = new_client()
    add_member(client, ws, editor.email, "editor")
    page = editor.get(f"/p/{proj['id']}").text
    assert "admin-menu" not in page and f'/w/{slug}/members"' in page
