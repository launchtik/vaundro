"""AI providers behind one small interface.

A provider turns (system prompt, user prompt, JSON schema) into a dict that
matches the schema. Analysis code (app/ai/analysis.py) never talks to a vendor
SDK directly: a new provider is one class with `generate_json`, registered in
`PROVIDERS` and built in `_build`.

Built in:
- `anthropic`: Claude through the official SDK, structured outputs, adaptive thinking.
- `openai`: any OpenAI-compatible chat completions server (Ollama, vLLM, LM Studio, OpenAI …),
  and `azure`: Azure OpenAI. Both in app/ai/openai_compat.py.
- `fake`: offline and deterministic, for tests and demos (AI_PROVIDER=fake). Never calls a network.
"""
from __future__ import annotations

import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, Protocol

from sqlalchemy.orm import Session

from app.ai.keys import KeyStoreError, decrypt_key, redact
from app.config import get_settings

log = logging.getLogger("vaundro.ai")

DEFAULT_ANTHROPIC_MODEL = "claude-opus-5-5"
# Models that accept the server-side refusal fallback ("fallbacks": "default").
_FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-opus-5", "claude-fable-5-1", "claude-fable-5-2"}


class AIError(Exception):
    """A failure to show the user as is. `status` is the HTTP status the API returns."""

    def __init__(self, message: str, status: int = 502, help: str | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        # Which help topic explains this error and how to fix it (app/help.py), shown next to the message.
        self.help = help


NO_CREDIT = ("The AI provider says this key's account has no credit left. Add credit or a payment method "
             "with the provider, or use another key.")
_NO_CREDIT_WORDS = ("credit balance", "insufficient_quota", "insufficient quota", "exceeded your current quota",
                    "insufficient credits", "insufficient balance", "billing", "payment required")


def no_credit(detail: str) -> bool:
    """The provider's error text says the account behind the key is out of credit (not a short rate limit)."""
    d = (detail or "").lower()
    return any(w in d for w in _NO_CREDIT_WORDS)


class AIProvider(Protocol):
    name: str
    model: str

    def generate_json(self, *, system: str, prompt: str, schema: dict, max_tokens: int = 16000) -> dict: ...


@dataclass(repr=False)
class AnthropicProvider:
    api_key: str
    model: str = DEFAULT_ANTHROPIC_MODEL
    effort: str = "medium"
    name: str = "anthropic"
    http_client: object | None = field(default=None, repr=False)  # tests inject a mock transport

    def __repr__(self) -> str:  # never print the key
        return f"AnthropicProvider(model={self.model!r}, effort={self.effort!r})"

    def _client(self):
        import anthropic
        return anthropic.Anthropic(api_key=self.api_key, max_retries=2, timeout=600, http_client=self.http_client)

    def generate_json(self, *, system: str, prompt: str, schema: dict, max_tokens: int = 16000) -> dict:
        import json

        import anthropic

        params = dict(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            thinking={"type": "adaptive"},
            output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": schema}},
        )
        if self.model in _FALLBACK_MODELS:
            # If the model declines, the API retries the same request on a fallback model.
            params.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        try:
            msg = self._client().beta.messages.create(**params)
        except anthropic.AuthenticationError:
            raise AIError("The API key was rejected. Check it in the workspace's AI settings.", 400, help="ai-bad-key")
        except anthropic.PermissionDeniedError:
            raise AIError(f"This API key cannot use {self.model}.", 400, help="ai-no-access")
        except anthropic.NotFoundError:
            raise AIError(f"Model {self.model!r} was not found. Check the model name in AI settings.", 400, help="ai-model-not-found")
        except anthropic.RateLimitError:
            raise AIError("The AI provider is rate limiting this key. Try again in a minute.", 429, help="ai-rate-limit")
        except anthropic.BadRequestError as e:
            if no_credit(str(e.message)):
                raise AIError(NO_CREDIT, 402, help="ai-no-credit")
            raise AIError("The AI provider rejected the request: " + redact(str(e.message), self.api_key), 502)
        except anthropic.APIStatusError as e:
            log.warning("anthropic error %s (request %s)", e.status_code, getattr(e, "request_id", None))
            raise AIError(f"The AI provider returned an error ({e.status_code}). Try again later.", 502,
                          help="ai-provider-down")
        except anthropic.APIConnectionError:
            raise AIError("Could not reach the AI provider. Check the server's internet connection.", 502,
                          help="ai-provider-down")

        if msg.stop_reason == "refusal":
            raise AIError("The model declined this request.", 422, help="ai-declined")
        if msg.stop_reason == "max_tokens":
            raise AIError("The answer was too long and got cut off. Try a narrower request.", 502, help="ai-too-long")
        # After a mid-output refusal fallback, content holds the declined model's partial
        # text, then a `fallback` block, then the fallback model's answer: read only the
        # blocks after the last `fallback` block.
        blocks = list(msg.content)
        last_fallback = max((i for i, b in enumerate(blocks) if b.type == "fallback"), default=-1)
        text = "".join(b.text for b in blocks[last_fallback + 1:] if b.type == "text") or None
        if text is None:
            raise AIError("The AI provider returned no answer.", 502, help="ai-bad-answer")
        try:
            result = json.loads(text)
        except ValueError:
            raise AIError("The AI provider returned malformed output.", 502, help="ai-bad-answer")
        # Structured output should guarantee the shape, but a fallback model's answer is checked like any other:
        # a wrong-shaped answer saves nothing (CLAUDE.md, "Weak models").
        from app.ai.openai_compat import check_schema  # imported here: openai_compat imports this module
        problems = check_schema(result, schema)
        if problems:
            log.info("AI answer from %s did not match the schema: %s", self.model, "; ".join(problems[:5]))
            raise AIError(f"The model {self.model!r} answered in the wrong format ({problems[0]}), so nothing was "
                          "saved. Try again.", 502, help="ai-bad-answer")
        return result


@dataclass
class FakeProvider:
    """Deterministic stand-in that reads the ids in the prompt and builds a schema-shaped answer.

    It understands the prompts in app/ai/analysis.py: highlight lines start with
    `[H1]`, passages with `[P1]`, and the task is named on the first prompt line.
    """
    model: str = "fake-1"
    name: str = "fake"

    def generate_json(self, *, system: str, prompt: str, schema: dict, max_tokens: int = 16000) -> dict:
        task = prompt.split("\n", 1)[0]
        if task.startswith("TASK: themes"):
            return self._themes(prompt)
        if task.startswith("TASK: summary"):
            return self._summary(prompt)
        if task.startswith("TASK: answer"):
            return self._answer(prompt)
        if task.startswith("TASK: cross-project answer"):
            return self._cross(prompt)
        if task.startswith("TASK: evidence check"):
            return self._evidence(prompt)
        if task.startswith("TASK: tag suggestions"):
            return self._tag_suggestions(prompt)
        raise AIError("fake provider: unknown task", 500)

    def _tag_suggestions(self, prompt: str) -> dict:
        """A tag fits a highlight or the first sentence of a passage that has a word starting like the tag's
        name ("Pricing" fits "price": the first four letters). Only word matching, so tests know what to expect."""
        tags = re.findall(r"^\[(T\d+)\] ([^:\n]+)", prompt, re.M)
        out = []
        for prefix in ("H", "P"):
            for sid, _, body in self._items(prompt, prefix):
                for sentence in re.split(r"(?<=[.!?])\s+", body):
                    words = re.findall(r"[a-z]+", sentence.lower())
                    hit = [tid for tid, name in tags
                           if any(w[:4] == n[:4] for w in words if len(w) >= 4
                                   for n in re.findall(r"[a-z]{4,}", name.lower()))]
                    if hit:
                        out.append({"source_id": sid, "quote": body if prefix == "H" else sentence.strip(),
                                    "tag_ids": hit, "why": "The words match the tag's name."})
                        break
        return {"suggestions": out}

    @staticmethod
    def _items(prompt: str, prefix: str) -> list[tuple[str, str, str]]:
        """(id, header, text) for each item block in the prompt."""
        out = []
        for m in re.finditer(rf"^\[({prefix}\d+)\]([^\n]*)\n(.*?)(?=^\[{prefix}\d+\]|^</|\Z)", prompt, re.M | re.S):
            out.append((m.group(1), m.group(2), m.group(3).strip()))
        return out

    def _themes(self, prompt: str) -> dict:
        groups: dict[str, list[str]] = {}
        for hid, header, _ in self._items(prompt, "H"):
            m = re.search(r"tags: ([^|]+)", header)
            first = m.group(1).split(",")[0].strip() if m else "Other"
            groups.setdefault(first, []).append(hid)
        return {"themes": [{"name": name, "description": f"{len(ids)} highlights tagged {name}.", "highlight_ids": ids}
                           for name, ids in sorted(groups.items(), key=lambda kv: -len(kv[1]))]}

    def _summary(self, prompt: str) -> dict:
        items = self._items(prompt, "P")
        guest = [i for i in items if "interviewer" not in i[1].lower()] or items
        points = [{"point": "Said: " + " ".join(text.split()[:8]), "passage_id": pid, "quote": " ".join(text.split()[:8])}
                  for pid, _, text in guest[:3]]
        return {"summary": f"Interview with {len(items)} passages.", "key_points": points}

    def _answer(self, prompt: str) -> dict:
        q = re.search(r"^QUESTION: (.*)$", prompt, re.M).group(1).lower()
        words = [w for w in re.findall(r"[a-z]{4,}", q) if w not in {"what", "which", "they", "their", "about", "does", "with"}]
        cites = []
        for pid, _, text in self._items(prompt, "P"):
            for sentence in re.split(r"(?<=[.!?])\s+", text):
                if any(w in sentence.lower() for w in words):
                    cites.append({"passage_id": pid, "quote": sentence.strip()})
                    break
            if len(cites) == 3:
                break
        if not cites:
            return {"answer": "The interviews do not say.", "citations": []}
        refs = " ".join(f"[{i + 1}]" for i in range(len(cites)))
        return {"answer": f"{len(cites)} interviews mention it {refs}.", "citations": cites}

    def _cross(self, prompt: str) -> dict:
        """Cites the first highlight and the first passage of each interview that share a word with the question."""
        q = re.search(r"^QUESTION: (.*)$", prompt, re.M).group(1).lower()
        words = [w for w in re.findall(r"[a-z]{4,}", q) if w not in {"what", "which", "they", "their", "about", "does",
                                                                       "with", "across", "projects", "keep", "coming"}]
        cites, seen = [], set()
        for prefix in ("H", "P"):
            for sid, header, body in self._items(prompt, prefix):
                for sentence in re.split(r"(?<=[.!?])\s+", body):
                    if any(w in sentence.lower() for w in words) and sentence.strip() not in seen:
                        cites.append({"source_id": sid, "quote": sentence.strip()})
                        seen.add(sentence.strip())
                        break
                if len(cites) == 4:
                    break
        if not cites:
            return {"answer": "The projects do not say.", "citations": [], "limitations": ["Nothing matched."]}
        refs = " ".join(f"[{i + 1}]" for i in range(len(cites)))
        return {"answer": f"{len(cites)} sources mention it {refs}.", "citations": cites,
                "limitations": ["The fake provider only matches words [H1]."]}

    def _evidence(self, prompt: str) -> dict:
        """Sentences sharing a word with the claim: against it when they say no, not or never, else for it. The
        first sentence for and the first against are flagged as a contradiction."""
        claim = re.search(r"^CLAIM: (.*)$", prompt, re.M).group(1).lower()
        words = [w for w in re.findall(r"[a-z]{4,}", claim) if w not in {"that", "this", "they", "their", "with",
                                                                           "find", "about", "research", "question"}]
        evidence, seen = [], set()
        for prefix in ("H", "P"):
            for sid, _, body in self._items(prompt, prefix):
                for sentence in re.split(r"(?<=[.!?])\s+", body):
                    s = sentence.strip()
                    if s and s not in seen and any(w in s.lower() for w in words):
                        no = re.search(r"\b(no|not|never|nobody)\b|n't", s.lower())
                        evidence.append({"source_id": sid, "quote": s, "stance": "contradicts" if no else "supports",
                                         "basis": "explicit", "why": "Uses the words of the claim."})
                        seen.add(s)
                        break
        pro = next((e for e in evidence if e["stance"] == "supports"), None)
        con = next((e for e in evidence if e["stance"] == "contradicts"), None)
        flags = ([{"first": {"source_id": pro["source_id"], "quote": pro["quote"]},
                   "second": {"source_id": con["source_id"], "quote": con["quote"]},
                   "explanation": "One says yes [H1], the other says no."}] if pro and con else [])
        return {"summary": f"{len(evidence)} quotes bear on the claim." if evidence else "Nothing bears on the claim.",
                "evidence": evidence[:8], "contradictions": flags,
                "limitations": ["The fake provider only matches words."]}


PROVIDERS = {"anthropic", "openai", "azure", "fake"}
# Providers that talk to a server whose address is part of the settings.
URL_PROVIDERS = {"openai", "azure"}

# Tests can replace provider resolution entirely.
_override: Callable[[Session, uuid.UUID], AIProvider] | None = None


def set_provider_override(fn: Callable[[Session, uuid.UUID], AIProvider] | None) -> None:
    global _override
    _override = fn


def workspace_configured(row) -> bool:
    """Whether a workspace's saved settings choose its own AI (and so never use the server's key)."""
    return bool(row and (row.api_key_encrypted or (row.provider in URL_PROVIDERS and row.base_url)))


# Workspaces whose AI server timed out or couldn't be reached: the background queues (automations, tag suggestions)
# skip their work for DOWN_PAUSE, so one dead server doesn't hold up every other workspace's for hours. Per process,
# which is where those queues run.
DOWN_PAUSE = 15 * 60
_down: dict[uuid.UUID, float] = {}


def note_down(workspace_id: uuid.UUID, e: "AIError") -> None:
    if e.help == "ai-provider-down":
        _down[workspace_id] = time.monotonic()


def down_workspaces() -> list[uuid.UUID]:
    """Workspaces to skip in the background queues for now."""
    cutoff = time.monotonic() - DOWN_PAUSE
    for ws_id in [w for w, t in _down.items() if t < cutoff]:
        _down.pop(ws_id, None)
    return list(_down)


class Released:
    """A provider for background work that owns its session: commits it before each AI call, so no transaction (and
    the table locks it holds) stays open for the minutes a call can take, with a deploy's migration queued behind."""

    def __init__(self, db, provider):
        self._db, self._provider = db, provider

    def __getattr__(self, name):
        return getattr(self._provider, name)

    def generate_json(self, **kw):
        self._db.commit()
        return self._provider.generate_json(**kw)


def get_provider(db: Session, workspace_id: uuid.UUID) -> AIProvider:
    """The provider for a workspace: its saved settings first, then the server's env settings.

    A key always stays with the server it was given for: a workspace that names its own AI server
    uses only its own saved key (or none, for a local server), never the server-wide one.
    """
    if _override is not None:
        return _override(db, workspace_id)
    if get_settings().demo_mode:  # prepared answers only: never a real provider, never a key
        from app.demo_mode import ScriptedProvider
        return ScriptedProvider()
    from app.models import WorkspaceAISettings

    s = get_settings()
    row = db.get(WorkspaceAISettings, workspace_id)
    if workspace_configured(row):
        key = None
        if row.api_key_encrypted:
            try:
                key = decrypt_key(row.api_key_encrypted)
            except KeyStoreError as e:
                raise AIError(str(e), 400)
        return _build(row.provider, model=row.model, key=key, base_url=row.base_url, api_version=row.api_version,
                      workspace_url=True)
    provider = s.ai_provider
    model = (row.model if row else None) or s.ai_model
    if provider == "fake":
        return FakeProvider(model=model or "fake-1")
    import os
    key = s.ai_api_key.get_secret_value() if s.ai_api_key is not None else None
    key = key or os.environ.get({"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY",
                                 "azure": "AZURE_OPENAI_API_KEY"}.get(provider, "")) or None
    return _build(provider, model=model, key=key, base_url=s.ai_base_url, api_version=s.ai_api_version,
                  workspace_url=False)


def _build(provider: str, *, model: str | None, key: str | None, base_url: str | None, api_version: str | None,
           workspace_url: bool) -> AIProvider:
    s = get_settings()
    if provider == "anthropic":
        if not key:
            raise AIError("AI is not set up. Add an API key in the workspace's AI settings "
                          "or set AI_API_KEY on the server.", 400, help="ai-not-set-up")
        return AnthropicProvider(api_key=key, model=model or DEFAULT_ANTHROPIC_MODEL, effort=s.ai_effort)
    if provider in URL_PROVIDERS:
        from app.ai import endpoints, openai_compat
        if provider == "openai":
            url = endpoints.normalize(base_url or endpoints.DEFAULT_OPENAI_BASE_URL)
            return openai_compat.OpenAICompatProvider(base_url=url, model=model or "", api_key=key,
                                                      timeout=s.ai_timeout_seconds, check_url=workspace_url)
        if not base_url:
            raise AIError("Azure OpenAI needs the resource endpoint (AI_BASE_URL on the server).", 400)
        url, deployment, version = endpoints.normalize_azure(base_url, api_version)
        return openai_compat.AzureOpenAIProvider(base_url=url, model=model or deployment or "", api_key=key,
                                                 api_version=version, timeout=s.ai_timeout_seconds,
                                                 check_url=workspace_url)
    raise AIError(f"Unknown AI provider {provider!r}.", 400)
