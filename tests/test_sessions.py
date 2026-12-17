"""The account page's list of signed-in devices: see them, log out one, log out all the others."""
import re
from datetime import timedelta

from fastapi.testclient import TestClient

from app import auth
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditEvent, UserSession
from tests.conftest import ORIGIN
from tests.helpers import signed_in_client

PW = "another long password"
CHROME_MAC = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0.0.0 Safari/537.36")
SAFARI_IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
                 "Version/18.1 Mobile/15E148 Safari/604.1")


def second_device(app, email, ua):
    c = TestClient(app, headers={**ORIGIN, "user-agent": ua})
    assert c.post("/login", data={"email": email, "password": PW}, follow_redirects=False).status_code == 303
    return c


def handles(page: str) -> list[str]:
    return re.findall(r'action="/account/sessions/([0-9a-f]{16})/end"', page)


def test_device_label():
    assert auth.device_label(CHROME_MAC) == "Chrome on macOS"
    assert auth.device_label(SAFARI_IPHONE) == "Safari on iPhone"
    assert auth.device_label("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0") == \
        "Firefox on Windows"
    assert auth.device_label("Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/131 Safari/537.36 Edg/131") == \
        "Edge on Windows"
    assert auth.device_label(None) == "Unknown device"
    assert auth.device_label("curl/8.5") == "curl/8.5"


def test_account_lists_devices_and_logs_out_one(app, client):
    me = signed_in_client(app)
    phone = second_device(app, me.email, SAFARI_IPHONE)
    laptop = second_device(app, me.email, CHROME_MAC)
    page = me.get("/account").text
    assert "Logged in on 3 devices" in page
    assert "Safari on iPhone" in page and "Chrome on macOS" in page and "this device" in page
    assert len(handles(page)) == 2  # no log-out button for the device you're on

    with SessionLocal() as db:
        phone_hash = auth.sha256(phone.cookies["vaundro_session"])
    r = me.post(f"/account/sessions/{phone_hash[:16]}/end", follow_redirects=False)
    assert r.status_code == 303 and "logged%20out" in r.headers["location"]
    assert phone.get("/api/v1/me").status_code == 401
    assert laptop.get("/api/v1/me").status_code == 200 and me.get("/api/v1/me").status_code == 200
    assert "Logged in on 2 devices" in me.get("/account").text
    with SessionLocal() as db:
        assert db.query(AuditEvent).filter_by(action="account.session_ended", target=me.email).count() == 1
    for c in (me, phone, laptop):
        c.close()


def test_cannot_log_out_someone_elses_session(app, client):
    me, other = signed_in_client(app), signed_in_client(app)
    their = auth.sha256(other.cookies["vaundro_session"])[:16]
    r = me.post(f"/account/sessions/{their}/end", follow_redirects=False)
    assert "already%20logged%20out" in r.headers["location"]
    assert other.get("/api/v1/me").status_code == 200
    for bad in ("zz", "0" * 16, "'; drop", "A" * 16):
        assert me.post(f"/account/sessions/{bad}/end", follow_redirects=False).status_code == 303
    assert other.get("/api/v1/me").status_code == 200
    me.close(), other.close()


def test_own_device_is_not_ended_by_handle(app, client):
    me = signed_in_client(app)
    mine = auth.sha256(me.cookies["vaundro_session"])[:16]
    r = me.post(f"/account/sessions/{mine}/end", follow_redirects=False)
    assert "this%20device" in r.headers["location"]
    assert me.get("/api/v1/me").status_code == 200
    me.close()


def test_idle_devices_are_not_listed(app, client):
    me = signed_in_client(app)
    old = second_device(app, me.email, SAFARI_IPHONE)
    with SessionLocal() as db:
        s = db.get(UserSession, auth.sha256(old.cookies["vaundro_session"]))
        s.last_seen_at = auth.now() - timedelta(minutes=get_settings().session_idle_minutes + 5)
        db.commit()
    page = me.get("/account").text
    assert "Safari on iPhone" not in page and "Logged in on 1 device." in page
    assert "Log out everywhere else" not in page  # nothing else to log out
    me.close(), old.close()


def test_logout_everywhere_else_still_works(app, client):
    me = signed_in_client(app)
    phone = second_device(app, me.email, SAFARI_IPHONE)
    assert "Log out everywhere else" in me.get("/account").text
    me.post("/account/sessions/end")
    assert phone.get("/api/v1/me").status_code == 401 and me.get("/api/v1/me").status_code == 200
    me.close(), phone.close()


def test_sign_out_needs_same_origin(app, client):
    me = signed_in_client(app)
    phone = second_device(app, me.email, SAFARI_IPHONE)
    h = auth.sha256(phone.cookies["vaundro_session"])[:16]
    r = me.post(f"/account/sessions/{h}/end", headers={"origin": "https://evil.example"}, follow_redirects=False)
    assert r.status_code == 403
    assert phone.get("/api/v1/me").status_code == 200
    me.close(), phone.close()
