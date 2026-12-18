"""Journeys from tests/test_journeys.py, clicked through in a real browser (Chromium via Playwright).

The TestClient journeys check every step against the server. These check that the pages and their
scripts carry a person through the same steps: the forms post, the highlight popover opens and
saves, and links lead where they should. Set-up that isn't the point of a journey (a second account,
a project to work in) is done through the TestClient, against the same database.
"""
import re
import uuid

import pytest
from playwright.sync_api import expect

from app import mail
from app.config import get_settings
from tests.browser.conftest import local_only, log_in
from tests.test_journeys import INTERVIEW, new_project, paste


def highlight_by_typing(page, words, tags="", note=""):
    """Select words with the "Highlight by typing the words" form, then save them from the popover."""
    page.locator("details.type-hl > summary").click()
    page.locator("#type-hl-words").fill(words)
    page.locator(".type-hl-form button").click()
    pop = page.locator("#popover")
    expect(pop).to_be_visible()
    expect(pop.locator(".quote")).to_contain_text(words)
    if tags:
        pop.locator(".new-tags").fill(tags)
    if note:
        pop.locator(".note").fill(note)
    pop.locator(".save").click()
    expect(pop).to_be_hidden()  # saved: the page reloads with the new highlight


# 1. sign-up, then verification, then the first project

@local_only("sign-up needs the in-memory confirmation email")
def test_browser_01_signup_verify_first_project(new_page, live_settings, live_url, monkeypatch):
    monkeypatch.setattr(get_settings(), "allow_signup", True)
    email = f"newcomer-{uuid.uuid4().hex[:8]}@example.com"
    page = new_page()
    page.goto("/signup")
    page.get_by_label("Your name").fill("Newcomer")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill("a long enough password")
    page.get_by_role("button", name="Create account").click()
    expect(page).to_have_url(re.compile(r"/confirm-email$"))

    (m,) = mail.outbox
    assert m.to == email
    link = re.search(rf"{re.escape(live_url)}/confirm/[\w-]+", m.body).group(0)
    page.goto(link)
    expect(page).to_have_url(re.compile(rf"^{re.escape(live_url)}/(\?.*)?$"))

    page.get_by_placeholder("Workspace name").fill("My research")
    page.locator('form[action="/workspaces"] button').click()
    expect(page).to_have_url(re.compile(r"/w/[\w-]+"))
    form = page.locator('form[action$="/projects"]')
    form.locator('input[name="name"]').fill("Invoicing interviews")
    form.locator("button").click()
    expect(page).to_have_url(re.compile(r"/p/[\w-]+"))
    expect(page.get_by_role("heading", level=1)).to_contain_text("Invoicing interviews")


# 2. upload (paste), then highlight, then tag, then search

def test_browser_02_paste_highlight_tag_search(browser_project):
    page, client, pid = browser_project
    page.goto(f"/p/{pid}")
    form = page.locator(f'form[action="/p/{pid}/transcripts/paste"]')
    form.locator("xpath=ancestor::details[1]/summary").click()
    form.locator('input[name="title"]').fill("Priya call")
    form.locator('textarea[name="body"]').fill(INTERVIEW)
    form.get_by_role("button", name="Add transcript").click()
    expect(page).to_have_url(re.compile(rf"/p/{pid}/t/[\w-]+"))
    tid = re.search(rf"/p/{pid}/t/([\w-]+)", page.url).group(1)

    highlight_by_typing(page, "I chase it by phone every single time", tags="Late payments",
                        note="Chasing by phone")
    (h,) = client.get(f"/api/v1/projects/{pid}/highlights").json()
    assert h["text"] == "I chase it by phone every single time" and h["transcript_id"] == tid
    assert [t["name"] for t in h["tags"]] == ["Late payments"] and h["note"] == "Chasing by phone"
    expect(page.locator(f"#h-{h['id']}")).to_contain_text("Late payments")

    page.goto(f"/p/{pid}/search?q=phone")
    link = page.locator(f'a[href^="/p/{pid}/t/{tid}"]').first
    expect(link).to_be_visible()
    link.click()
    expect(page).to_have_url(re.compile(rf"/p/{pid}/t/{tid}"))
    expect(page.locator("#body")).to_contain_text("I chase it by phone every single time")


# 5. invite, then accept, then collaborate

@local_only("inviting a colleague creates an account and workspace membership")
def test_browser_05_invite_accept_collaborate(new_page, live_settings, live_url, client):
    slug, pid = new_project(client, "Browser team", "Team research")
    paste(client, pid, "Priya call", INTERVIEW)
    email = f"colleague-{uuid.uuid4().hex[:8]}@example.com"

    owner = new_page()
    log_in(owner)
    owner.goto(f"/w/{slug}/members")
    form = owner.locator(f'form[action="/w/{slug}/members/invite"]')
    form.locator('input[name="email"]').fill(email)
    expect(form.locator('select[name="role"]')).to_have_value("editor")  # the first choice
    form.get_by_role("button", name="Invite").click()
    link = re.search(rf"{re.escape(live_url)}/invite/[\w-]+", owner.content())
    assert link, "the invite page shows no link"

    colleague = new_page()
    colleague.goto(link.group(0))
    expect(colleague.get_by_role("heading", level=1)).to_contain_text("Join")
    colleague.get_by_role("link", name="Create an account").click()
    expect(colleague.get_by_label("Email")).to_have_value(email)
    colleague.get_by_label("Your name").fill("Colleague")
    colleague.get_by_label("Password").fill("colleague password")
    colleague.get_by_role("button", name="Create account").click()
    # an invite link proves nothing about the mailbox (the owner can copy it), so the address is confirmed too
    expect(colleague).to_have_url(re.compile(r"/confirm-email$"))
    (m,) = [m for m in mail.outbox if m.to == email and "/confirm/" in m.body]
    colleague.goto(re.search(rf"{re.escape(live_url)}/confirm/[\w-]+", m.body).group(0))
    colleague.goto(f"/w/{slug}")
    expect(colleague).to_have_url(re.compile(rf"/w/{slug}$"))

    colleague.goto(f"/p/{pid}")
    colleague.get_by_role("link", name="Priya call").first.click()
    highlight_by_typing(colleague, "A reminder that goes out by itself", tags="Automation")
    owner.goto(f"/p/{pid}/highlights")
    expect(owner.get_by_text("A reminder that goes out by itself").first).to_be_visible()


# 6. private project, then permission restriction

@local_only("checking private access needs a second workspace member")
def test_browser_06_private_project(new_page, client, new_client):
    slug, pid = new_project(client, "Browser private", "Pricing secrets")
    editor = new_client()
    r = client.post(f"/w/{slug}/members/invite", data={"email": editor.email, "role": "editor"})
    assert r.status_code in (200, 303)

    owner = new_page()
    log_in(owner)
    owner.goto(f"/p/{pid}")
    owner.locator("details#access > summary").click()
    owner.get_by_role("button", name="Make private").click()
    owner.locator(".vd-confirm-go").click()  # the confirm box
    expect(owner.locator(".flash")).to_contain_text("Private now")
    expect(owner.locator(".badge", has_text="Private")).to_be_visible()

    other = new_page()
    log_in(other, editor.email, "another long password")
    other.goto(f"/w/{slug}")
    expect(other.get_by_text("Pricing secrets")).to_have_count(0)
    resp = other.goto(f"/p/{pid}")
    assert resp.status == 404


# comments: mention someone from the menu, then they find it in their inbox

@local_only("mentions and replies need a second account and inbox")
def test_browser_comment_mention_inbox(new_page, client, new_client):
    slug, pid = new_project(client, "Browser talk", "Talk study")
    tid = paste(client, pid, "Priya call", INTERVIEW)["id"]
    viewer = new_client()
    r = client.post(f"/w/{slug}/members/invite", data={"email": viewer.email, "role": "viewer"})
    assert r.status_code in (200, 303)
    name = viewer.email.split("@")[0]

    owner = new_page()
    log_in(owner)
    owner.goto(f"/p/{pid}/t/{tid}")
    box = owner.locator("#cm-new-text")
    box.fill("Worth a look:")
    owner.locator("#cm-new").select_option(label=name)
    expect(box).to_have_value(f"Worth a look: @{name} ")
    owner.get_by_role("button", name="Comment", exact=True).click()
    expect(owner.locator(".cm-body .mention")).to_have_text(f"@{name}")

    other = new_page()
    log_in(other, viewer.email, "another long password")
    expect(other.locator(".side-count")).to_contain_text("1")
    other.get_by_role("link", name=re.compile("Inbox")).click()
    other.get_by_role("link", name=re.compile("mentioned you on the interview")).click()
    expect(other).to_have_url(re.compile(rf"/p/{pid}/t/{tid}#c-"))
    # a viewer can reply
    other.locator(".cm-reply > summary").click()
    other.locator(".cm-reply textarea").fill("On it.")
    other.locator(".cm-reply").get_by_role("button", name="Reply").click()
    expect(other.locator(".cm-replies .cm-body", has_text="On it.")).to_be_visible()
