def _setup(client):
    ws = client.post("/api/v1/workspaces", json={"name": "Acme", "slug": "acme"}).json()
    proj = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Onboarding study"}).json()
    return ws, proj


def test_health(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_full_flow(client):
    ws, proj = _setup(client)
    pid = proj["id"]

    body = "We churned because onboarding took three weeks. Pricing was fine."
    t = client.post(f"/api/v1/projects/{pid}/transcripts",
                    json={"title": "Call with Dana", "body": body, "participant": "Dana"})
    assert t.status_code == 201, t.text
    tid = t.json()["id"]

    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "Onboarding pain", "color": "#ff8800"}).json()
    dup = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "onboarding PAIN"})
    assert dup.status_code == 409

    start = body.index("onboarding")
    h = client.post(f"/api/v1/projects/{pid}/highlights",
                    json={"transcript_id": tid, "start_offset": start, "end_offset": start + len("onboarding took three weeks"),
                          "tag_ids": [tag["id"]]})
    assert h.status_code == 201, h.text
    assert h.json()["text"] == "onboarding took three weeks"
    assert [x["name"] for x in h.json()["tags"]] == ["Onboarding pain"]

    by_tag = client.get(f"/api/v1/projects/{pid}/highlights", params={"tag_id": tag["id"]}).json()
    assert len(by_tag) == 1

    hits = client.get(f"/api/v1/projects/{pid}/search", params={"q": "onboarding weeks"}).json()
    kinds = {hit["kind"] for hit in hits}
    assert kinds == {"transcript", "highlight"}
    assert hits[0]["kind"] == "highlight"  # highlights rank above whole transcripts

    assert client.get(f"/api/v1/projects/{pid}/search", params={"q": "spaceship"}).json() == []


def test_bad_offsets_rejected(client):
    _, proj = _setup_other(client)
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts", json={"title": "x", "body": "short"}).json()
    r = client.post(f"/api/v1/projects/{proj['id']}/highlights",
                    json={"transcript_id": t["id"], "start_offset": 2, "end_offset": 99})
    assert r.status_code == 422


def test_vtt_upload(client):
    _, proj = _setup_other(client, slug="vtt")
    vtt = b"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v Sam>Exports are painful.\n"
    r = client.post(f"/api/v1/projects/{proj['id']}/transcripts/upload",
                    files={"file": ("call.vtt", vtt, "text/vtt")})
    assert r.status_code == 201, r.text
    assert r.json()["body"] == "Sam: Exports are painful."
    assert r.json()["segments"][0]["start_ms"] == 1000


def test_tag_from_other_workspace_rejected(client):
    ws_a, proj_a = _setup_other(client, slug="a")
    ws_b, _ = _setup_other(client, slug="b")
    foreign = client.post(f"/api/v1/workspaces/{ws_b['id']}/tags", json={"name": "Foreign"}).json()
    t = client.post(f"/api/v1/projects/{proj_a['id']}/transcripts", json={"title": "x", "body": "hello world"}).json()
    r = client.post(f"/api/v1/projects/{proj_a['id']}/highlights",
                    json={"transcript_id": t["id"], "start_offset": 0, "end_offset": 5, "tag_ids": [foreign["id"]]})
    assert r.status_code == 422


def _setup_other(client, slug="other"):
    ws = client.post("/api/v1/workspaces", json={"name": slug, "slug": slug}).json()
    proj = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "p"}).json()
    return ws, proj
