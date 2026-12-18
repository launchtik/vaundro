"""Two-factor sign-in: authenticator-app codes (RFC 6238), recovery codes, the code step at log-in,
turning it on and off, and the server admin's reset."""
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from app import auth, demo_mode, mail, two_factor
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditEvent, LoginChallenge, RecoveryCode, User, UserSession
from tests.conftest import ORIGIN
from tests.helpers import signed_in_client

PW = "another long password"


@pytest.fixture(autouse=True)
def secret_key(monkeypatch):
    monkeypatch.setattr(get_settings(), "secret_key", SecretStr("two-factor-test-secret"))
    two_factor.code_throttle._fails.clear()
    yield
    two_factor.code_throttle._fails.clear()


def user_row(email) -> User:
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == email))
        db.expunge(u)
        return u


def turn_on(c) -> tuple[str, list[str]]:
    """Set up 2FA through the account pages; returns (secret, recovery codes)."""
    r = c.post("/account/2fa/setup", data={"password": PW}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/account/2fa", r.text
    page = c.get("/account/2fa").text
    assert "<svg" in page and "authenticator app" in page
    secret = re.search(r'<code class="key">([A-Z2-7 ]+)</code>', page).group(1).replace(" ", "")
    r = c.post("/account/2fa/enable", data={"code": two_factor.code_for(secret, two_factor.current_step())})
    assert r.status_code == 200 and "Two-factor sign-in is on" in r.text, r.text
    codes = re.search(r'<pre class="codes">([^<]+)</pre>', r.text).group(1).split()
    return secret, codes


def password_step(app, email, next_url=None):
    c = TestClient(app, headers=ORIGIN)
    data = {"email": email, "password": PW}
    if next_url:
        data["next"] = next_url
    r = c.post("/login", data=data, follow_redirects=False)
    assert r.status_code == 303, r.text
    return c, r


def next_code(secret, ahead=1):
    return two_factor.code_for(secret, two_factor.current_step() + ahead)


def actions(email):
    with SessionLocal() as db:
        return [a for (a,) in db.execute(select(AuditEvent.action).where(AuditEvent.target == email)
                                         .order_by(AuditEvent.id))]


# --- the codes themselves -----------------------------------------------------------------------------

def test_rfc6238_vectors():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # "12345678901234567890", RFC 6238 appendix B (SHA-1)
    for t, want in ((59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (2000000000, "279037")):
        assert two_factor.code_for(secret, two_factor.current_step(t)) == want
        assert two_factor.matching_step(secret, want, t=t) == t // 30
        assert two_factor.matching_step(secret, want, t=t + 30) == t // 30  # one step of clock drift
        assert two_factor.matching_step(secret, want, t=t + 90) is None
        assert two_factor.matching_step(secret, want, after=t // 30, t=t) is None  # already used


def test_secret_and_codes_shape():
    s = two_factor.new_secret()
    assert re.fullmatch(r"[A-Z2-7]{32}", s)
    uri = two_factor.otpauth_uri(s, "a@example.com")
    assert uri.startswith("otpauth://totp/") and f"secret={s}" in uri and "period=30" in uri
    assert two_factor.grouped("ABCDEFGH") == "ABCD EFGH"


# --- turning it on ------------------------------------------------------------------------------------

def test_setup_needs_password_and_right_code(app, client):
    c = signed_in_client(app)
    assert "Two-factor sign-in" in c.get("/account").text
    r = c.post("/account/2fa/setup", data={"password": "wrong password!!"})
    assert "Your password is not right." in r.text
    assert c.get("/account/2fa", follow_redirects=False).status_code == 303  # nothing started

    assert c.post("/account/2fa/setup", data={"password": PW}, follow_redirects=False).status_code == 303
    page = c.get("/account/2fa").text
    secret = re.search(r'<code class="key">([A-Z2-7 ]+)</code>', page).group(1).replace(" ", "")
    with SessionLocal() as db:
        stored = db.scalar(select(User.totp_secret).where(User.email == c.email))
    assert secret not in stored  # encrypted at rest
    r = c.post("/account/2fa/enable", data={"code": "000000" if next_code(secret, 0) != "000000" else "111111"})
    assert r.status_code == 400 and "That code isn" in r.text
    assert user_row(c.email).totp_enabled_at is None

    c.post("/account/2fa/cancel")
    assert user_row(c.email).totp_secret is None
    c.close()


def test_turning_on_logs_out_other_devices_and_shows_codes_once(app, client):
    c = signed_in_client(app)
    other, _ = password_step(app, c.email)
    assert other.get("/api/v1/me").status_code == 200
    secret, codes = turn_on(c)
    assert len(codes) == 10 and len(set(codes)) == 10
    assert all(re.fullmatch(r"[2-9a-hjkmnp-z]{5}-[2-9a-hjkmnp-z]{5}", x) for x in codes)
    assert other.get("/api/v1/me").status_code == 401  # logged in with the password alone
    assert c.get("/api/v1/me").status_code == 200  # this device stays
    page = c.get("/account").text
    assert "10 recovery codes left" in page and codes[0] not in page
    with SessionLocal() as db:
        hashes = db.scalars(select(RecoveryCode.code_hash).join(User).where(User.email == c.email)).all()
    assert len(hashes) == 10 and not any(x.replace("-", "") in h for x in codes for h in hashes)
    assert "account.2fa_enabled" in actions(c.email)
    # already on: setup again does nothing
    r = c.post("/account/2fa/setup", data={"password": PW}, follow_redirects=False)
    assert r.status_code == 303 and "already" in r.headers["location"]
    c.close()
    other.close()


def test_no_secret_key_means_no_setup(app, client, monkeypatch):
    c = signed_in_client(app)
    monkeypatch.setattr(get_settings(), "secret_key", None)
    assert "needs <code>SECRET_KEY</code>" in c.get("/account").text
    r = c.post("/account/2fa/setup", data={"password": PW})
    assert "SECRET_KEY" in r.text and user_row(c.email).totp_secret is None
    c.close()


# --- logging in ---------------------------------------------------------------------------------------

def test_login_asks_for_the_code(app, client):
    c = signed_in_client(app)
    secret, _ = turn_on(c)
    d, r = password_step(app, c.email, next_url="/account")
    assert r.headers["location"] == "/login/code"
    assert "vaundro_session" not in d.cookies  # no session from the password alone
    assert d.get("/api/v1/me").status_code == 401
    assert 'path=/login' in r.headers["set-cookie"].lower() and "httponly" in r.headers["set-cookie"].lower()
    assert "authenticator app" in d.get("/login/code").text

    r = d.post("/login/code", data={"code": "12345"})
    assert r.status_code == 400 and "That code isn" in r.text
    code = next_code(secret)
    r = d.post("/login/code", data={"code": code[:3] + " " + code[3:]}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/account"
    assert d.get("/api/v1/me").status_code == 200
    with SessionLocal() as db:
        assert db.scalar(select(LoginChallenge).join(User).where(User.email == c.email)) is None
    acts = actions(c.email)
    assert acts.count("login.failed") == 1 and acts[-1] == "login.success"

    e, _ = password_step(app, c.email)  # the same code again is refused
    assert e.post("/login/code", data={"code": code}).status_code == 400
    assert e.get("/api/v1/me").status_code == 401
    for x in (c, d, e):
        x.close()


def test_recovery_code_works_once(app, client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "base_url", "http://testserver")
    monkeypatch.setattr(s, "mail_backend", "memory")
    mail.outbox.clear()
    c = signed_in_client(app)
    _, codes = turn_on(c)
    mail.outbox.clear()
    d, _ = password_step(app, c.email)
    r = d.post("/login/code", data={"code": codes[3].upper()}, follow_redirects=False)
    assert r.status_code == 303 and "9%20left" in r.headers["location"]
    assert d.get("/api/v1/me").status_code == 200
    assert [m.to for m in mail.outbox] == [c.email] and "recovery code" in mail.outbox[0].subject
    assert "account.recovery_code_used" in actions(c.email)

    e, _ = password_step(app, c.email)
    assert e.post("/login/code", data={"code": codes[3]}).status_code == 400
    assert "9 recovery codes left" in d.get("/account").text
    mail.outbox.clear()
    for x in (c, d, e):
        x.close()


def test_five_wrong_codes_end_the_attempt(app, client):
    c = signed_in_client(app)
    turn_on(c)
    d, _ = password_step(app, c.email)
    for _ in range(4):
        assert d.post("/login/code", data={"code": "999999"}).status_code == 400
    r = d.post("/login/code", data={"code": "999999"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login?")
    assert d.get("/login/code", follow_redirects=False).headers["location"].startswith("/login")
    c.close()
    d.close()


def test_too_many_wrong_codes_across_attempts_is_throttled(app, client):
    c = signed_in_client(app)
    secret, _ = turn_on(c)
    for _ in range(2):
        d, _ = password_step(app, c.email)
        for _ in range(5):
            d.post("/login/code", data={"code": "999999"})
        d.close()
    d, _ = password_step(app, c.email)
    r = d.post("/login/code", data={"code": next_code(secret)})
    assert r.status_code == 429 and "15 minutes" in r.text
    assert d.get("/api/v1/me").status_code == 401
    c.close()
    d.close()


def test_challenge_expires(app, client):
    c = signed_in_client(app)
    secret, _ = turn_on(c)
    d, _ = password_step(app, c.email)
    with SessionLocal() as db:
        ch = db.scalar(select(LoginChallenge).join(User).where(User.email == c.email))
        ch.expires_at = auth.now() - timedelta(seconds=1)
        db.commit()
    r = d.post("/login/code", data={"code": next_code(secret)}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login?")
    assert d.get("/api/v1/me").status_code == 401
    assert TestClient(app, headers=ORIGIN).get("/login/code", follow_redirects=False).headers["location"] == "/login"
    c.close()
    d.close()


def test_password_change_and_reset_keep_two_factor(app, client):
    c = signed_in_client(app)
    secret, _ = turn_on(c)
    d, _ = password_step(app, c.email)  # half-way through logging in
    r = c.post("/account/password", data={"current": PW, "new": PW + "x"}, follow_redirects=False)
    assert r.status_code == 303
    with SessionLocal() as db:  # the half-finished log-in ends with the password change
        assert db.scalar(select(LoginChallenge).join(User).where(User.email == c.email)) is None
    assert d.post("/login/code", data={"code": next_code(secret)}, follow_redirects=False).headers[
        "location"].startswith("/login?")
    assert user_row(c.email).totp_enabled_at is not None
    e = TestClient(app, headers=ORIGIN)
    r = e.post("/login", data={"email": c.email, "password": PW + "x"}, follow_redirects=False)
    assert r.headers["location"] == "/login/code"
    for x in (c, d, e):
        x.close()


def test_api_tokens_keep_working(app, client):
    c = signed_in_client(app)
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == c.email))
        before = auth.create_token(db, user, "made with the password alone", "write")[1]
    turn_on(c)  # revokes it: else it would get past a workspace's two-factor rule
    assert TestClient(app).get("/api/v1/me", headers={"authorization": f"Bearer {before}"}).status_code == 401
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == c.email))
        raw = auth.create_token(db, user, "script", "read")[1]
    r = TestClient(app).get("/api/v1/me", headers={"authorization": f"Bearer {raw}"})
    assert r.status_code == 200
    c.close()


# --- recovery codes, turning off, deleting --------------------------------------------------------------

def test_new_recovery_codes_replace_the_old(app, client):
    c = signed_in_client(app)
    secret, old = turn_on(c)
    r = c.post("/account/2fa/recovery-codes", data={"code": "123"})
    assert "That code isn" in r.text
    r = c.post("/account/2fa/recovery-codes", data={"code": next_code(secret)})
    assert r.status_code == 200 and "Your new recovery codes" in r.text
    new = re.search(r'<pre class="codes">([^<]+)</pre>', r.text).group(1).split()
    assert len(new) == 10 and not set(new) & set(old)
    d, _ = password_step(app, c.email)
    assert d.post("/login/code", data={"code": old[0]}).status_code == 400
    assert d.post("/login/code", data={"code": new[0]}, follow_redirects=False).status_code == 303
    assert "account.recovery_codes_created" in actions(c.email)
    c.close()
    d.close()


def test_turn_off_needs_password_and_code(app, client):
    c = signed_in_client(app)
    secret, codes = turn_on(c)
    assert "Your password is not right." in c.post("/account/2fa/disable",
                                                   data={"password": "nope nope nope", "code": codes[0]}).text
    assert "That code isn" in c.post("/account/2fa/disable", data={"password": PW, "code": "000"}).text
    assert user_row(c.email).totp_enabled_at is not None
    r = c.post("/account/2fa/disable", data={"password": PW, "code": codes[1]}, follow_redirects=False)
    assert r.status_code == 303 and "off" in r.headers["location"]
    u = user_row(c.email)
    assert u.totp_enabled_at is None and u.totp_secret is None
    with SessionLocal() as db:
        assert db.scalar(select(RecoveryCode).where(RecoveryCode.user_id == u.id)) is None
    d, r = password_step(app, c.email)
    assert r.headers["location"] == "/" and d.get("/api/v1/me").status_code == 200
    assert "account.2fa_disabled" in actions(c.email)
    c.close()
    d.close()


def test_delete_account_needs_a_code(app, client):
    c = signed_in_client(app)
    secret, codes = turn_on(c)
    page = c.get("/account").text
    assert 'name="code"' in page.split('id="delete"')[1]
    r = c.post("/account/delete", data={"password": PW, "confirm": "delete my account", "code": "000000"})
    assert "The two-factor code isn" in r.text
    assert user_row(c.email) is not None
    email = c.email
    r = c.post("/account/delete", data={"password": PW, "confirm": "delete my account", "code": codes[0]},
               follow_redirects=False)
    assert r.status_code == 303
    with SessionLocal() as db:
        assert db.scalar(select(User).where(User.email == email)) is None
    c.close()


def test_cli_reset_2fa(app, client, capsys):
    from app import cli
    c = signed_in_client(app)
    turn_on(c)
    cli.main(["reset-2fa", c.email])
    assert "Two-factor sign-in is off" in capsys.readouterr().out
    u = user_row(c.email)
    assert u.totp_enabled_at is None and u.totp_secret is None
    with SessionLocal() as db:
        assert db.scalar(select(UserSession).where(UserSession.user_id == u.id)) is None
    assert c.get("/api/v1/me").status_code == 401
    assert "account.2fa_reset" in actions(c.email)
    cli.main(["reset-2fa", c.email])
    assert "Nothing changed" in capsys.readouterr().out
    c.close()


def test_demo_blocks_two_factor_pages():
    for path in ("/account/2fa/setup", "/account/2fa/enable", "/account/2fa/disable", "/account/2fa/recovery-codes"):
        assert demo_mode.blocked("POST", path)
    assert not demo_mode.blocked("POST", "/login/code")


def test_qr_code_scales_without_cropping():
    # The page sizes the QR code with CSS (width 12rem, height auto). With a fixed width and height
    # and no viewBox, the browser cropped the bottom of the code so phones couldn't scan it.
    svg = two_factor.qr_svg("otpauth://totp/Vaundro:a@example.com?secret=JBSWY3DPEHPK3PXP&issuer=Vaundro")
    tag = svg[:svg.index(">")]
    assert re.search(r'viewBox="0 0 \d+ \d+"', tag)
    assert "width=" not in tag and "height=" not in tag
