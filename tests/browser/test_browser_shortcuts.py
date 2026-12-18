"""Keyboard shortcuts (master plan step 46) pressed in a real browser: the ? sheet, j / k / o through highlights,
t and h on an interview, / for search, n for the next interview, keys left alone in a field, and the off switch."""
import re

from playwright.sync_api import expect

from tests.browser.test_browser_journeys import log_in
from tests.test_journeys import INTERVIEW, new_project, paste, select_text


def test_browser_keyboard_shortcuts(new_page, client):
    _, pid = new_project(client, "Keys", "Keys study")
    first = paste(client, pid, "Priya call", INTERVIEW)
    second = paste(client, pid, "Older call", "Sam: We pay on the last day of the month.")
    # the newer one is first in the project's list, so "n" on it goes to the other
    order = re.findall(rf'<a href="/p/{pid}/t/([^"]+)">', client.get(f"/p/{pid}").text.split("rows-link", 1)[1])
    top, other = order[0], order[1]
    top_body = INTERVIEW if top == first["id"] else second["body"]
    phrases = ["The first invoice is the scary one", "I chase it by phone"] if top == first["id"] else ["We pay"]
    ids = [select_text(client, pid, top, top_body, ph) for ph in phrases]

    page = new_page()
    log_in(page)
    page.goto(f"/p/{pid}/t/{top}")
    page.locator("main h1").click()   # focus on the page, not in a field

    page.keyboard.press("?")
    sheet = page.locator("#kb-sheet")
    expect(sheet).to_be_visible()
    expect(sheet).to_contain_text("Next interview")
    page.keyboard.press("Escape")
    expect(sheet).to_be_hidden()

    page.keyboard.press("j")
    card = page.locator(f"#h-{ids[0]}")
    expect(card).to_have_class(re.compile(r"\bkb-on\b"))
    expect(card).to_be_focused()
    page.keyboard.press("t")
    field = card.locator("details.add-tag input")
    expect(field).to_be_focused()
    page.keyboard.type("jk")                          # letters in a field are just letters
    expect(field).to_have_value("jk")
    expect(card).to_have_class(re.compile(r"\bkb-on\b"))
    field.fill("")
    page.locator("main h1").click()

    page.keyboard.press("h")
    expect(page.locator("#type-hl-words")).to_be_focused()
    page.locator("main h1").click()

    page.keyboard.press("/")
    expect(page.locator("header.top form.search input[name=q]")).to_be_focused()
    page.locator("main h1").click()

    page.keyboard.press("n")
    expect(page).to_have_url(re.compile(rf"/p/{pid}/t/{other}$"))
    page.locator("main h1").click()
    page.keyboard.press("p")
    expect(page).to_have_url(re.compile(rf"/p/{pid}/t/{top}$"))

    # the project's list: j picks the first interview, o opens it
    page.goto(f"/p/{pid}")
    page.locator("main h1").first.click()
    page.keyboard.press("j")
    page.keyboard.press("o")
    expect(page).to_have_url(re.compile(rf"/p/{pid}/t/{top}$"))

    # turned off in the sheet: j does nothing, and the menu link still opens the sheet
    page.locator("main h1").click()
    page.keyboard.press("?")
    page.locator("#kb-sheet [data-kb-switch]").uncheck()
    page.keyboard.press("Escape")
    page.locator("main h1").click()
    page.keyboard.press("j")
    expect(page.locator(".hl-card.kb-on")).to_have_count(0)
    page.keyboard.press("?")
    expect(sheet).to_be_hidden()
