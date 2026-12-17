"""Grouped search, filters and saved searches on the search pages (app/search_web.py, app/search_view.py).

Master plan step 45: results grouped by interview, project or tag with highlight · interview · participant counts,
filters for project, tag, participant, interview, interview date and where to look, and searches saved per person.
"""
import re

import pytest
from sqlalchemy import select

from app import auth
from app.db import SessionLocal
from app.models import SavedSearch, User
from tests.helpers import load_sample_set, make_project


def join(ws_id, email, role):
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.email == email))
        auth.add_member(db, ws_id, uid, role)
        db.commit()


def tag_id(client, ws, name):
    return next(t["id"] for t in client.get(f"/api/v1/workspaces/{ws['id']}/tags").json() if t["name"] == name)


def interview_id(client, proj, participant):
    return next(t["id"] for t in client.get(f"/api/v1/projects/{proj['id']}/transcripts").json()
                if t["participant"] == participant)


def groups(html):
    """The group headings in page order: an interview's heading, a project's name, a tag's name or "No tag"."""
    out = []
    for li in re.findall(r'<li class="group[^"]*">(.*?)</header>', html, re.S):
        h2 = re.search(r"<h2>(.*?)</h2>", li, re.S).group(1)
        out.append(" ".join(re.sub(r"<[^>]+>", "", h2).split()))
    return out


@pytest.fixture(scope="module")
def sample(client):
    ws, proj = load_sample_set(client, "Invoicing study")
    other = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Renewal interviews"}).json()
    dana = client.post(f"/api/v1/projects/{other['id']}/transcripts", json={
        "title": "Call with Dana", "participant": "Dana  ruiz", "interview_date": "2026-11-20",
        "body": "The invoice reminders arrive too late, so nobody sees the invoice until the due date."}).json()
    client.post(f"/api/v1/projects/{other['id']}/highlights",
                json={"transcript_id": dana["id"], "start_offset": 4, "end_offset": 34})
    return {"ws": ws, "proj": proj, "other": other, "dana": dana}


def test_group_by_project_counts_each_project(client, sample):
    ws = sample["ws"]
    html = client.get(f"/w/{ws['slug']}/search", params={"q": "invoice", "group": "project"}).text
    assert groups(html) == ["Invoicing study", "Renewal interviews"] or \
        groups(html) == ["Renewal interviews", "Invoicing study"]
    assert 'class="group wide project"' in html and 'aria-current="true">Project</a>' in html
    # each match says which interview it came from, since the group no longer does
    assert 'class="from' in html and "Dana ruiz" in html
    # the spread line counts highlights, interviews and people for the group
    assert re.search(r"\d+ highlights? · \d+ interviews? · \d+ participants?", html)


def test_group_by_tag_puts_a_highlight_under_each_of_its_tags(client, sample):
    ws = sample["ws"]
    html = client.get(f"/w/{ws['slug']}/search", params={"q": "pricing seat", "group": "tag", "only": "highlights"}).text
    heads = groups(html)
    # "Per-seat pricing makes no sense ... accountant" is tagged Pricing and Accountants
    assert "Pricing" in heads and "Accountants" in heads
    assert heads.index("Pricing") < heads.index("Accountants")  # more participants first
    # the most quoted tag leads; untagged quotes and transcript passages come last as "No tag"
    html = client.get(f"/w/{ws['slug']}/search", params={"q": "invoice", "group": "tag"}).text
    assert groups(html)[-1] == "No tag" and "transcript passage" in html


def test_interview_grouping_is_unchanged_by_default(client, sample):
    ws = sample["ws"]
    html = client.get(f"/w/{ws['slug']}/search", params={"q": "invoice"}).text
    assert '<li class="group">' in html and "wide" not in "".join(re.findall(r'<li class="group[^"]*">', html))
    assert 'aria-current="true">Interview</a>' in html


def test_project_filter_and_unknown_ids_are_dropped(client, sample):
    ws, other = sample["ws"], sample["other"]
    html = client.get(f"/w/{ws['slug']}/search", params={"q": "invoice", "project": other["id"]}).text
    assert groups(html) == ["Dana ruiz"]
    assert "Project: Renewal interviews" in html  # the "Narrowed to" row
    # an id from nowhere is ignored rather than filtering everything out
    html = client.get(f"/w/{ws['slug']}/search", params={
        "q": "invoice", "project": "6f0c7a1e-0000-4000-8000-000000000000", "tag": "not-an-id"}).text
    assert "Narrowed to" not in html and len(groups(html)) > 1


def test_tag_filter_takes_several_tags(client, sample):
    ws = sample["ws"]
    mobile, payments = tag_id(client, ws, "Mobile"), tag_id(client, ws, "Payments")
    html = client.get(f"/w/{ws['slug']}/search", params={"tag": mobile}).text
    assert "Tag: Mobile" in html and "card payment" in html and "from my phone" in html
    one = client.get(f"/w/{ws['slug']}/search", params={"tag": payments}).text
    assert "card payment" in one and "from my phone" not in one
    both = client.get(f"/w/{ws['slug']}/search", params=[("tag", mobile), ("tag", payments)]).text
    assert "from my phone" in both  # any of the tags


def test_participant_filter_matches_names_however_spaced(client, sample):
    ws = sample["ws"]
    html = client.get(f"/w/{ws['slug']}/search", params={"q": "invoice", "participant": "DANA RUIZ"}).text
    assert groups(html) == ["Dana ruiz"] and "Participant: Dana ruiz" in html
    page = client.get(f"/w/{ws['slug']}/search").text
    assert 'value="dana ruiz"' in page  # listed once, by its key


def test_interview_and_date_filters(client, sample):
    ws, proj, dana = sample["ws"], sample["proj"], sample["dana"]
    hana = interview_id(client, proj, "Hana Kim")
    html = client.get(f"/w/{ws['slug']}/search", params={"interview": hana}).text
    assert groups(html) == ["Hana Kim"] and "Interview: Hana Kim" in html and "1 interview" in html
    # dates: only Dana's call (Nov 20) and Priya's (Nov 6) have one; reversed dates are swapped, not empty
    html = client.get(f"/w/{ws['slug']}/search", params={"q": "invoice", "from": "2026-11-30", "to": "2026-11-10"}).text
    assert groups(html) == ["Dana ruiz"] and "From Nov 10, 2026" in html and "To Nov 30, 2026" in html
    html = client.get(f"/w/{ws['slug']}/search", params={"q": "invoice", "to": "2026-11-01"}).text
    assert "Nothing matched with these filters" in html
    assert client.get(f"/w/{ws['slug']}/search", params={"from": "not a date"}).status_code == 200
    assert "Narrowed to" not in client.get(f"/w/{ws['slug']}/search", params={"interview": dana["id"] + "x"}).text
    assert "Dana ruiz · Call with Dana · 2026-11-20</option>" in html  # the picker tidies the name's spacing


def test_look_in_highlights_or_transcripts(client, sample):
    ws = sample["ws"]
    hl = client.get(f"/w/{ws['slug']}/search", params={"q": "invoice", "only": "highlights"}).text
    assert 'badge">Highlight' in hl and 'badge">Transcript' not in hl and "Highlights only" in hl
    tr = client.get(f"/w/{ws['slug']}/search", params={"q": "invoice", "only": "transcripts"}).text
    assert 'badge">Transcript' in tr and 'badge">Highlight<' not in tr
    # with no words, only highlights can be listed
    empty = client.get(f"/w/{ws['slug']}/search", params={"only": "transcripts"}).text
    assert "Transcripts are searched by their words" in empty


def test_browsing_by_filter_lists_highlights_newest_interview_first(client, sample):
    ws, other = sample["ws"], sample["other"]
    html = client.get(f"/w/{ws['slug']}/search", params={"project": other["id"]}).text
    assert "1 highlight</strong>" in html and "invoice reminders arrive" in html
    html = client.get(f"/w/{ws['slug']}/search", params={"only": "highlights"}).text
    assert groups(html)[0] == "Dana ruiz"  # the newest interview date first


def test_project_page_search_has_no_project_grouping(client, sample):
    proj = sample["proj"]
    html = client.get(f"/p/{proj['id']}/search", params={"q": "invoice", "group": "project"}).text
    assert 'aria-current="true">Interview</a>' in html and ">Project</a>" not in html
    assert "Dana" not in html


def test_save_open_update_and_delete_a_search(client, sample):
    ws, other = sample["ws"], sample["other"]
    r = client.post(f"/w/{ws['slug']}/saved-searches", data={
        "q": "invoice", "group": "tag", "project": other["id"], "name": "  Late   invoices "}, follow_redirects=False)
    assert r.status_code == 303
    url = r.headers["location"]
    assert url.startswith(f"/w/{ws['slug']}/search?q=invoice&group=tag&project=")
    page = client.get(url).text
    assert "Saved “Late invoices”" in page and 'aria-current="page">Late invoices</a>' in page
    assert "This is your saved search “Late invoices”" in page and "Save this search as" not in page
    # the same name, in any case, replaces it rather than adding a second
    r = client.post(f"/w/{ws['slug']}/saved-searches", data={"q": "reminders", "name": "late INVOICES"},
                    follow_redirects=False)
    assert "Updated your saved search" in client.get(r.headers["location"]).text
    with SessionLocal() as db:
        rows = db.scalars(select(SavedSearch).where(SavedSearch.name.ilike("late invoices"))).all()
        assert len(rows) == 1 and rows[0].params == {"q": ["reminders"]}
        sid = rows[0].id
    # nothing to save
    r = client.post(f"/w/{ws['slug']}/saved-searches", data={"name": "empty"}, follow_redirects=True)
    assert "Nothing to save yet" in r.text
    r = client.post(f"/w/{ws['slug']}/saved-searches/{sid}/delete", follow_redirects=True)
    assert "Deleted the saved search “Late invoices”" in r.text
    assert client.post(f"/w/{ws['slug']}/saved-searches/{sid}/delete").status_code == 404


def test_saved_search_on_a_project_page_reopens_there(client, sample):
    ws, proj = sample["ws"], sample["proj"]
    r = client.post(f"/w/{ws['slug']}/saved-searches", data={"q": "bank", "scope": proj["id"]},
                    follow_redirects=False)
    assert r.headers["location"].startswith(f"/p/{proj['id']}/search?q=bank&msg=")
    assert "Saved “bank”" in client.get(r.headers["location"]).text
    # a project in another workspace can't be the scope
    _, elsewhere = make_project(client, "Elsewhere")
    assert client.post(f"/w/{ws['slug']}/saved-searches", data={"q": "bank", "scope": elsewhere["id"]}).status_code == 404


def test_saved_searches_are_personal_and_viewers_can_save(client, sample, new_client):
    ws = sample["ws"]
    client.post(f"/w/{ws['slug']}/saved-searches", data={"q": "export", "name": "Owner only"})
    viewer = new_client()
    join(ws["id"], viewer.email, "viewer")
    page = viewer.get(f"/w/{ws['slug']}/search", params={"q": "export"}).text
    assert "Owner only" not in page and "Save this search as" in page
    r = viewer.post(f"/w/{ws['slug']}/saved-searches", data={"q": "export", "name": "Mine"}, follow_redirects=True)
    assert "Saved “Mine”" in r.text and "Owner only" not in r.text
    with SessionLocal() as db:
        owner_row = db.scalar(select(SavedSearch).where(SavedSearch.name == "Owner only"))
    assert viewer.post(f"/w/{ws['slug']}/saved-searches/{owner_row.id}/delete").status_code == 404
    # someone outside the workspace gets nothing
    stranger = new_client()
    assert stranger.post(f"/w/{ws['slug']}/saved-searches", data={"q": "export"}).status_code == 404
    assert stranger.get(f"/w/{ws['slug']}/search", params={"q": "export"}).status_code == 404


def test_saved_search_limit(client, monkeypatch):
    from app import search_web
    ws, proj = make_project(client, "Limit study")
    monkeypatch.setattr(search_web, "MAX_SAVED", 2)
    for word in ("one", "two"):
        client.post(f"/w/{ws['slug']}/saved-searches", data={"q": word})
    r = client.post(f"/w/{ws['slug']}/saved-searches", data={"q": "three"}, follow_redirects=True)
    assert "Not saved: you have 2 saved searches here" in r.text
    # updating one that exists still works at the limit
    r = client.post(f"/w/{ws['slug']}/saved-searches", data={"q": "two", "only": "highlights", "name": "two"},
                    follow_redirects=True)
    assert "Updated your saved search" in r.text


def test_private_project_stays_out_of_filters_and_saved_searches(client, sample, new_client):
    ws, other = sample["ws"], sample["other"]
    editor = new_client()
    join(ws["id"], editor.email, "editor")
    r = editor.post(f"/w/{ws['slug']}/saved-searches", data={"q": "invoice", "scope": other["id"], "name": "Renewals"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert client.post(f"/p/{other['id']}/private", follow_redirects=False).status_code == 303
    try:
        # the editor isn't on the private project: its saved search, filter choices and results are gone
        page = editor.get(f"/w/{ws['slug']}/search", params={"q": "invoice", "project": other["id"]}).text
        assert "Renewals" not in page and "Renewal interviews" not in page and "Dana" not in page
        assert "Narrowed to" not in page
        assert editor.post(f"/w/{ws['slug']}/saved-searches",
                           data={"q": "invoice", "scope": other["id"]}).status_code == 404
    finally:
        client.post(f"/p/{other['id']}/shared", follow_redirects=False)
