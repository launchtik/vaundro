"""AI on OpenAI-compatible servers (Ollama, vLLM, LM Studio, OpenAI …) and Azure OpenAI.

Most tests run a small fake chat-completions server on 127.0.0.1 in a thread, so requests go
over real HTTP exactly as they would to Ollama. Its answers come from FakeProvider, so the
whole analysis (themes, summaries, Q&A, quote checking) runs end to end. Nothing here calls a
real AI service.
"""
import json
import logging
import socket
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import httpx2
import pytest
from pydantic import SecretStr

from app.ai import endpoints, openai_compat, providers
from app.ai.openai_compat import AzureOpenAIProvider, OpenAICompatProvider, check_schema, extract_json
from app.ai.providers import AIError, FakeProvider
from app.config import get_settings
from app.db import SessionLocal
from tests.helpers import load_sample_set, make_project

KEY = "sk-local-test-0123456789-SECRETTAIL"
SERVER_KEY = "sk-server-wide-9876543210-SERVERTAIL"
SCHEMA = {"type": "object", "properties": {"themes": {"type": "array", "items": {
    "type": "object", "properties": {"name": {"type": "string"}, "highlight_ids": {"type": "array", "items": {"type": "string"}}},
    "required": ["name", "highlight_ids"], "additionalProperties": False}}}, "required": ["themes"], "additionalProperties": False}


# --- a fake OpenAI-compatible server ---------------------------------------------

class FakeServer:
    """Answers POST …/chat/completions like an OpenAI-compatible server, using FakeProvider for the content.

    accepts: which kinds of structured output it takes ("json_schema", "json_object", "prompt");
    anything else gets a 400, as llama.cpp, LM Studio and older Ollama do.
    """

    def __init__(self):
        self.requests: list[dict] = []
        self.accepts = {"json_schema", "json_object", "prompt"}
        self.wrap = lambda text: text          # e.g. add <think> tags or code fences
        self.transform = lambda data: data     # e.g. mix up passage ids, invent quotes
        self.reply = None                      # (status, json) to answer every request with
        self.azure = False
        srv = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                srv.requests.append({"path": self.path, "headers": dict(self.headers.items()), "body": body})
                status, data = srv.answer(self.path, body)
                raw = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        self.root = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def answer(self, path, body):
        if self.reply:
            return self.reply
        if not path.split("?")[0].endswith("/chat/completions"):
            return 404, {"error": {"message": "not found"}}
        fmt = (body.get("response_format") or {}).get("type", "prompt")
        if fmt not in self.accepts:
            return 400, {"error": {"message": f"response_format {fmt} is not supported"}}
        system, prompt = body["messages"][0]["content"], body["messages"][1]["content"]
        data = FakeProvider().generate_json(system=system, prompt=prompt, schema={})
        content = self.wrap(json.dumps(self.transform(data)))
        return 200, {"id": "chatcmpl-1", "object": "chat.completion", "model": body["model"],
                     "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                                  "finish_reason": "stop"}]}

    def close(self):
        self.httpd.shutdown()


@pytest.fixture
def server():
    openai_compat.forget_learned()
    s = FakeServer()
    yield s
    s.close()
    openai_compat.forget_learned()


@pytest.fixture
def settings(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "secret_key", SecretStr("test-secret"))
    monkeypatch.setattr(s, "ai_provider", "anthropic")
    monkeypatch.setattr(s, "ai_api_key", None)
    monkeypatch.setattr(s, "ai_base_url", None)
    monkeypatch.setattr(s, "ai_api_version", None)
    monkeypatch.setattr(s, "ai_model", None)
    monkeypatch.setattr(s, "hosted", False)
    monkeypatch.setattr(s, "ai_allow_private_urls", None)
    for var in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "AZURE_OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    providers.set_provider_override(None)
    return s


def _provider(db_ws_id):
    with SessionLocal() as db:
        return providers.get_provider(db, uuid.UUID(db_ws_id))


# --- request shape and fallbacks ---------------------------------------------------

def test_request_shape_with_and_without_key(server):
    p = OpenAICompatProvider(base_url=server.url, model="llama3.1:8b", api_key=KEY)
    assert p.generate_json(system="sys", prompt="TASK: themes\n<highlights>\n</highlights>", schema=SCHEMA) == {"themes": []}
    r = server.requests[-1]
    assert r["path"] == "/v1/chat/completions"
    assert r["headers"]["authorization"] == f"Bearer {KEY}"
    b = r["body"]
    assert b["model"] == "llama3.1:8b" and b["stream"] is False and b["max_tokens"] == 16000
    assert b["response_format"] == {"type": "json_schema",
                                    "json_schema": {"name": "vaundro_result", "strict": True, "schema": SCHEMA}}
    assert b["messages"][0]["role"] == "system" and b["messages"][0]["content"].startswith("sys")
    assert json.dumps(SCHEMA, separators=(",", ":")) in b["messages"][0]["content"]  # for servers that ignore response_format
    assert b["messages"][1] == {"role": "user", "content": "TASK: themes\n<highlights>\n</highlights>"}
    assert KEY not in repr(p)

    OpenAICompatProvider(base_url=server.url, model="m").generate_json(system="s", prompt="TASK: themes", schema=SCHEMA)
    assert "authorization" not in {k.lower() for k in server.requests[-1]["headers"]}  # local server: no key sent


@pytest.mark.parametrize("accepts,expect", [({"json_object", "prompt"}, "json_object"), ({"prompt"}, None)])
def test_steps_down_to_what_the_server_supports_and_remembers(server, accepts, expect):
    server.accepts = accepts
    p = OpenAICompatProvider(base_url=server.url, model="m")
    assert p.generate_json(system="s", prompt="TASK: themes", schema=SCHEMA) == {"themes": []}
    assert (server.requests[-1]["body"].get("response_format") or {}).get("type") == expect
    tried = len(server.requests)
    p.generate_json(system="s", prompt="TASK: themes", schema=SCHEMA)
    assert len(server.requests) == tried + 1  # the step that worked is remembered


def test_switches_to_max_completion_tokens_when_asked(server):
    def answer(path, body):
        if "max_tokens" in body:
            return 400, {"error": {"message": "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead."}}
        return 200, {"choices": [{"message": {"content": '{"themes": []}'}, "finish_reason": "stop"}]}
    server.answer = answer
    p = OpenAICompatProvider(base_url=server.url, model="gpt-x")
    assert p.generate_json(system="s", prompt="p", schema=SCHEMA) == {"themes": []}
    last = server.requests[-1]["body"]
    assert last["max_completion_tokens"] == 16000 and "max_tokens" not in last
    assert last["response_format"]["type"] == "json_schema"  # the token switch didn't cost the schema


# --- reading answers from weaker models ----------------------------------------------

def test_reads_answers_wrapped_in_reasoning_and_fences():
    assert extract_json('<think>Let me see {"no": 1}</think>\n```json\n{"themes": []}\n```') == {"themes": []}
    assert extract_json('Sure! Here it is: {"themes": []} Hope that helps.') == {"themes": []}
    assert extract_json("<think>still thinking when the tokens ran out") is None
    assert extract_json("I can't find any themes.") is None
    assert extract_json("[1, 2]") is None


def test_schema_check_catches_wrong_shapes():
    assert check_schema({"themes": []}, SCHEMA) == []
    assert check_schema({"themes": [], "extra": 1}, SCHEMA) == []  # extra keys are harmless
    assert check_schema({}, SCHEMA) == ["answer is missing 'themes'"]
    assert check_schema({"themes": "Mobile"}, SCHEMA) == ["answer.themes should be an array"]
    assert check_schema({"themes": [{"name": "A", "highlight_ids": [1]}]}, SCHEMA) == [
        "answer.themes[0].highlight_ids[0] should be a string"]


@pytest.mark.parametrize("content,finish,expect", [
    ("I think the main themes are onboarding and pricing.", "stop", "didn't answer in json"),
    ('{"topics": ["onboarding"]}', "stop", "wrong format"),
    ('{"themes": [', "length", "cut off"),
    ("", "content_filter", "declined"),
    ("", "stop", "no answer"),
])
def test_bad_answers_fail_clearly(server, content, finish, expect):
    server.reply = (200, {"choices": [{"message": {"content": content}, "finish_reason": finish}]})
    with pytest.raises(AIError) as e:
        OpenAICompatProvider(base_url=server.url, model="tiny").generate_json(system="s", prompt="p", schema=SCHEMA)
    assert expect in e.value.message.lower()


@pytest.mark.parametrize("status,expect", [(401, "rejected the api key"), (403, "cannot use"),
                                           (404, "didn't find the model"), (429, "rate limiting"),
                                           (500, "returned an error (500)"), (302, "redirect")])
def test_errors_are_friendly_and_never_show_the_key(server, status, expect, caplog):
    caplog.set_level(logging.DEBUG)
    server.reply = (status, {"error": {"message": f"bad key {KEY}"}})
    with pytest.raises(AIError) as e:
        OpenAICompatProvider(base_url=server.url, model="m", api_key=KEY).generate_json(system="s", prompt="p", schema=SCHEMA)
    assert expect in e.value.message.lower()
    assert KEY not in e.value.message and KEY not in caplog.text


def test_server_not_running():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]  # closed again: nothing listens there
    with pytest.raises(AIError) as e:
        OpenAICompatProvider(base_url=f"http://127.0.0.1:{port}/v1", model="m").generate_json(
            system="s", prompt="p", schema=SCHEMA)
    assert "could not reach the ai server at 127.0.0.1" in e.value.message.lower()


def test_no_model_chosen():
    with pytest.raises(AIError) as e:
        OpenAICompatProvider(base_url="http://localhost:11434/v1", model="").generate_json(system="s", prompt="p", schema=SCHEMA)
    assert "choose a model" in e.value.message.lower()


# --- Azure OpenAI ------------------------------------------------------------------

def test_azure_v1_api(server):
    p = AzureOpenAIProvider(base_url=server.root, model="my-gpt4o-deployment", api_key=KEY)
    assert p.generate_json(system="s", prompt="TASK: themes", schema=SCHEMA) == {"themes": []}
    r = server.requests[-1]
    assert r["path"] == "/openai/v1/chat/completions"
    headers = {k.lower(): v for k, v in r["headers"].items()}
    assert headers["api-key"] == KEY and "authorization" not in headers
    assert r["body"]["model"] == "my-gpt4o-deployment"


def test_azure_deployment_url_with_api_version(server):
    p = AzureOpenAIProvider(base_url=server.root, model="team gpt", api_key=KEY, api_version="2024-10-21")
    p.generate_json(system="s", prompt="TASK: themes", schema=SCHEMA)
    assert server.requests[-1]["path"] == "/openai/deployments/team%20gpt/chat/completions?api-version=2024-10-21"


def test_azure_needs_a_key_and_explains_a_wrong_deployment(server):
    with pytest.raises(AIError) as e:
        AzureOpenAIProvider(base_url=server.root, model="d").generate_json(system="s", prompt="p", schema=SCHEMA)
    assert "needs an api key" in e.value.message.lower()
    server.reply = (404, {"error": {"code": "DeploymentNotFound", "message": "The API deployment does not exist."}})
    with pytest.raises(AIError) as e:
        AzureOpenAIProvider(base_url=server.root, model="gpt-4o", api_key=KEY).generate_json(system="s", prompt="p", schema=SCHEMA)
    assert "deployment name" in e.value.message and "2024-10-21" in e.value.message


@pytest.mark.parametrize("typed,version,expect", [
    ("https://acme.openai.azure.com/", None, ("https://acme.openai.azure.com", None, None)),
    ("https://acme.openai.azure.com/openai/deployments/gpt-4o/chat/completions?api-version=2024-10-21", None,
     ("https://acme.openai.azure.com", "gpt-4o", "2024-10-21")),
    ("https://acme.cognitiveservices.azure.com/openai/v1/", None, ("https://acme.cognitiveservices.azure.com", None, None)),
    ("https://gateway.example.com/research/openai/deployments/d1", "2025-04-01-preview",
     ("https://gateway.example.com/research", "d1", "2025-04-01-preview")),
])
def test_azure_endpoint_parsing(typed, version, expect):
    assert endpoints.normalize_azure(typed, version) == expect


def test_azure_rejects_odd_api_versions():
    with pytest.raises(AIError):
        endpoints.normalize_azure("https://acme.openai.azure.com", "2024-10-21&x=1")


# --- base URLs and the private-network guard -----------------------------------------

@pytest.mark.parametrize("typed,expect", [
    ("http://localhost:11434/v1/", "http://localhost:11434/v1"),
    ("http://localhost:11434/v1/chat/completions", "http://localhost:11434/v1"),
    (" https://api.openai.com/v1 ", "https://api.openai.com/v1"),
    ("http://ollama:11434/v1", "http://ollama:11434/v1"),
])
def test_base_url_normalized(typed, expect):
    assert endpoints.normalize(typed) == expect


@pytest.mark.parametrize("typed", ["", "localhost:11434", "ftp://x/v1", "http://user:pw@host/v1", "http://h/v1?a=1",
                                   "http://h:99999/v1", "file:///etc/passwd"])
def test_bad_base_urls_refused(typed):
    with pytest.raises(AIError):
        endpoints.normalize(typed)


@pytest.mark.parametrize("url", ["http://127.0.0.1:11434/v1", "http://localhost/v1", "http://10.0.0.5/v1",
                                 "http://192.168.1.20:8000/v1", "http://169.254.169.254/latest", "http://[::1]:8080/v1",
                                 "http://[::ffff:10.0.0.1]/v1", "http://100.64.0.1/v1"])
def test_hosted_server_refuses_private_addresses(settings, monkeypatch, url):
    monkeypatch.setattr(settings, "hosted", True)
    with pytest.raises(AIError) as e:
        endpoints.check_reachable_from_here(url)
    assert "private or local address" in e.value.message
    monkeypatch.setattr(settings, "ai_allow_private_urls", True)  # the operator can allow it
    endpoints.check_reachable_from_here(url)


def test_self_hosted_allows_local_servers_and_can_refuse_them(settings, monkeypatch):
    endpoints.check_reachable_from_here("http://127.0.0.1:11434/v1")
    monkeypatch.setattr(settings, "ai_allow_private_urls", False)
    with pytest.raises(AIError):
        endpoints.check_reachable_from_here("http://127.0.0.1:11434/v1")
    endpoints.check_reachable_from_here("http://8.8.8.8/v1")  # a public address is fine


def test_request_time_check_blocks_private_address_on_hosted(settings, monkeypatch, server):
    monkeypatch.setattr(settings, "hosted", True)
    p = OpenAICompatProvider(base_url=server.url, model="m", check_url=True)
    with pytest.raises(AIError):
        p.generate_json(system="s", prompt="p", schema=SCHEMA)
    assert server.requests == []  # nothing was sent


def test_request_goes_to_the_address_that_was_checked(settings, monkeypatch, server):
    # the name is looked up once: a second look-up could answer with a private address (DNS rebinding)
    looked_up = []

    def checked(url):
        looked_up.append(url)
        return "127.0.0.1"  # as if the name had resolved to this public address
    monkeypatch.setattr(endpoints, "check_reachable_from_here", checked)
    port = server.url.split(":")[2].split("/")[0]
    p = OpenAICompatProvider(base_url=f"http://ai.example.invalid:{port}/v1", model="m", check_url=True)
    assert p.generate_json(system="s", prompt="TASK: themes", schema=SCHEMA) == {"themes": []}
    assert len(looked_up) == 1  # the name never resolves: only the checked address could have been reached
    assert {k.lower(): v for k, v in server.requests[-1]["headers"].items()}["host"] == f"ai.example.invalid:{port}"


# --- workspace settings and keys -------------------------------------------------------

def test_workspace_local_server_without_key(client, settings, server):
    ws, _ = make_project(client)
    url = f"/api/v1/workspaces/{ws['id']}/ai-settings"
    r = client.put(url, json={"provider": "openai", "base_url": server.url + "/", "model": "qwen3:8b"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["provider"] == "openai" and out["base_url"] == server.url and out["model"] == "qwen3:8b"
    assert out["source"] == "workspace" and out["has_key"] is False
    p = _provider(ws["id"])
    assert isinstance(p, OpenAICompatProvider) and p.api_key is None and p.check_url


def test_server_key_never_goes_to_a_workspace_server(client, settings, monkeypatch, server):
    monkeypatch.setattr(settings, "ai_api_key", SecretStr(SERVER_KEY))
    monkeypatch.setenv("OPENAI_API_KEY", SERVER_KEY)
    ws, proj = make_project(client)
    client.put(f"/api/v1/workspaces/{ws['id']}/ai-settings",
               json={"provider": "openai", "base_url": server.url, "model": "m"})
    p = _provider(ws["id"])
    assert p.api_key is None
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts",
                    json={"title": "Call", "body": "Ana: Setup took me an hour.\nBo: Why?"})
    assert t.status_code == 201, t.text
    r = client.post(f"/api/v1/projects/{proj['id']}/ai/ask", json={"question": "anything about setup?"})
    assert r.status_code == 200, r.text
    assert server.requests and all(SERVER_KEY not in json.dumps(r["headers"]) for r in server.requests)


def test_changing_server_drops_the_saved_key(client, settings, server, caplog):
    caplog.set_level(logging.DEBUG)
    ws, _ = make_project(client)
    url = f"/api/v1/workspaces/{ws['id']}/ai-settings"
    r = client.put(url, json={"provider": "openai", "base_url": server.url, "model": "m", "api_key": KEY})
    assert r.json()["has_key"] and r.json()["key_hint"] == "…TAIL" and r.json()["notice"] is None
    assert KEY not in r.text

    # Same server, new model: the key stays.
    r = client.put(url, json={"provider": "openai", "base_url": server.url, "model": "m2"})
    assert r.json()["has_key"] and r.json()["notice"] is None

    # Another server, no key given: the key is removed, and the answer says so.
    r = client.put(url, json={"provider": "openai", "base_url": "http://elsewhere.example:8000/v1", "model": "m2"})
    assert r.json()["has_key"] is False and "removed" in r.json()["notice"]
    assert _provider(ws["id"]).api_key is None

    # Switching to Anthropic without a key doesn't carry a key over either.
    client.put(url, json={"provider": "openai", "base_url": server.url, "model": "m", "api_key": KEY})
    r = client.put(url, json={"provider": "anthropic"})
    assert r.json()["has_key"] is False and r.json()["source"] == "none" and "removed" in r.json()["notice"]
    assert KEY not in caplog.text

    audit = client.get(f"/api/v1/workspaces/{ws['id']}/audit").json()
    text = json.dumps(audit)
    assert KEY not in text and "elsewhere.example:8000" in text


@pytest.mark.parametrize("body,expect", [
    ({"provider": "openai", "model": "m"}, "base url"),
    ({"provider": "openai", "base_url": "http://localhost:11434/v1"}, "model name"),
    ({"provider": "azure", "base_url": "https://acme.openai.azure.com", "model": "d"}, "needs an api key"),
    ({"provider": "azure", "base_url": "https://acme.openai.azure.com", "api_key": KEY}, "deployment name"),
    ({"provider": "bedrock", "model": "m"}, "unsupported provider"),
])
def test_settings_that_cannot_work_are_refused(client, settings, body, expect):
    ws, _ = make_project(client)
    r = client.put(f"/api/v1/workspaces/{ws['id']}/ai-settings", json=body)
    assert r.status_code == 422 and expect in r.json()["detail"].lower()


def test_azure_settings_from_a_pasted_url(client, settings):
    ws, _ = make_project(client)
    r = client.put(f"/api/v1/workspaces/{ws['id']}/ai-settings", json={
        "provider": "azure", "api_key": KEY,
        "base_url": "https://acme.openai.azure.com/openai/deployments/gpt-4o-research/chat/completions?api-version=2024-10-21"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["base_url"], out["model"], out["api_version"]) == ("https://acme.openai.azure.com", "gpt-4o-research", "2024-10-21")
    p = _provider(ws["id"])
    assert isinstance(p, AzureOpenAIProvider) and p.api_key == KEY and p.api_version == "2024-10-21"


def test_hosted_workspace_cannot_save_a_private_server(client, settings, monkeypatch):
    monkeypatch.setattr(settings, "hosted", True)
    ws, _ = make_project(client)
    r = client.put(f"/api/v1/workspaces/{ws['id']}/ai-settings",
                   json={"provider": "openai", "base_url": "http://127.0.0.1:11434/v1", "model": "m"})
    assert r.status_code == 400 and "private or local" in r.json()["detail"]


def test_server_wide_local_ai(client, settings, monkeypatch, server):
    """AI_PROVIDER=openai + AI_BASE_URL on the server, no key: every workspace without its own settings uses it."""
    monkeypatch.setattr(settings, "ai_provider", "openai")
    monkeypatch.setattr(settings, "ai_base_url", server.url)
    monkeypatch.setattr(settings, "ai_model", "llama3.1:8b")
    monkeypatch.setattr(settings, "hosted", True)  # the server's own URL is the operator's choice: never checked
    ws, proj = make_project(client)
    out = client.get(f"/api/v1/workspaces/{ws['id']}/ai-settings").json()
    assert out["source"] == "server" and out["provider"] == "openai" and out["base_url"] is None  # not shown to members
    p = _provider(ws["id"])
    assert isinstance(p, OpenAICompatProvider) and not p.check_url and p.model == "llama3.1:8b"


def test_server_wide_azure(settings, monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "azure")
    monkeypatch.setattr(settings, "ai_base_url", "https://acme.openai.azure.com")
    monkeypatch.setattr(settings, "ai_model", "gpt-4o")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", SERVER_KEY)
    with SessionLocal() as db:
        p = providers.get_provider(db, uuid.uuid4())
    assert isinstance(p, AzureOpenAIProvider) and p.api_key == SERVER_KEY and p.model == "gpt-4o"


# --- the whole analysis through a local server ------------------------------------------

@pytest.fixture(scope="module")
def sample(client):
    return load_sample_set(client, "Local AI sample")


def _use_server(client, ws, server):
    r = client.put(f"/api/v1/workspaces/{ws['id']}/ai-settings",
                   json={"provider": "openai", "base_url": server.url, "model": "llama3.1:8b"})
    assert r.status_code == 200, r.text


def test_analysis_end_to_end_on_a_local_server(client, settings, sample, server):
    ws, proj = sample
    _use_server(client, ws, server)
    server.wrap = lambda text: "<think>Reading the interviews.</think>\n```json\n" + text + "\n```"

    r = client.post(f"/api/v1/projects/{proj['id']}/ai/themes")
    assert r.status_code == 200, r.text
    assert r.json()["provider"] == "openai" and r.json()["model"] == "llama3.1:8b"
    assert r.json()["result"]["themes"] and "dropped_themes" not in r.json()["result"]

    tid = client.get(f"/api/v1/projects/{proj['id']}/transcripts").json()[0]["id"]
    r = client.post(f"/api/v1/projects/{proj['id']}/transcripts/{tid}/ai/summary")
    assert r.status_code == 200, r.text
    assert all(p["verified"] for p in r.json()["result"]["key_points"])

    r = client.post(f"/api/v1/projects/{proj['id']}/ai/ask", json={"question": "What do people say about invoices?"})
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert res["citations"] and all(c["verified"] for c in res["citations"]) and "unverified" not in res
    assert all(req["path"] == "/v1/chat/completions" for req in server.requests)

    page = client.get(f"/p/{proj['id']}/ai")
    assert "your AI server" in page.text and "llama3.1:8b" in page.text


def test_wrong_passage_ids_are_found_again(client, settings, sample, server):
    """Small models often cite the right words under the wrong [P…] id: the quote is still checked and found."""
    ws, proj = sample
    _use_server(client, ws, server)

    def shift_ids(data):
        for c in data.get("citations", []):
            c["passage_id"] = "P9999"
        return data
    server.transform = shift_ids
    res = client.post(f"/api/v1/projects/{proj['id']}/ai/ask",
                      json={"question": "What do people say about invoices?"}).json()["result"]
    assert res["citations"] and all(c["verified"] and c["transcript_id"] for c in res["citations"])


def test_invented_quotes_are_marked_and_dangling_markers_dropped(client, settings, sample, server):
    ws, proj = sample
    _use_server(client, ws, server)

    def invent(data):
        data["citations"][0]["quote"] = "Our whole team loves the new blockchain invoice feature."
        data["answer"] += " Also [7]."
        return data
    server.transform = invent
    r = client.post(f"/api/v1/projects/{proj['id']}/ai/ask", json={"question": "What do people say about invoices?"})
    res = r.json()["result"]
    assert res["citations"][0]["verified"] is False and res["citations"][0]["start_offset"] is None
    assert res["unverified"] == 1 and "[7]" not in res["answer"]
    page = client.get(f"/p/{proj['id']}/ai?r={r.json()['id']}")
    assert "were not found in the interviews" in page.text or "was not found in the interviews" in page.text


def test_themes_that_point_at_nothing_are_not_saved(client, settings, sample, server):
    ws, proj = sample
    _use_server(client, ws, server)
    before = len(client.get(f"/api/v1/projects/{proj['id']}/ai/results?kind=themes").json())

    server.transform = lambda data: {"themes": [{"name": "Made up", "description": "x", "highlight_ids": ["H999"]}]}
    r = client.post(f"/api/v1/projects/{proj['id']}/ai/themes")
    assert r.status_code == 502 and "didn't point to any" in r.json()["detail"]
    assert len(client.get(f"/api/v1/projects/{proj['id']}/ai/results?kind=themes").json()) == before

    def add_bogus(data):
        data["themes"].append({"name": "Made up", "description": "x", "highlight_ids": ["H999"]})
        return data
    server.transform = add_bogus
    r = client.post(f"/api/v1/projects/{proj['id']}/ai/themes")
    assert r.status_code == 200 and r.json()["result"]["dropped_themes"] == 1
    assert "Made up" not in [t["name"] for t in r.json()["result"]["themes"]]


def test_wrong_shape_from_a_small_model_saves_nothing(client, settings, sample, server):
    ws, proj = sample
    _use_server(client, ws, server)
    before = len(client.get(f"/api/v1/projects/{proj['id']}/ai/results").json())
    server.transform = lambda data: {"reply": "Invoices are mentioned a lot."}
    r = client.post(f"/api/v1/projects/{proj['id']}/ai/ask", json={"question": "What do people say about invoices?"})
    assert r.status_code == 502 and "wrong format" in r.json()["detail"]
    assert len(client.get(f"/api/v1/projects/{proj['id']}/ai/results").json()) == before


# --- the settings form ------------------------------------------------------------

def test_settings_form(client, settings, server):
    ws, _ = make_project(client)
    r = client.post(f"/w/{ws['slug']}/ai-settings", data={"provider": "openai", "base_url": server.url,
                                                          "model": "llama3.1:8b", "api_key": ""}, follow_redirects=True)
    assert "Saved AI settings" in r.text and f"Using the AI server at {server.url}" in r.text
    assert 'value="openai" selected' in r.text and "ai-settings.js" in r.text

    r = client.post(f"/w/{ws['slug']}/ai-settings", data={"provider": "openai", "base_url": "nonsense", "model": "m"},
                    follow_redirects=True)
    assert "must start with http" in r.text
    assert urlsplit(server.url).netloc in client.get(f"/w/{ws['slug']}/ai-settings").text  # the bad save changed nothing
