"""Evidence comparison and contradiction flags (app/ai/evidence.py, app/evidence_web.py, migration 0031).

Every test uses a stand-in for the AI provider: FakeProvider, or the Recorder from the cross-project tests, which
returns a fixed answer and keeps every prompt. Nothing calls a real model.
"""
import io
import json
import re
import uuid
import zipfile

from sqlalchemy import select

from app import demo_mode
from app.ai.providers import FakeProvider
from app.db import SessionLocal
from app.models import EvidenceCheck
from tests.helpers import api_token, make_project
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401
from tests.test_cross_project import SECRET_WORD, Recorder, _join, add_interview, use  # noqa: F401
from tests.test_plan_features import end_plan

CLAIM = "Small teams find the price too high"


def study(client):
    """One project, five interviews: two say the price is too high (one only between the lines), one says it's
    fine, one says both, one never talks about price. Ana's line is also a highlight."""
    ws, p = make_project(client, "Pricing study")
    ana = add_interview(client, p["id"], "Ana call", "The price is too high for a team of three. Setup was easy.",
                        "Ana", highlight="The price is too high for a team of three.")
    bo = add_interview(client, p["id"], "Bo call", "We keep checking whether a cheaper tool would do. Docs are fine.",
                       "Bo")
    cy = add_interview(client, p["id"], "Cy call", "Honestly the price is fair for what we get.", "Cy")
    di = add_interview(client, p["id"], "Di call",
                       "At first the price felt fine. Later the price was too much once we grew.", "Di")
    ed = add_interview(client, p["id"], "Ed call", "We mostly talked about onboarding and the docs.", "Ed")
    return ws, p, {"ana": ana, "bo": bo, "cy": cy, "di": di, "ed": ed}


GOOD = {
    "summary": "Most who mention it find it too high [H1]; one finds it fair.",
    "evidence": [
        {"source_id": "H1", "quote": "The price is too high for a team of three.", "stance": "supports",
         "basis": "explicit", "why": "Says it outright."},
        {"source_id": "P2", "quote": "We keep checking whether a cheaper tool would do.", "stance": "supports",
         "basis": "inferred", "why": "Looking for cheaper tools."},
        {"source_id": "P3", "quote": "Honestly the price is fair for what we get.", "stance": "contradicts",
         "basis": "explicit", "why": "Says it's fair."},
        {"source_id": "P4", "quote": "At first the price felt fine.", "stance": "contradicts", "basis": "explicit",
         "why": "Fine at first."},
        {"source_id": "P4", "quote": "Later the price was too much once we grew.", "stance": "supports",
         "basis": "explicit", "why": "Too much later."},
        {"source_id": "P2", "quote": "Our CFO said it is a bargain.", "stance": "contradicts", "basis": "explicit",
         "why": "Made up."},
    ],
    "contradictions": [
        {"first": {"source_id": "H1", "quote": "The price is too high for a team of three."},
         "second": {"source_id": "P3", "quote": "Honestly the price is fair for what we get."},
         "explanation": "Ana [H1] says too high; Cy says fair."},
        {"first": {"source_id": "P4", "quote": "At first the price felt fine."},
         "second": {"source_id": "P4", "quote": "Later the price was too much once we grew."},
         "explanation": "Di changes their mind."},
        {"first": {"source_id": "H1", "quote": "The price is too high for a team of three."},
         "second": {"source_id": "P1", "quote": "Nobody ever said this."},
         "explanation": "One side made up."},
        {"first": {"source_id": "H1", "quote": "The price is too high for a team of three."},
         "second": {"source_id": "P1", "quote": "The price is too high for a team of three."},
         "explanation": "Same quote twice."},
    ],
    "limitations": ["Only five interviews [P1]."],
}


def run(client, ws, claim=CLAIM, projects=None, **kw):
    data = {"claim": claim}
    if projects:
        data["project"] = [p["id"] for p in projects]
    return client.post(f"/w/{ws['slug']}/evidence", data=data, **kw)


def checks(client, ws, **params):
    r = client.get(f"/api/v1/workspaces/{ws['id']}/ai/evidence", params=params)
    assert r.status_code == 200, r.text
    return r.json()


# --- the check -----------------------------------------------------------------------------------

def test_counts_by_interview_with_explicit_inferred_and_missing_apart(client, use):
    ws, p, t = study(client)
    rec = use(Recorder(answer=GOOD))
    r = run(client, ws, follow_redirects=False)
    assert r.status_code == 303 and re.search(r"/evidence/[0-9a-f-]{36}$", r.headers["location"])
    prompt = rec.prompts[-1]
    assert prompt.startswith("TASK: evidence check\nCLAIM: Small teams find the price too high")
    assert "[H1]" in prompt and "Interview: Ed call" in prompt and "explicit only when" in prompt

    res = checks(client, ws)[0]["result"]
    iv = res["interviews"]
    assert iv["for_explicit"]["transcript_ids"] == [t["ana"]["id"]]
    assert iv["for_inferred"]["transcript_ids"] == [t["bo"]["id"]]
    assert iv["against_explicit"]["transcript_ids"] == [t["cy"]["id"]]
    assert iv["against_inferred"]["interviews"] == 0
    assert iv["both"]["transcript_ids"] == [t["di"]["id"]]
    assert iv["not_discussed"]["transcript_ids"] == [t["ed"]["id"]]
    assert iv["not_read"]["interviews"] == 0
    # a made-up quote is shown with a warning and counted nowhere
    assert [e["verified"] for e in res["evidence"]] == [True, True, True, True, True, False]
    assert res["unverified"] == 1
    # the interview a quote belongs to comes from where it was found; ids are taken out of the model's words
    assert res["evidence"][0]["kind"] == "highlight" and res["evidence"][0]["participant"] == "Ana"
    assert res["summary"] == "Most who mention it find it too high; one finds it fair."
    assert res["limitations"] == ["Only five interviews."]

    page = client.get(r.headers["location"]).text
    assert "Where the interviews stand" in page and "Read in full, didn&#39;t discuss it" in page
    assert "not a survey" in page and "no proof of how common" in page
    assert "Said outright" in page and "Inferred" in page
    assert "1 of 6 quotes was not found" in page and "[H1]" not in page
    assert "Evidence for <small class=\"muted\">3</small>" in page
    # every quote links to its place in the interview
    for e in res["evidence"][:5]:
        assert f"?src=cite&amp;at={e['start_offset']}-{e['end_offset']}" in page


def test_contradictions_need_two_real_different_quotes(client, use):
    ws, p, t = study(client)
    use(Recorder(answer=GOOD))
    res = client.post(f"/api/v1/workspaces/{ws['id']}/ai/evidence", json={"claim": CLAIM}).json()["result"]
    flags = res["contradictions"]
    assert len(flags) == 2 and res["dropped_contradictions"] == 2
    a, b = flags
    assert a["first"]["highlight_id"] and a["first"]["transcript_id"] == t["ana"]["id"]
    assert a["second"]["kind"] == "passage" and a["second"]["participant"] == "Cy"
    assert not a["same_person"] and b["same_person"]
    assert a["explanation"] == "Ana says too high; Cy says fair."
    page = " ".join(client.get(f"/w/{ws['slug']}/evidence").text.split())
    assert "1 interview for" not in page  # two interviews are for: Ana outright, Bo inferred
    assert "2 interviews for · 1 against · 1 both ways · 2 contradictions" in page
    one = client.get(f"/w/{ws['slug']}/evidence/{checks(client, ws)[0]['id']}").text
    assert "Quotes that contradict each other" in one and "Same participant" in one
    assert "2 more flags were left out" in one


def test_fake_provider_end_to_end(client, use):
    ws, p, t = study(client)
    add_interview(client, p["id"], "Fay call", "The price is not a problem for us.", "Fay")
    use(FakeProvider())
    r = run(client, ws, claim="The price is too high", follow_redirects=True)
    assert r.status_code == 200 and "Where the interviews stand" in r.text
    res = checks(client, ws)[0]["result"]
    assert all(e["verified"] for e in res["evidence"]) and res["evidence"]
    assert len(res["contradictions"]) == 1


def test_model_text_is_escaped(client, use):
    ws, p, _ = study(client)
    use(Recorder(answer={"summary": "<script>alert(1)</script>", "evidence": [], "limitations": ["<b>x</b>"],
                         "contradictions": [{"first": {"source_id": "H1", "quote": "x"},
                                             "second": {"source_id": "H1", "quote": "y"}, "explanation": "<i>"}]}))
    page = run(client, ws, follow_redirects=True).text
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page and "<b>x</b>" not in page


def test_claims_are_checked(client, use):
    ws, p, _ = study(client)
    rec = use(Recorder(answer=GOOD))
    r = run(client, ws, claim="   ", follow_redirects=True)
    assert "Write the claim to check" in r.text and not rec.prompts
    r = client.post(f"/api/v1/workspaces/{ws['id']}/ai/evidence", json={"claim": ""})
    assert r.status_code == 422
    r = client.post(f"/api/v1/workspaces/{ws['id']}/ai/evidence",
                    json={"claim": CLAIM, "project_ids": [str(uuid.uuid4())]})
    assert r.status_code == 404
    empty = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Empty"}).json()
    r = run(client, ws, projects=[empty], follow_redirects=True)
    assert "no interviews or highlights yet" in r.text and not rec.prompts
    # one project only: just that one is read
    other = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Other study"}).json()
    add_interview(client, other["id"], "Zo call", "The price is what we expected.", "Zo")
    run(client, ws, projects=[other])
    assert "Pricing study" not in rec.prompts[-1] and "Zo call" in rec.prompts[-1]


def test_large_projects_say_what_was_not_read(client, use, monkeypatch):
    from app.config import get_settings
    ws, p = make_project(client, "Big")
    filler = "We talked about the weather and lunch. " * 60
    for i in range(4):
        add_interview(client, p["id"], f"B{i}", filler + ("The invoices are slow." if i == 2 else ""), f"P{i}")
    monkeypatch.setattr(get_settings(), "ai_max_input_chars", 6000 + 3000)
    use(Recorder(answer={"summary": "", "evidence": [
        {"source_id": "P1", "quote": "The invoices are slow.", "stance": "supports", "basis": "explicit",
         "why": ""}], "contradictions": [], "limitations": []}))
    res = client.post(f"/api/v1/workspaces/{ws['id']}/ai/evidence",
                      json={"claim": "Invoices are slow"}).json()["result"]
    assert res["scope"]["interviews_sent"] == 1 and res["scope"]["interviews_total"] == 4
    assert res["interviews"]["for_explicit"]["interviews"] == 1
    assert res["interviews"]["not_read"]["interviews"] == 3 and res["interviews"]["not_discussed"]["interviews"] == 0
    page = client.get(f"/w/{ws['slug']}/evidence/{checks(client, ws)[0]['id']}").text
    assert "too large to read in full" in page and "1 of 4 interviews" in page


# --- decision notes ------------------------------------------------------------------------------

def _decision(client, pid, title="Lower the Starter price", question="Do small teams find it too expensive?"):
    r = client.post(f"/p/{pid}/decisions", data={"title": title}, follow_redirects=False)
    did = re.search(r"/d/([0-9a-f-]{36})", r.headers["location"]).group(1)
    client.post(f"/p/{pid}/d/{did}/edit", data={"title": title, "question": question})
    return did


def test_weigh_a_decision_note(client, use):
    ws, p, t = study(client)
    other = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Other study"}).json()
    add_interview(client, other["id"], "Zo call", "The price is what we expected.", "Zo")
    did = _decision(client, p["id"])
    hid = client.get(f"/api/v1/projects/{p['id']}/highlights").json()[0]["id"]
    rec = use(Recorder(answer=GOOD))
    page = client.get(f"/p/{p['id']}/d/{did}").text
    assert "Weigh the evidence with AI" in page and 'name="decision"' in page

    r = client.post(f"/w/{ws['slug']}/evidence", data={"decision": did, "back": "decision"}, follow_redirects=False)
    assert r.status_code == 303, r.text
    # the note's title and question are the claim; only the note's own project is read
    assert "CLAIM: Lower the Starter price Research question: Do small teams find it too expensive?" in rec.prompts[-1]
    assert "Zo call" not in rec.prompts[-1]
    saved = checks(client, ws, decision_id=did)
    assert len(saved) == 1 and saved[0]["decision_id"] == did and saved[0]["project_ids"] == [p["id"]]

    one = client.get(r.headers["location"]).text
    assert "Checked from the decision note" in one
    assert f'action="/p/{p["id"]}/d/{did}/evidence"' in one and "Add to the decision as evidence for" in one
    # adding it there, then the check says where it is; a different stance is pointed out
    client.post(f"/p/{p['id']}/d/{did}/evidence", data={"h": [hid], "stance": "contradicts"})
    one = client.get(r.headers["location"]).text
    assert "The decision note lists this as evidence against; this check reads it as evidence for" in one
    assert "Check of " in client.get(f"/p/{p['id']}/d/{did}").text

    # deleting the note keeps the checks, under their claim
    client.post(f"/p/{p['id']}/d/{did}/delete")
    left = checks(client, ws)
    assert len(left) == 1 and left[0]["decision_id"] is None
    assert "decision note that was deleted" in client.get(f"/w/{ws['slug']}/evidence/{left[0]['id']}").text


def test_decision_evidence_goes_first(client, use, monkeypatch):
    from app.config import get_settings
    ws, p, t = study(client)
    body = "We mostly talked about onboarding and the docs."
    r = client.post(f"/api/v1/projects/{p['id']}/highlights",
                    json={"transcript_id": t["ed"]["id"], "start_offset": 0, "end_offset": len(body)})
    did = _decision(client, p["id"])
    client.post(f"/p/{p['id']}/d/{did}/evidence", data={"h": [r.json()["id"]], "stance": "contradicts"})
    rec = use(Recorder(answer=GOOD))
    # room for one highlight: without the note it would be Ana's, which matches the claim's words
    monkeypatch.setattr(get_settings(), "ai_max_input_chars", 6000 + 600)
    client.post(f"/w/{ws['slug']}/evidence", data={"decision": did})
    h1 = next(ln for ln in rec.prompts[-1].splitlines() if ln.startswith("[H1]"))
    assert "from: Ed call" in h1 and "[H2]" not in rec.prompts[-1]
    rec.prompts.clear()
    client.post(f"/w/{ws['slug']}/evidence", data={"claim": CLAIM})
    h1 = next(ln for ln in rec.prompts[-1].splitlines() if ln.startswith("[H1]"))
    assert "from: Ana call" in h1


def test_decision_from_another_workspace_or_hidden_project(client, new_client, use):
    ws, p, _ = study(client)
    did = _decision(client, p["id"])
    use(Recorder(answer=GOOD))
    ws2, _ = make_project(client, "Elsewhere")
    r = client.post(f"/api/v1/workspaces/{ws2['id']}/ai/evidence", json={"decision_id": did})
    assert r.status_code == 404
    client.post(f"/p/{p['id']}/private")
    ed = new_client()
    _join(ws["id"], ed.email, "editor")
    r = ed.post(f"/api/v1/workspaces/{ws['id']}/ai/evidence", json={"decision_id": did})
    assert r.status_code == 404


# --- who may run and read ------------------------------------------------------------------------

def test_roles_tokens_and_outsiders(client, new_client, use):
    ws, p, _ = study(client)
    use(Recorder(answer=GOOD))
    run(client, ws)
    cid = checks(client, ws)[0]["id"]
    vi = new_client()
    _join(ws["id"], vi.email, "viewer")
    assert "Viewers can read saved checks" in vi.get(f"/w/{ws['slug']}/evidence").text
    assert "Where the interviews stand" in vi.get(f"/w/{ws['slug']}/evidence/{cid}").text
    assert "Add to the decision" not in vi.get(f"/w/{ws['slug']}/evidence/{cid}").text
    assert vi.post(f"/w/{ws['slug']}/evidence", data={"claim": CLAIM}).status_code == 403
    assert vi.post(f"/api/v1/workspaces/{ws['id']}/ai/evidence", json={"claim": CLAIM}).status_code == 403
    tok = {"authorization": f"Bearer {api_token('owner@example.com')}"}
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as raw:
        assert raw.get(f"/api/v1/workspaces/{ws['id']}/ai/evidence/{cid}", headers=tok).status_code == 200
        assert raw.post(f"/api/v1/workspaces/{ws['id']}/ai/evidence", headers=tok,
                        json={"claim": CLAIM}).status_code == 403
    out = new_client()
    assert out.get(f"/w/{ws['slug']}/evidence").status_code == 404
    assert out.get(f"/w/{ws['slug']}/evidence/{cid}").status_code == 404
    assert out.get(f"/api/v1/workspaces/{ws['id']}/ai/evidence/{cid}").status_code == 404
    assert client.get(f"/w/{ws['slug']}/evidence/{uuid.uuid4()}").status_code == 404


def test_private_projects_stay_private(client, new_client, use):
    ws, p, _ = study(client)
    secret = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Secret study"}).json()
    add_interview(client, secret["id"], "Hidden call", f"The price of {SECRET_WORD} is too high.", "Zed")
    client.post(f"/p/{secret['id']}/private")
    ed = new_client()
    _join(ws["id"], ed.email, "editor")
    rec = use(Recorder(answer=GOOD))
    assert "Secret study" not in ed.get(f"/w/{ws['slug']}/evidence").text
    run(ed, ws)
    assert SECRET_WORD not in rec.prompts[-1] and "Secret study" not in rec.prompts[-1]
    r = ed.post(f"/api/v1/workspaces/{ws['id']}/ai/evidence", json={"claim": CLAIM, "project_ids": [secret["id"]]})
    assert r.status_code == 404
    # the owner's check reads it and is hidden from the editor
    run(client, ws)
    assert SECRET_WORD in rec.prompts[-1]
    mine = checks(client, ws)[0]
    assert secret["id"] in mine["project_ids"]
    assert mine["id"] not in {c["id"] for c in checks(ed, ws)}
    assert ed.get(f"/w/{ws['slug']}/evidence/{mine['id']}").status_code == 404
    assert ed.get(f"/api/v1/workspaces/{ws['id']}/ai/evidence/{mine['id']}").status_code == 404


def test_deleting_a_project_deletes_its_checks(client, use):
    ws, p, _ = study(client)
    use(Recorder(answer=GOOD))
    run(client, ws)
    assert client.delete(f"/api/v1/projects/{p['id']}").status_code == 204
    with SessionLocal() as db:
        assert db.scalar(select(EvidenceCheck).where(EvidenceCheck.workspace_id == uuid.UUID(ws["id"]))) is None


def test_export_link_and_demo(client, use):
    ws, p, _ = study(client)
    use(Recorder(answer=GOOD))
    run(client, ws)
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/w/{ws['slug']}/export").content))
    data = json.loads(z.read("workspace.json"))
    assert [x["claim"] for x in data["evidence_checks"]] == [CLAIM]
    assert f'href="/w/{ws["slug"]}/evidence"' in client.get(f"/p/{p['id']}").text
    assert demo_mode.blocked("POST", "/w/acme/evidence") and not demo_mode.blocked("GET", "/w/acme/evidence")
    assert demo_mode.blocked("POST", "/api/v1/workspaces/x/ai/evidence")


# --- plans (hosted) ------------------------------------------------------------------------------

def test_starter_refuses_team_allows(client, hosted, use):  # noqa: F811
    use(Recorder(answer=GOOD))
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="starter")
    p = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "One"}).json()
    add_interview(client, p["id"], "One call", "The price is fine.", "One")
    r = client.post(f"/api/v1/workspaces/{ws['id']}/ai/evidence", json={"claim": "price"})
    assert r.status_code == 402 and r.json()["feature"] == "evidence_ai"
    page = client.get(f"/w/{ws['slug']}/evidence").text
    assert "Evidence checks come with the" in page and f'action="/w/{ws["slug"]}/evidence"' not in page
    did = _decision(client, p["id"])
    assert "Evidence checks come with the" in client.get(f"/p/{p['id']}/d/{did}").text
    end_plan(client, ws["id"], sid, "starter")

    ws2 = new_ws(client)
    sid = put_on_plan(client, ws2["id"], plan="team")
    p = client.post(f"/api/v1/workspaces/{ws2['id']}/projects", json={"name": "Two"}).json()
    add_interview(client, p["id"], "Two call", "The price is fine.", "Two")
    r = client.post(f"/api/v1/workspaces/{ws2['id']}/ai/evidence", json={"claim": "price"})
    assert r.status_code == 200, r.text
    end_plan(client, ws2["id"], sid, "team")
