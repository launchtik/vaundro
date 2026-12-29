"""Sign-in with Google, Apple and GitHub (app/social_login.py, app/social_login_web.py). No provider is ever called:
the sender is faked and ID tokens are made here."""
import base64
import json
import uuid
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from app import auth, social_login
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditEvent, User, UserIdentity, WorkspaceMember
from tests.conftest import MAIN_EMAIL, ORIGIN

_n = iter(range(10_000))


def _b64(d) -> str:
    return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()


def jwt(claims: dict) -> str:
    return f"{_b64({'alg': 'RS256'})}.{_b64(claims)}.sig"


@pytest.fixture
def providers(monkeypatch):
    s = get_settings()
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    for k, v in {"secret_key": SecretStr("sign-in-test-secret"),
                 "google_signin_client_id": "g-client", "google_signin_client_secret": SecretStr("g-secret"),
                 "apple_signin_client_id": "com.example.signin", "apple_signin_team_id": "TEAM123456",
                 "apple_signin_key_id": "KEY1234567", "apple_signin_private_key": SecretStr(pem.replace("\n", "\\n")),
                 "github_signin_client_id": "gh-client", "github_signin_client_secret": SecretStr("gh-secret"),
                 "allow_signup": False}.items():
        monkeypatch.setattr(s, k, v)
    out = {"calls": [], "nonce": None, "profile": {}, "key": key}

    def fake(method, url, headers, body=None):
        out["calls"].append((method, url, headers, body))
        p = out["profile"]
        if url == social_login.GOOGLE_TOKEN:
            form = parse_qs(body.decode())
            assert form["code_verifier"][0] and form["client_secret"] == ["g-secret"]
            return 200, json.dumps({"id_token": jwt({"iss": "https://accounts.google.com", "aud": "g-client",
                                                     "exp": 9999999999, "nonce": out["nonce"], **p})}).encode()
        if url == social_login.APPLE_TOKEN:
            form = parse_qs(body.decode())
            out["apple_secret"] = form["client_secret"][0]
            return 200, json.dumps({"id_token": jwt({"iss": "https://appleid.apple.com", "aud": "com.example.signin",
                                                     "exp": 9999999999, "nonce": out["nonce"], **p})}).encode()
        if url == social_login.GITHUB_TOKEN:
            return 200, json.dumps({"access_token": "gho_TOKEN"}).encode()
        assert headers["Authorization"] == "Bearer gho_TOKEN"
        if url.endswith("/user"):
            return 200, json.dumps({"id": p["sub"], "login": "octo", "name": p.get("name")}).encode()
        if url.endswith("/user/emails"):
            return 200, json.dumps(p["emails"]).encode()
        raise AssertionError(url)

    monkeypatch.setattr(social_login, "_sender", lambda: fake)
    return out


def anon(app):
    return TestClient(app, headers=ORIGIN)


def sign_in(c, out, provider, profile, *, start=None, apple_user="", **params):
    r = c.get(f"/auth/{provider}/start", params=params, follow_redirects=False) if start is None else start
    assert r.status_code == 303, r.text
    q = parse_qs(urlsplit(r.headers["location"]).query)
    out["nonce"], out["profile"] = q.get("nonce", [None])[0], profile
    if provider == "apple":  # posted back from Apple's site, with the SameSite=None cookie
        c.cookies.set(social_login.STATE_COOKIE, r.cookies[social_login.STATE_COOKIE])
        return c.post("/auth/apple/callback", data={"code": "c0de", "state": q["state"][0], "user": apple_user},
                      headers={"origin": "https://appleid.apple.com"}, follow_redirects=False)
    return c.get(f"/auth/{provider}/callback", params={"code": "c0de", "state": q["state"][0]}, follow_redirects=False)


def make_user(email=None, password="another long password", confirmed=True):
    email = email or f"social{next(_n)}@example.com"
    with SessionLocal() as db:
        u = auth.create_user(db, email, password, "Mina")
        u.email_confirmed_at = auth.now() if confirmed else None
        db.commit()
        return email


def user_row(email):
    with SessionLocal() as db:
        return db.scalar(select(User).where(User.email == email))


def links(email):
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == email))
        return {(i.provider, i.subject) for i in db.scalars(select(UserIdentity).where(UserIdentity.user_id == u.id))}


def signed_in(c) -> bool:
    return c.get("/account", follow_redirects=False).status_code == 200


# --- the page ---------------------------------------------------------------------------------------

def test_no_buttons_until_a_provider_is_set_up(app, client):
    page = anon(app).get("/login").text
    assert "Continue with" not in page and 'name="password"' in page  # self-hosters keep the plain form


def test_buttons_in_order_then_email(app, client, providers, monkeypatch):
    c = anon(app)
    page = c.get("/login").text
    assert page.index("Continue with Google") < page.index("Continue with Apple") < page.index("Continue with GitHub") \
        < page.index("Sign in with email")
    assert 'name="password"' not in page
    form = c.get("/login?with=email").text
    assert 'name="password"' in form and "Other ways to log in" in form
    monkeypatch.setattr(get_settings(), "github_signin_client_secret", None)
    assert "Continue with GitHub" not in c.get("/login").text  # each one only when it is set up
    monkeypatch.setattr(get_settings(), "demo_mode", True)
    assert social_login.enabled() == []


def test_signup_shows_buttons_then_email(app, client, providers, monkeypatch):
    monkeypatch.setattr(get_settings(), "allow_signup", True)
    c = anon(app)
    page = c.get("/signup").text
    assert "Continue with Google" in page and "Sign up with email" in page and 'name="password"' not in page
    form = c.get("/signup?with=email").text
    assert 'name="password"' in form and "Other ways to sign up" in form
    bad = c.post("/signup", data={"email": "x@example.com", "password": "short"}).text
    assert 'name="password"' in bad  # an error keeps the form open


def test_start_sends_state_nonce_and_pkce(app, client, providers):
    r = anon(app).get("/auth/google/start", follow_redirects=False)
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert r.headers["location"].startswith(social_login.GOOGLE_AUTH)
    assert q["redirect_uri"] == ["http://testserver/auth/google/callback"] and q["code_challenge_method"] == ["S256"]
    assert q["state"] and q["nonce"] and q["scope"] == ["openid email profile"]
    r = anon(app).get("/auth/apple/start", follow_redirects=False)
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["response_mode"] == ["form_post"] and "SameSite=none" in r.headers["set-cookie"]


# --- linking by email --------------------------------------------------------------------------------

def test_google_links_a_verified_matching_address_and_then_finds_it_by_id(app, client, providers):
    email = make_user()
    c = anon(app)
    r = sign_in(c, providers, "google", {"sub": "g-1", "email": email.upper(), "email_verified": True})
    assert r.status_code == 303 and r.headers["location"] == "/" and signed_in(c)
    assert links(email) == {("google", "g-1")}
    with SessionLocal() as db:
        assert db.scalar(select(AuditEvent).where(AuditEvent.action == "account.sign_in_linked",
                                                  AuditEvent.target == email)) is not None
    c2 = anon(app)  # the address at Google changed: still the same person by Google's id
    assert sign_in(c2, providers, "google", {"sub": "g-1", "email": "new@else.example", "email_verified": True}
                   ).headers["location"] == "/" and signed_in(c2)


def test_unverified_email_never_links(app, client, providers):
    email = make_user()
    c = anon(app)
    r = sign_in(c, providers, "google", {"sub": "g-unv", "email": email, "email_verified": False})
    assert r.headers["location"].startswith("/login") and not signed_in(c)
    assert links(email) == set()


@pytest.fixture
def checked_signup(monkeypatch):
    from app import mail
    s = get_settings()
    for k, v in {"mail_backend": "memory", "base_url": "http://testserver", "allow_signup": True}.items():
        monkeypatch.setattr(s, k, v)
    mail.outbox.clear()
    yield mail.outbox
    mail.outbox.clear()


@pytest.mark.parametrize("provider", ["google", "github"])
def test_account_waiting_for_its_check_goes_to_the_addresss_owner(app, client, providers, checked_signup, provider):
    """Someone signs up with another person's address. Its owner must not be sent to confirm that account (its
    password is not theirs): the provider has checked the address, so what the sign-up set stops working."""
    email = f"waiting{next(_n)}@example.com"
    attacker = anon(app)
    attacker.post("/signup", data={"email": email, "name": "Not them", "password": "attacker pass 777"})
    owner = anon(app)
    r = sign_in(owner, providers, provider, {"sub": f"{provider}-{email}", "email": email, "email_verified": True,
                                             "name": "Real Owner",
                                             "emails": [{"email": email, "primary": True, "verified": True}]})
    assert r.headers["location"] == "/" and signed_in(owner)
    u = user_row(email)
    assert (u.password_hash, u.name) == (None, "Real Owner") and u.email_proven and len(links(email)) == 1
    assert not signed_in(attacker)
    assert anon(app).post("/login", data={"email": email, "password": "attacker pass 777"},
                          follow_redirects=False).status_code == 400


def test_unconfirmed_account_without_the_check_is_not_taken_over(app, client, providers):
    email = make_user(confirmed=False)  # the check was on at sign-up and is off now: the account may be in use
    c = anon(app)
    r = sign_in(c, providers, "google", {"sub": "g-pre", "email": email, "email_verified": True})
    assert r.headers["location"].startswith("/login") and not signed_in(c) and links(email) == set()


@pytest.mark.parametrize("provider", ["google", "apple", "github"])
@pytest.mark.parametrize("invited", [False, True])
def test_password_signup_without_an_email_check_is_not_taken_over(app, client, providers, monkeypatch, provider, invited):
    """Without email nobody checks a sign-up's address, so someone may have used another person's: that person's
    provider sign-in must not join them in one account (reported by Erlend Røsvik, Intelliapp AS)."""
    monkeypatch.setattr(get_settings(), "allow_signup", not invited)
    email = f"victim{next(_n)}@example.com"
    attacker = anon(app)
    r = attacker.post("/signup", data={"email": email, "password": "attacker pass 777",
                                       "invite": _invite(client)[1] if invited else ""}, follow_redirects=False)
    assert r.status_code == 303 and signed_in(attacker)
    victim = anon(app)
    profile = {"sub": f"{provider}-{email}", "email": email, "email_verified": True,
               "emails": [{"email": email, "primary": True, "verified": True}]}
    r = sign_in(victim, providers, provider, profile)
    assert r.headers["location"].startswith("/login") and not signed_in(victim) and links(email) == set()
    assert "Log in with its password" in victim.get(r.headers["location"]).text


def test_password_first_then_link_from_the_account_page(app, client, providers):
    """The way in for an account whose address was never checked, such as one from before email was set up."""
    with SessionLocal() as db:
        email = auth.create_user(db, f"old{next(_n)}@example.com", "another long password").email
        db.commit()
    c = anon(app)
    c.post("/login", data={"email": email, "password": "another long password"})
    start = c.post("/auth/google/link", data={"password": "another long password"}, follow_redirects=False)
    sign_in(c, providers, "google", {"sub": f"g-{email}", "email": email, "email_verified": True}, start=start)
    assert links(email) == {("google", f"g-{email}")}


def test_reset_link_proves_the_address_and_ends_providers_linked_before(app, client, providers):
    from app import email_links
    with SessionLocal() as db:
        u = auth.create_user(db, f"claimed{next(_n)}@example.com", "attacker pass 777")
        db.add(UserIdentity(user_id=u.id, provider="github", subject=f"attacker-{u.email}", email="attacker@example.com"))
        email, raw = u.email, email_links.create(db, u, "reset")
        db.commit()
    c = anon(app)
    assert c.post(f"/reset/{raw}", data={"password": "the owner's own password"}, follow_redirects=False).status_code == 303
    assert links(email) == set()
    r = sign_in(c, providers, "google", {"sub": f"g-{email}", "email": email, "email_verified": True})
    assert r.headers["location"] == "/" and signed_in(c)  # and now a matching provider links as usual


def test_provider_signup_links_a_second_provider_even_after_setting_a_password(app, client, providers, monkeypatch):
    monkeypatch.setattr(get_settings(), "allow_signup", True)
    c, email = anon(app), f"two{next(_n)}@example.com"
    sign_in(c, providers, "google", {"sub": f"g-{email}", "email": email, "email_verified": True})
    assert c.post("/signup/continue", data={"name": "Two"}, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        db.scalar(select(User).where(User.email == email)).password_hash = auth.hash_password("another long password")
        db.commit()
    r = sign_in(anon(app), providers, "github", {"sub": 4242, "emails": [{"email": email, "primary": True,
                                                                         "verified": True}]})
    assert r.headers["location"] == "/" and links(email) == {("google", f"g-{email}"), ("github", "4242")}


def test_github_uses_the_verified_primary_email(app, client, providers):
    email = make_user()
    other = make_user()
    c = anon(app)
    emails = [{"email": other, "primary": False, "verified": True}, {"email": email, "primary": True, "verified": False}]
    r = sign_in(c, providers, "github", {"sub": 41, "emails": emails})
    assert r.headers["location"].startswith("/login") and not signed_in(c) and links(other) == set()
    emails[1]["verified"] = True
    r = sign_in(c, providers, "github", {"sub": 41, "emails": emails})
    assert r.headers["location"] == "/" and links(email) == {("github", "41")}


def test_apple_form_post_and_signed_client_secret(app, client, providers):
    email = make_user()
    c = anon(app)
    r = sign_in(c, providers, "apple", {"sub": "a-1", "email": email, "email_verified": "true"})
    assert r.status_code == 303 and r.headers["location"] == "/" and signed_in(c)
    head, body, sig = providers["apple_secret"].split(".")
    claims = json.loads(base64.urlsafe_b64decode(body + "=="))
    assert claims["iss"] == "TEAM123456" and claims["sub"] == "com.example.signin"
    assert json.loads(base64.urlsafe_b64decode(head + "=="))["kid"] == "KEY1234567"
    raw = base64.urlsafe_b64decode(sig + "==")
    providers["key"].public_key().verify(
        encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
        f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256()))  # raises if the signature is wrong


def test_state_must_match(app, client, providers):
    c = anon(app)
    c.get("/auth/google/start", follow_redirects=False)
    r = c.get("/auth/google/callback", params={"code": "x", "state": "forged"}, follow_redirects=False)
    assert r.headers["location"].startswith("/login") and not signed_in(c)
    assert not any(url == social_login.GOOGLE_TOKEN for _, url, _, _ in providers["calls"])


def test_nonce_must_match(app, client, providers):
    email = make_user()
    c = anon(app)
    r = c.get("/auth/google/start", follow_redirects=False)
    state = parse_qs(urlsplit(r.headers["location"]).query)["state"][0]
    providers["nonce"], providers["profile"] = "someone-elses", {"sub": "g-n", "email": email, "email_verified": True}
    r = c.get("/auth/google/callback", params={"code": "x", "state": state}, follow_redirects=False)
    assert r.headers["location"].startswith("/login") and not signed_in(c)


def test_two_factor_still_asks_for_the_code(app, client, providers):
    email = make_user()
    with SessionLocal() as db:
        db.scalar(select(User).where(User.email == email)).totp_enabled_at = datetime.now(timezone.utc)
        db.commit()
    c = anon(app)
    r = sign_in(c, providers, "google", {"sub": "g-2fa", "email": email, "email_verified": True})
    assert r.headers["location"] == "/login/code" and not signed_in(c)


# --- new accounts --------------------------------------------------------------------------------------

def test_invite_only_refuses_a_new_address(app, client, providers):
    c = anon(app)
    r = sign_in(c, providers, "google", {"sub": "g-new", "email": "stranger@example.com", "email_verified": True})
    assert r.headers["location"].startswith("/login") and user_row("stranger@example.com") is None


def _invite(client, email=None):
    slug = f"social-{next(_n)}"
    ws = client.post("/api/v1/workspaces", json={"name": slug, "slug": slug}).json()
    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.email == MAIN_EMAIL))
        _, raw = auth.create_invite(db, uuid.UUID(ws["id"]), "editor", owner, email)
        db.commit()
    return ws, raw


def test_invite_signup_with_apple_makes_a_passwordless_member(app, client, providers, monkeypatch):
    monkeypatch.setattr(get_settings(), "terms_url", "https://example.com/terms")
    monkeypatch.setattr(get_settings(), "terms_version", "2027-01-07")
    ws, raw = _invite(client)
    c = anon(app)
    r = sign_in(c, providers, "apple", {"sub": "a-new", "email": "newbie@privaterelay.appleid.com",
                                        "email_verified": True}, invite=raw,
                apple_user=json.dumps({"name": {"firstName": "Jin", "lastName": "Park"}}))
    assert r.headers["location"] == "/signup/continue"
    page = c.get("/signup/continue").text
    assert "newbie@privaterelay.appleid.com" in page and 'value="Jin Park"' in page and "agree_terms" in page
    assert c.post("/signup/continue", data={"name": "Jin Park"}).status_code == 400  # terms not ticked
    r = c.post("/signup/continue", data={"name": "Jin Park", "agree_terms": "yes"}, follow_redirects=False)
    assert r.headers["location"] == f"/w/{ws['slug']}" and signed_in(c)
    u = user_row("newbie@privaterelay.appleid.com")
    assert u.password_hash is None and u.terms_version == "2027-01-07" and u.email_confirmed_at is not None
    with SessionLocal() as db:
        assert db.get(WorkspaceMember, (uuid.UUID(ws["id"]), u.id)) is not None
    assert links(u.email) == {("apple", "a-new")}


def test_invite_for_another_address_is_refused(app, client, providers):
    _, raw = _invite(client, "named@example.com")
    c = anon(app)
    r = sign_in(c, providers, "google", {"sub": "g-x", "email": "other@example.com", "email_verified": True},
                invite=raw)
    assert r.headers["location"].startswith("/signup?invite=")


def test_open_signup(app, client, providers, monkeypatch):
    monkeypatch.setattr(get_settings(), "allow_signup", True)
    c = anon(app)
    r = sign_in(c, providers, "github", {"sub": 77, "name": "Octo Cat",
                                         "emails": [{"email": "octo@example.com", "primary": True, "verified": True}]})
    assert r.headers["location"] == "/signup/continue"
    assert c.post("/signup/continue", data={"name": ""}, follow_redirects=False).status_code == 303
    assert user_row("octo@example.com").name == "Octo Cat"


# --- account page --------------------------------------------------------------------------------------

def _passwordless(app, providers):
    with SessionLocal() as db:
        email = f"nopw{next(_n)}@example.com"
        u = auth.create_user(db, email, None, "Nopw")
        db.add(UserIdentity(user_id=u.id, provider="google", subject=f"g-{email}", email=email))
        db.commit()
    c = anon(app)
    sign_in(c, providers, "google", {"sub": f"g-{email}", "email": email, "email_verified": True})
    assert signed_in(c)
    return c, email


def test_unlink_never_leaves_an_account_with_no_way_in(app, client, providers):
    c, email = _passwordless(app, providers)
    r = c.post("/account/sign-in/google/unlink", follow_redirects=False)
    assert links(email) == {("google", f"g-{email}")} and r.status_code == 303
    email2 = make_user()
    c2 = anon(app)
    sign_in(c2, providers, "google", {"sub": "g-pw", "email": email2, "email_verified": True})
    c2.post("/account/sign-in/google/unlink")
    assert links(email2) == set()


def test_passwordless_account_confirms_with_its_provider(app, client, providers):
    c, email = _passwordless(app, providers)
    assert "Confirm with Google" in c.get("/account").text
    r = c.post("/account/delete", data={"password": "", "confirm": "delete my account"})
    assert user_row(email) is not None and "Confirm it" in r.text
    start = c.post("/auth/google/confirm", follow_redirects=False)
    r = sign_in(c, providers, "google", {"sub": f"g-{email}", "email": email, "email_verified": True}, start=start)
    assert r.headers["location"].startswith("/account")
    r = c.post("/account/password", data={"current": "", "new": "a brand new password"}, follow_redirects=False)
    assert r.status_code == 303 and auth.verify_password(user_row(email), "a brand new password")


def test_linking_from_the_account_page_needs_the_password(app, client, providers):
    email = make_user()
    c = anon(app)
    c.post("/login", data={"email": email, "password": "another long password"})
    r = c.post("/auth/github/link", data={"password": "wrong"}, follow_redirects=False)
    assert not r.headers["location"].startswith("https://github.com")
    start = c.post("/auth/github/link", data={"password": "another long password"}, follow_redirects=False)
    r = sign_in(c, providers, "github", {"sub": 5150, "emails": [{"email": "x@else.example", "primary": True,
                                                                   "verified": True}]}, start=start)
    assert r.headers["location"].startswith("/account") and links(email) == {("github", "5150")}
    other = make_user()  # the same GitHub account can't be linked to a second Vaundro account
    c3 = anon(app)
    c3.post("/login", data={"email": other, "password": "another long password"})
    start = c3.post("/auth/github/link", data={"password": "another long password"}, follow_redirects=False)
    sign_in(c3, providers, "github", {"sub": 5150, "emails": []}, start=start)
    assert links(other) == set()
