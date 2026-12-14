"""Notices at the top of a page come only from this server: a ?msg= in a link someone else made shows nothing."""
from urllib.parse import quote

from app import flash


def test_unsigned_notice_is_ignored(client):
    fake = "Your workspace is locked. Email billing@example.com to unlock it."
    page = client.get("/account?msg=" + quote(fake))
    assert page.status_code == 200 and fake not in page.text and 'class="flash"' not in page.text
    page = client.get("/account?msg=" + quote(fake) + "&ms=" + "0" * 32)  # a made-up signature
    assert fake not in page.text


def test_signed_notice_shows_and_cannot_be_changed(client):
    page = client.get("/account?" + flash.query("Saved."))
    assert '<p class="flash" role="status">Saved.</p>' in page.text
    sig = flash.sign("Saved.")
    page = client.get("/account?msg=" + quote("Saved. Now email billing@example.com") + "&ms=" + sig)
    assert "billing@example.com" not in page.text


def test_notices_from_redirects_still_show(client):
    """Real notices made by the server keep working after a redirect."""
    r = client.post("/account/tokens", data={"name": "", "scope": "read"}, follow_redirects=False)
    loc = r.headers.get("location", "")
    if "msg=" in loc:
        assert "&ms=" in loc
        assert 'class="flash"' in client.get(loc).text
