"""AI on any server that speaks the OpenAI chat completions API.

That covers Ollama, vLLM, LM Studio, llama.cpp's server, LocalAI, and hosted services such as
OpenAI itself. With a model on the team's own machine and transcription on the team's own
server, no interview text leaves their network.

Servers differ in how much of the API they support, so the request steps down when one is
refused: a strict JSON schema first, then plain JSON mode, then the schema in the prompt only.
The step that worked is remembered per server and model until the process restarts. Whatever
comes back is checked against the schema here; analysis.py then checks every quote against the
transcript. A small model that answers in the wrong shape gets a clear error, never a guessed
or patched-up answer.

Uses httpx2 (already installed with the anthropic SDK): no extra dependency.
"""
from __future__ import annotations

import json
import logging
import re
from urllib.parse import urlsplit
from dataclasses import dataclass, field

from app.ai import endpoints
from app.ai.keys import redact
from app.ai.providers import NO_CREDIT, AIError, no_credit

log = logging.getLogger("vaundro.ai")

_MODES = ("json_schema", "json_object", "prompt")
# (base_url, model) -> index into _MODES that the server accepted, and whether it wants
# max_completion_tokens instead of max_tokens (OpenAI's reasoning models do).
_learned: dict[tuple[str, str], tuple[int, bool]] = {}


def forget_learned() -> None:
    _learned.clear()


@dataclass(repr=False)
class OpenAICompatProvider:
    base_url: str
    model: str
    api_key: str | None = None
    timeout: float = 600
    check_url: bool = False  # True for a URL a workspace typed in (see endpoints.check_reachable_from_here)
    name: str = "openai"
    http_client: object | None = field(default=None, repr=False)  # tests inject a mock transport

    def __repr__(self) -> str:  # never print the key
        return f"OpenAICompatProvider(base_url={self.base_url!r}, model={self.model!r})"

    # --- request ---------------------------------------------------------------


    def _body(self, *, system: str, prompt: str, schema: dict, max_tokens: int, mode: str, completion_tokens: bool) -> dict:
        instructions = (system + "\n\nReply with one JSON object and nothing else: no prose, no code fences. "
                        "It must match this JSON Schema:\n" + json.dumps(schema, separators=(",", ":")))
        body = {"model": self.model,
                "messages": [{"role": "system", "content": instructions}, {"role": "user", "content": prompt}],
                "stream": False}
        body["max_completion_tokens" if completion_tokens else "max_tokens"] = max_tokens
        if mode == "json_schema":
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "vaundro_result", "strict": True, "schema": schema}}
        elif mode == "json_object":
            body["response_format"] = {"type": "json_object"}
        return body

    def _post(self, body: dict):
        import httpx2

        headers = {"content-type": "application/json", **self._auth_headers()}
        host = endpoints.host_of(self.base_url)
        url, extensions = self._url(), {}
        # a URL a workspace typed: checked before every request (the name could move), and the request goes to
        # the address that was checked, with the name kept for the Host header and the certificate
        if self.check_url and (ip := endpoints.check_reachable_from_here(self.base_url)):
            extensions = {"sni_hostname": urlsplit(url).hostname}
            url, headers["host"] = endpoints.pinned(url, ip), host
        try:
            if self.http_client is not None:
                return self.http_client.post(url, json=body, headers=headers, extensions=extensions)
            # No redirects: a redirect could send the request (and key) somewhere the URL check never saw.
            with httpx2.Client(timeout=httpx2.Timeout(self.timeout, connect=15), follow_redirects=False) as client:
                return client.post(url, json=body, headers=headers, extensions=extensions)
        except httpx2.TimeoutException:
            raise AIError(f"The AI server at {host} took too long to answer. A local model may need a faster "
                          "machine, a smaller model, or a longer AI_TIMEOUT_SECONDS.", 504, help="ai-provider-down")
        except (httpx2.TransportError, httpx2.InvalidURL):
            raise AIError(f"Could not reach the AI server at {host}. Check the base URL and that the server is "
                          "running and reachable from Vaundro's server.", 502, help="ai-provider-down")

    def _url(self) -> str:
        return self.base_url + "/chat/completions"

    def _auth_headers(self) -> dict:
        return {"authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    def _not_found(self, host: str) -> str:
        return (f"The AI server at {host} didn't find the model {self.model!r} or the chat completions endpoint. "
                "Check the model name and that the base URL ends in /v1 (Ollama: http://localhost:11434/v1).")

    def _error_text(self, resp) -> str:
        try:
            data = resp.json()
            err = data.get("error") if isinstance(data, dict) else None
            msg = err.get("message") if isinstance(err, dict) else err if isinstance(err, str) else None
            msg = msg or (data.get("detail") or data.get("message") if isinstance(data, dict) else None)
        except ValueError:
            msg = None
        msg = str(msg or "")[:300]
        return redact(msg, self.api_key)

    @staticmethod
    def _error_code(resp) -> str:
        """OpenAI puts the reason in error.code / error.type ("insufficient_quota")."""
        try:
            err = resp.json().get("error")
            return " ".join(str(err.get(k) or "") for k in ("code", "type")) if isinstance(err, dict) else ""
        except (ValueError, AttributeError):
            return ""

    def _raise_for(self, resp) -> None:
        host = endpoints.host_of(self.base_url)
        detail = self._error_text(resp)
        code = resp.status_code
        if 300 <= code < 400:
            raise AIError(f"The AI server at {host} answered with a redirect, which Vaundro doesn't follow. "
                          "Use the final URL as the base URL.", 502, help="ai-provider-down")
        if code == 402 or (code in (400, 403, 429) and no_credit(detail + " " + self._error_code(resp))):
            raise AIError(NO_CREDIT + (f" The server said: {detail}" if detail else ""), 402, help="ai-no-credit")
        if code == 401:
            raise AIError("The AI server rejected the API key. Check it in the workspace's AI settings.", 400,
                          help="ai-bad-key")
        if code == 403:
            raise AIError(f"This API key cannot use {self.model}." + (f" The server said: {detail}" if detail else ""), 400,
                          help="ai-no-access")
        if code == 404:
            raise AIError(self._not_found(host) + (f" The server said: {detail}" if detail else ""), 400,
                          help="ai-model-not-found")
        if code == 429:
            raise AIError("The AI server is rate limiting this key. Try again in a minute.", 429, help="ai-rate-limit")
        if code in (400, 422):
            raise AIError("The AI server rejected the request." + (f" It said: {detail}" if detail else ""), 502,
                          help="ai-bad-request")
        log.warning("openai-compatible error %s from %s", code, host)
        raise AIError(f"The AI server at {host} returned an error ({code}). Try again later.", 502,
                      help="ai-provider-down")

    def generate_json(self, *, system: str, prompt: str, schema: dict, max_tokens: int = 16000) -> dict:
        self._check_ready()
        key = (self.base_url, self.model)
        mode_i, completion_tokens = _learned.get(key, (0, False))
        tried_token_switch = False
        while True:
            resp = self._post(self._body(system=system, prompt=prompt, schema=schema, max_tokens=max_tokens,
                                         mode=_MODES[mode_i], completion_tokens=completion_tokens))
            if resp.status_code in (400, 422):
                detail = self._error_text(resp).lower()
                if not tried_token_switch and "max_completion_tokens" in detail:
                    completion_tokens, tried_token_switch = not completion_tokens, True
                    continue
                if mode_i + 1 < len(_MODES):
                    # This server doesn't take that kind of structured output: try a simpler one.
                    log.info("AI server %s refused %s output; trying %s", endpoints.host_of(self.base_url),
                             _MODES[mode_i], _MODES[mode_i + 1])
                    mode_i += 1
                    continue
            if resp.status_code != 200:
                self._raise_for(resp)
            _learned[key] = (mode_i, completion_tokens)
            return self._read(resp, schema)

    def _check_ready(self) -> None:
        if not self.model:
            raise AIError("Choose a model for the AI server in the workspace's AI settings (or AI_MODEL).", 400,
                          help="ai-model-not-found")

    # --- response --------------------------------------------------------------

    def _read(self, resp, schema: dict) -> dict:
        try:
            data = resp.json()
            choice = data["choices"][0]
            message = choice.get("message") or {}
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise AIError("The AI server's reply was not a chat completion. Check that the base URL points at an "
                          "OpenAI-compatible API (it usually ends in /v1).", 502, help="ai-provider-down")
        finish = choice.get("finish_reason")
        if message.get("refusal") or finish == "content_filter":
            raise AIError("The model declined this request.", 422, help="ai-declined")
        if finish == "length":
            raise AIError("The answer was too long and got cut off. Try a narrower request, or a model with a "
                          "larger context window.", 502, help="ai-too-long")
        content = message.get("content")
        if isinstance(content, list):  # some servers return content parts
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        if not content or not str(content).strip():
            raise AIError("The AI server returned no answer.", 502, help="ai-bad-answer")
        result = extract_json(str(content))
        if result is None:
            raise AIError(f"The model {self.model!r} didn't answer in JSON. Smaller local models sometimes do this: "
                          "try again, or use a larger model.", 502, help="ai-bad-answer")
        problems = check_schema(result, schema)
        if problems:
            log.info("AI answer from %s did not match the schema: %s", self.model, "; ".join(problems[:5]))
            raise AIError(f"The model {self.model!r} answered in the wrong format ({problems[0]}), so nothing was "
                          "saved. Smaller local models sometimes do this: try again, or use a larger model.", 502,
                          help="ai-bad-answer")
        return result


@dataclass(repr=False)
class AzureOpenAIProvider(OpenAICompatProvider):
    """Azure OpenAI: `base_url` is the resource endpoint, `model` the deployment name.

    Without `api_version`, requests go to Azure's v1 API (/openai/v1/chat/completions, deployment
    name in the body). With it, to the older /openai/deployments/NAME/chat/completions?api-version=…
    The key goes in Azure's `api-key` header. Microsoft Entra ID sign-in is not supported.
    """
    api_version: str | None = None
    name: str = "azure"

    def __repr__(self) -> str:
        return f"AzureOpenAIProvider(base_url={self.base_url!r}, deployment={self.model!r}, api_version={self.api_version!r})"

    def _url(self) -> str:
        from urllib.parse import quote, urlencode
        if self.api_version:
            return (f"{self.base_url}/openai/deployments/{quote(self.model, safe='')}/chat/completions?"
                    + urlencode({"api-version": self.api_version}))
        return self.base_url + "/openai/v1/chat/completions"

    def _auth_headers(self) -> dict:
        return {"api-key": self.api_key} if self.api_key else {}

    def _not_found(self, host: str) -> str:
        return (f"Azure at {host} didn't find the deployment {self.model!r}. Use the deployment name from Azure AI "
                "Foundry (not the model name) and the resource endpoint, e.g. https://NAME.openai.azure.com."
                + ("" if self.api_version else " If your resource doesn't have the v1 API yet, set an API version "
                                                 "such as 2024-10-21."))

    def _check_ready(self) -> None:
        if not self.model:
            raise AIError("Enter the Azure deployment name in the workspace's AI settings (or AI_MODEL).", 400)
        if not self.api_key:
            raise AIError("Azure OpenAI needs an API key. Add it in the workspace's AI settings (or AI_API_KEY).", 400, help="ai-not-set-up")


_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_FENCE = re.compile(r"^```[a-zA-Z]*\s*\n?(.*?)\n?```\s*$", re.S)


def extract_json(text: str) -> dict | None:
    """The JSON object in a model's reply: reasoning in <think> tags and code fences are dropped."""
    text = _THINK.sub("", text).strip()
    if text.lower().startswith("<think>"):  # unclosed: the reasoning used up the answer
        return None
    m = _FENCE.match(text)
    if m:
        text = m.group(1).strip()
    try:
        value = json.loads(text)
    except ValueError:
        start = text.find("{")
        if start < 0:
            return None
        try:
            value, _ = json.JSONDecoder().raw_decode(text[start:])
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool}


def check_schema(value, schema: dict, path: str = "answer") -> list[str]:
    """Problems with `value` against the small part of JSON Schema that analysis.py uses.

    Extra keys are allowed (harmless, and some models add them); missing keys and wrong types are not.
    """
    problems: list[str] = []
    t = schema.get("type")
    if t in ("number", "integer"):
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and (t == "number" or float(value).is_integer())
    elif t in _TYPES:
        ok = isinstance(value, _TYPES[t])
    else:
        ok = True
    if not ok:
        return [f"{path} should be {'an' if t in ('object', 'array', 'integer') else 'a'} {t}"]
    if t == "object":
        props = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in value:
                problems.append(f"{path} is missing {name!r}")
        for name, sub in props.items():
            if name in value:
                problems += check_schema(value[name], sub, f"{path}.{name}")
    elif t == "array" and "items" in schema:
        for i, item in enumerate(value):
            problems += check_schema(item, schema["items"], f"{path}[{i}]")
    return problems
