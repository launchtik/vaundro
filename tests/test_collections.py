"""Shared research collections (app/research_collections.py, app/collections_web.py, master plan step 59)."""
import uuid

from sqlalchemy import select

from app.db import SessionLocal
from app.models import AuditEvent, Collection, CollectionItem
from tests.helpers import make_project
from tests.test_private_projects import fill, join

BODY = "Mina: The invoice export took me an hour.\nMina: I gave up on the bulk edit.\n"


def _hl(client, pid, phrase, title="Call"):
    t = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": title, "participant": "Mina", "body": BODY}).json()
    s = BODY.index(phrase)
    r = client.post(f"/api/v1/projects/{pid}/highlights",
                    json={"transcript_id": t["id"], "start_offset": s, "end_offset": s + len(phrase)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _items(cid):
    with SessionLocal() as db:
        return {str(i.highlight_id) for i in db.scalars(select(CollectionItem).where(CollectionItem.collection_id == cid))}


def test_make_add_from_highlight_and_take_out(client):
    ws, p = make_project(client, "Export study")
    other = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Billing study"}).json()
    h1 = _hl(client, p["id"], "The invoice export took me an hour.")
    h2 = _hl(client, other["id"], "I gave up on the bulk edit.")

    # a new name in the highlight's box makes the collection
    r = client.post(f"/p/{p['id']}/h/{h1}/collect", data={"name": "  Export pain "}, follow_redirects=True)
    assert "a new collection, Export pain" in r.text
    with SessionLocal() as db:
        c = db.scalars(select(Collection).where(Collection.workspace_id == uuid.UUID(ws["id"]))).one()
        cid = c.id
    # the same name, any case, adds to it; a second add is a no-op
    client.post(f"/p/{other['id']}/h/{h2}/collect", data={"name": "export PAIN"})
    r = client.post(f"/p/{other['id']}/h/{h2}/collect", data={"name": "Export pain"}, follow_redirects=True)
    assert "Already in Export pain" in r.text
    assert _items(cid) == {h1, h2}

    page = client.get(f"/w/{ws['slug']}/collections/{cid}").text
    assert "Export study" in page and "Billing study" in page and "2 highlights" in page and "from 2 projects" in page
    listing = client.get(f"/w/{ws['slug']}/collections").text
    assert "Export pain" in listing and "2 highlights" in listing
    assert "Export pain" in client.get(f"/p/{p['id']}/h/{h1}").text  # "In Export pain" on the highlight

    client.post(f"/w/{ws['slug']}/collections/{cid}/remove/{h2}")
    assert _items(cid) == {h1}
    client.post(f"/w/{ws['slug']}/collections/{cid}/edit", data={"name": "Exports", "description": "Why exports hurt"})
    assert "Why exports hurt" in client.get(f"/w/{ws['slug']}/collections/{cid}").text
    client.post(f"/w/{ws['slug']}/collections/{cid}/delete")
    with SessionLocal() as db:
        assert db.get(Collection, cid) is None
        acts = set(db.scalars(select(AuditEvent.action).where(AuditEvent.workspace_id == uuid.UUID(ws["id"]))))
    assert {"collection.created", "collection.renamed", "collection.deleted"} <= acts
    # the highlight itself is untouched
    assert client.get(f"/p/{p['id']}/h/{h1}").status_code == 200


def test_names_are_unique_and_checked(client):
    ws, _ = make_project(client)
    assert client.post(f"/w/{ws['slug']}/collections", data={"name": "Churn"}, follow_redirects=False).status_code == 303
    r = client.post(f"/w/{ws['slug']}/collections", data={"name": "churn"})
    assert "already" in r.text
    r = client.post(f"/w/{ws['slug']}/collections", data={"name": "   "})
    assert r.status_code == 200 and "error" in r.text


def test_add_a_whole_tag(client):
    ws, p = make_project(client, "Tag study")
    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "Exports"}).json()["id"]
    t = client.post(f"/api/v1/projects/{p['id']}/transcripts", json={"title": "A", "body": BODY}).json()
    for s, e in ((0, 10), (11, 30)):
        client.post(f"/api/v1/projects/{p['id']}/highlights",
                    json={"transcript_id": t["id"], "start_offset": s, "end_offset": e, "tag_ids": [tag]})
    assert "Add all 2 to a collection" in client.get(f"/p/{p['id']}/highlights", params={"tag": tag}).text
    r = client.post(f"/p/{p['id']}/highlights/collect", data={"name": "Tagged", "tag": tag}, follow_redirects=True)
    assert "Added 2 highlights" in r.text
    r = client.post(f"/w/{ws['slug']}/highlights/collect", data={"name": "Tagged", "tag": tag}, follow_redirects=True)
    assert "All 2 were already in Tagged" in r.text


def test_api(client):
    ws, p = make_project(client, "API study")
    h = _hl(client, p["id"], "I gave up on the bulk edit.")
    base = f"/api/v1/workspaces/{ws['id']}/collections"
    r = client.post(base, json={"name": "Bulk edit"})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    assert client.post(f"{base}/{cid}/highlights", json={"highlight_ids": [h]}).json() == {"added": 1}
    assert client.post(f"{base}/{cid}/highlights", json={"highlight_ids": [str(uuid.uuid4())]}).status_code == 422
    got = client.get(f"{base}/{cid}").json()
    assert got["highlight_ids"] == [h] and got["highlights"] == 1
    assert [c["name"] for c in client.get(base).json()] == ["Bulk edit"]
    assert client.delete(f"{base}/{cid}/highlights/{h}").status_code == 204
    assert client.delete(f"{base}/{cid}").status_code == 204
    assert client.get(f"{base}/{cid}").status_code == 404


def test_viewers_read_and_private_projects_stay_hidden(client, new_client):
    ws, open_p = make_project(client, "Open")
    secret = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Secret"}).json()
    fill(client, open_p, "openword")
    fill(client, secret, "zebrafish")
    vi, ed = new_client(), new_client()
    join(ws["id"], vi.email, "viewer")
    join(ws["id"], ed.email, "editor")
    hl = {r["project_id"]: r["id"] for pid in (open_p["id"], secret["id"])
          for r in client.get(f"/api/v1/projects/{pid}/highlights").json()}
    base = f"/api/v1/workspaces/{ws['id']}/collections"
    cid = client.post(base, json={"name": "Mixed"}).json()["id"]
    client.post(f"{base}/{cid}/highlights", json={"highlight_ids": list(hl.values())})
    assert client.post(f"/p/{secret['id']}/private").status_code in (200, 303)

    page = vi.get(f"/w/{ws['slug']}/collections/{cid}").text
    assert "openword" in page and "zebrafish" not in page and "Secret" not in page
    assert vi.get(f"{base}/{cid}").json()["highlight_ids"] == [hl[open_p["id"]]]
    assert client.get(f"{base}/{cid}").json()["highlights"] == 2  # the owner sees both
    # an editor who can't see the private project can't add from it
    assert ed.post(f"{base}/{cid}/highlights", json={"highlight_ids": [hl[secret["id"]]]}).status_code == 422
    # ... nor take one out of the collection
    assert ed.delete(f"{base}/{cid}/highlights/{hl[secret['id']]}").status_code == 404
    assert client.get(f"{base}/{cid}").json()["highlights"] == 2
    # viewers can't change anything
    assert vi.post(base, json={"name": "Nope"}).status_code == 403
    assert vi.post(f"/w/{ws['slug']}/collections/{cid}/delete").status_code == 403
    assert "Make a collection" not in vi.get(f"/w/{ws['slug']}/collections").text


# --- plans -----------------------------------------------------------------------------------------------------------

from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: E402,F401
from tests.test_plan_features import end_plan  # noqa: E402


def test_starter_reads_but_cannot_add(client, hosted):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="starter")
    pid = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Starter study"}).json()["id"]
    h = _hl(client, pid, "I gave up on the bulk edit.")
    with SessionLocal() as db:  # made while on a bigger plan
        c = Collection(workspace_id=uuid.UUID(ws["id"]), name="Kept")
        db.add(c)
        db.flush()
        db.add(CollectionItem(collection_id=c.id, highlight_id=uuid.UUID(h)))
        db.commit()
        cid = c.id
    page = client.get(f"/w/{ws['slug']}/collections").text
    assert "Kept" in page and "Make a collection" not in page and "Team plan" in page
    assert "Add to collection" not in client.get(f"/p/{pid}/h/{h}").text
    r = client.post(f"/w/{ws['slug']}/collections", data={"name": "New"}, follow_redirects=False)
    assert r.status_code == 303 and "Not" in r.headers["location"]
    assert client.post(f"/api/v1/workspaces/{ws['id']}/collections", json={"name": "New"}).status_code == 402
    # taking out and deleting still work
    client.post(f"/w/{ws['slug']}/collections/{cid}/remove/{h}")
    assert _items(cid) == set()
    client.post(f"/w/{ws['slug']}/collections/{cid}/delete")
    with SessionLocal() as db:
        assert db.get(Collection, cid) is None
    end_plan(client, ws["id"], sid, "starter")


def test_team_plan_adds(client, hosted):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="team")
    pid = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Team study"}).json()["id"]
    h = _hl(client, pid, "I gave up on the bulk edit.")
    assert "Add to collection" in client.get(f"/p/{pid}/h/{h}").text
    r = client.post(f"/p/{pid}/h/{h}/collect", data={"name": "Team set"}, follow_redirects=True)
    assert "Team set" in r.text
    end_plan(client, ws["id"], sid, "team")
