"""QC regressions: API validation of names, titles and odd input (null, blanks, NUL, huge numbers)."""
from tests.helpers import make_project


def test_null_name_or_title_is_refused_with_422(client):
    ws, proj = make_project(client)
    pid = proj["id"]
    r = client.patch(f"/api/v1/projects/{pid}", json={"name": None})
    assert r.status_code == 422 and "name can't be empty" in r.text
    t = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "T", "body": "hello"}).json()
    r = client.patch(f"/api/v1/projects/{pid}/transcripts/{t['id']}", json={"title": None})
    assert r.status_code == 422 and "title can't be empty" in r.text
    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "Pricing"}).json()
    r = client.patch(f"/api/v1/workspaces/{ws['id']}/tags/{tag['id']}", json={"name": None})
    assert r.status_code == 422 and "name can't be empty" in r.text
    # Leaving the field out still leaves it as it is.
    assert client.patch(f"/api/v1/projects/{pid}", json={"description": "d"}).json()["name"] == "Study"


def test_blank_names_are_refused_and_spaces_trimmed(client):
    r = client.post("/api/v1/workspaces", json={"name": "   ", "slug": "blank-name"})
    assert r.status_code == 422 and "name can't be blank" in r.text
    ws = client.post("/api/v1/workspaces", json={"name": "  Spaced ws ", "slug": "spaced-ws"}).json()
    assert ws["name"] == "Spaced ws"
    wid = ws["id"]
    assert client.post(f"/api/v1/workspaces/{wid}/projects", json={"name": "  "}).status_code == 422
    proj = client.post(f"/api/v1/workspaces/{wid}/projects", json={"name": "  Spaced  name  "}).json()
    assert proj["name"] == "Spaced  name"
    pid = proj["id"]
    assert client.patch(f"/api/v1/projects/{pid}", json={"name": " \t "}).status_code == 422
    assert client.patch(f"/api/v1/projects/{pid}", json={"name": " New "}).json()["name"] == "New"
    assert client.post(f"/api/v1/workspaces/{wid}/tags", json={"name": "   "}).status_code == 422
    tag = client.post(f"/api/v1/workspaces/{wid}/tags", json={"name": " Mobile "}).json()
    assert tag["name"] == "Mobile"
    assert client.patch(f"/api/v1/workspaces/{wid}/tags/{tag['id']}", json={"name": "  "}).status_code == 422
    assert client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "   ", "body": "x"}).status_code == 422
    t = client.post(f"/api/v1/projects/{pid}/transcripts",
                    json={"title": " Call ", "body": "hello", "participant": "  "}).json()
    assert t["title"] == "Call" and t["participant"] is None
    assert client.patch(f"/api/v1/projects/{pid}/transcripts/{t['id']}", json={"title": "  "}).status_code == 422
    up = client.post(f"/api/v1/projects/{pid}/transcripts/upload", data={"title": "   "},
                     files={"file": ("call-notes.txt", b"Ana: hi\nBo: hello")})
    assert up.status_code == 201 and up.json()["title"] == "Call Notes"


def test_huge_before_is_refused(client):
    ws, _ = make_project(client)
    for path in ("access-log", "audit"):
        r = client.get(f"/api/v1/workspaces/{ws['id']}/{path}", params={"before": "99999999999999999999"})
        assert r.status_code == 422, (path, r.text)
        assert client.get(f"/api/v1/workspaces/{ws['id']}/{path}", params={"before": -5}).json() == []
