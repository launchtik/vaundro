from tests.helpers import make_project


def _hl(client, pid, tid, body, phrase, tag_ids=()):
    s = body.index(phrase)
    return client.post(f"/api/v1/projects/{pid}/highlights", json={
        "transcript_id": tid, "start_offset": s, "end_offset": s + len(phrase), "tag_ids": list(tag_ids)}).json()


def test_tag_rename_delete_and_counts(client):
    ws, proj = make_project(client)
    pid, wid = proj["id"], ws["id"]
    body = "Billing is confusing. Invoices arrive late."
    t = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "Billing call", "body": body}).json()
    tag = client.post(f"/api/v1/workspaces/{wid}/tags", json={"name": "Billing"}).json()
    other = client.post(f"/api/v1/workspaces/{wid}/tags", json={"name": "Invoices", "project_id": pid}).json()
    h = _hl(client, pid, t["id"], body, "Billing is confusing", [tag["id"]])

    r = client.patch(f"/api/v1/workspaces/{wid}/tags/{tag['id']}", json={"name": "Billing pain", "color": "#aa3300"})
    assert r.json()["name"] == "Billing pain"
    assert client.patch(f"/api/v1/workspaces/{wid}/tags/{tag['id']}", json={"name": "invoices"}).status_code == 200  # other scope
    counts = {x["id"]: x["highlight_count"] for x in client.get(f"/api/v1/workspaces/{wid}/tags").json()}
    assert counts == {tag["id"]: 1, other["id"]: 0}

    r = client.patch(f"/api/v1/projects/{pid}/highlights/{h['id']}", json={"note": " key ", "tag_ids": [other["id"]]})
    assert r.json()["note"] == "key" and [x["name"] for x in r.json()["tags"]] == ["Invoices"]
    assert client.delete(f"/api/v1/workspaces/{wid}/tags/{other['id']}").status_code == 204
    assert client.get(f"/api/v1/projects/{pid}/highlights", params={"untagged": True}).json()[0]["id"] == h["id"]
    assert client.delete(f"/api/v1/projects/{pid}/highlights/{h['id']}").status_code == 204


def test_workspace_search_spans_projects_and_filters_by_tag(client):
    ws, p1 = make_project(client, "Study A")
    p2 = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Study B"}).json()
    b1, b2 = "Exporting reports to PDF is slow.", "We export everything to CSV <script>x</script>."
    t1 = client.post(f"/api/v1/projects/{p1['id']}/transcripts", json={"title": "A1", "body": b1}).json()
    t2 = client.post(f"/api/v1/projects/{p2['id']}/transcripts", json={"title": "B1", "body": b2}).json()
    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "Export"}).json()
    _hl(client, p2["id"], t2["id"], b2, "We export everything to CSV", [tag["id"]])

    hits = client.get(f"/api/v1/workspaces/{ws['id']}/search", params={"q": "export"}).json()
    assert {h["project_id"] for h in hits} == {p1["id"], p2["id"]}
    assert {h["transcript_id"] for h in hits} == {t1["id"], t2["id"]}
    assert all("<script>" not in h["snippet"] for h in hits)
    assert any("<mark>" in h["snippet"] for h in hits)

    tagged = client.get(f"/api/v1/workspaces/{ws['id']}/search", params={"q": "export", "tag_id": tag["id"]}).json()
    assert [h["kind"] for h in tagged] == ["highlight"]
    only_p1 = client.get(f"/api/v1/projects/{p1['id']}/search", params={"q": "export"}).json()
    assert [h["transcript_id"] for h in only_p1] == [t1["id"]]


def test_project_rename_and_delete(client):
    ws, proj = make_project(client)
    assert client.patch(f"/api/v1/projects/{proj['id']}", json={"name": "Renamed"}).json()["name"] == "Renamed"
    assert client.delete(f"/api/v1/projects/{proj['id']}").status_code == 204
    assert client.get(f"/api/v1/projects/{proj['id']}").status_code == 404
