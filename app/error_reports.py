"""Error reports to Sentry (docs/error-reports.md): each unhandled error in the web app, each error logged by
a background job and each failed transcription on the worker, with its stack trace, so it can be fixed.

Off unless SENTRY_DSN is set. A self-hosted server sends nothing anywhere by default, and the Sentry library is
only imported once a DSN is set.

What a report holds: the error's type, its stack trace (file, function, line and the surrounding source code,
never the values of variables), a cleaned first line of its message, the route pattern (``/p/{project_id}``),
the HTTP method, the environment, the release and which service it came from. What it never holds: request
bodies, query strings, cookies, headers, IP addresses, the signed-in user, interview text or anyone's email
address. The SDK is told not to collect those (``data_collection``), and ``scrub`` rebuilds every event from a
list of allowed fields before it is sent, so a field a newer SDK adds is dropped rather than sent.
tests/test_error_reports.py sends real events through the SDK into a fake transport and checks them.

Performance tracing, profiling, Sentry logs and trace headers on outgoing requests are all off.
"""
from __future__ import annotations

import logging
import os
import re
import threading
from importlib import metadata

from app.config import Settings, get_settings

log = logging.getLogger("vaundro.error_reports")

_lock = threading.Lock()
_started: str | None = None   # the service this process reports as, once on

# --- cleaning text ----------------------------------------------------------------------------------------------

MAX_TEXT = 300
_CUT_AT = ("[SQL:", "[parameters:", "(Background on this error", "DETAIL:")
_EMAIL = re.compile(r"[\w.+%-]+@[\w-]+(?:\.[\w-]+)+")
_URL = re.compile(r"\b([a-zA-Z][a-zA-Z0-9+.-]*)://(?:[^\s/@'\"<>]*@)?([^\s/?#'\"<>]*)[^\s'\"<>]*")
_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
_IPV6 = re.compile(r"(?<![\w:])(?:[0-9a-fA-F]{0,4}:){2,7}(?:\d{1,3}(?:\.\d{1,3}){3}|[0-9a-fA-F]{0,4})(?![\w:.])")
_QUOTED = re.compile(r"'([^'\n]*)'|\"([^\"\n]*)\"")
_CODE_LIKE = re.compile(r"[A-Za-z0-9]*[_./][A-Za-z0-9_./-]*|\d*")   # column_name, module.path, /a/file.py, 123
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{24,}")
_NUMBER = re.compile(r"(?<![\w.])\+?\d[\d ().-]{6,}\d(?![\w.])")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _ipv6(m: re.Match) -> str:
    s = m.group(0)
    return "[ip]" if s.count(":") >= 3 or "::" in s else s


def _quoted(m: re.Match) -> str:
    inner = m.group(1) if m.group(1) is not None else m.group(2)
    q = "'" if m.group(1) is not None else '"'
    return m.group(0) if _CODE_LIKE.fullmatch(inner) else f"{q}[text]{q}"


def _token(m: re.Match) -> str:
    s = m.group(0)
    return s if not re.search(r"\d", s) else "[token]"


def _number(m: re.Match) -> str:
    s = m.group(0)
    return s if _DATE.fullmatch(s) or sum(c.isdigit() for c in s) < 8 else "[number]"


def clean_text(value) -> str:
    """One line of an error message or log line, safe to send: its first line, cut before any SQL or the
    values bound to it, with email addresses, IP addresses, web addresses past their host, quoted text, long
    tokens and phone-like numbers taken out, at most MAX_TEXT characters. Code-like quoted words (column_name,
    module.path, /a/file.py) and ids stay, because they say where it broke."""
    s = value if isinstance(value, str) else str(value)
    s = s.strip().split("\n", 1)[0]
    for marker in _CUT_AT:
        i = s.find(marker)
        if i >= 0:
            s = s[:i].rstrip()
    ids: list[str] = []   # ids say which job or project broke: keep them out of the number and token rules

    def keep(m: re.Match) -> str:
        ids.append(m.group(0))
        return f"\x00{len(ids) - 1}\x00"
    s = _UUID.sub(keep, s)
    s = _URL.sub(lambda m: f"{m.group(1)}://{m.group(2)}", s)
    s = _EMAIL.sub("[email]", s)
    s = _IPV6.sub(_ipv6, s)
    s = _IPV4.sub("[ip]", s)
    s = _QUOTED.sub(_quoted, s)
    s = _TOKEN.sub(_token, s)
    s = _NUMBER.sub(_number, s)
    s = re.sub(r"\x00(\d+)\x00", lambda m: ids[int(m.group(1))], s)
    return s[:MAX_TEXT] + ("…" if len(s) > MAX_TEXT else "")


# --- cleaning events ----------------------------------------------------------------------------------------------

_EVENT_KEYS = {"event_id", "timestamp", "level", "logger", "platform", "sdk", "release", "environment", "dist",
               "server_name", "transaction", "fingerprint", "exception", "threads", "logentry", "message",
               "modules", "contexts", "breadcrumbs", "tags", "type", "transaction_info"}
_FRAME_KEYS = {"filename", "abs_path", "module", "function", "lineno", "colno", "in_app", "context_line",
               "pre_context", "post_context", "package", "platform"}
_TRACE_KEYS = {"trace_id", "span_id", "parent_span_id"}
_RUNTIME_CONTEXTS = {"runtime", "os"}


def _frames(stacktrace):
    if not isinstance(stacktrace, dict):
        return None
    frames = [{k: v for k, v in f.items() if k in _FRAME_KEYS} for f in stacktrace.get("frames") or []
              if isinstance(f, dict)]
    return {"frames": frames}


def _exception(exc: dict) -> dict:
    out = {"type": exc.get("type"), "module": exc.get("module")}
    if exc.get("value") is not None:
        out["value"] = clean_text(exc["value"])
    if exc.get("stacktrace"):
        out["stacktrace"] = _frames(exc["stacktrace"])
    mech = exc.get("mechanism")
    if isinstance(mech, dict):
        out["mechanism"] = {k: mech[k] for k in ("type", "handled", "exception_id", "parent_id", "source",
                                                 "is_exception_group") if k in mech}
    return {k: v for k, v in out.items() if v is not None}


def _breadcrumb(crumb: dict) -> dict | None:
    if not isinstance(crumb, dict):
        return None
    out = {k: crumb[k] for k in ("type", "category", "level", "timestamp") if k in crumb}
    if crumb.get("message") is not None:
        out["message"] = clean_text(crumb["message"])
    data = crumb.get("data") if isinstance(crumb.get("data"), dict) else {}
    if crumb.get("type") == "http" or crumb.get("category") in ("httplib", "httpx"):
        kept = {}
        if data.get("url"):
            kept["url"] = clean_text(data["url"])
        for k in ("method", "status_code"):
            if k in data:
                kept[k] = data[k]
        out["data"] = kept
    return out


def scrub(event: dict, hint=None) -> dict | None:
    """before_send: rebuild the event from allowed fields only, cleaning every piece of free text."""
    if not isinstance(event, dict):
        return None
    out = {k: v for k, v in event.items() if k in _EVENT_KEYS}
    exc = event.get("exception")
    if isinstance(exc, dict):
        out["exception"] = {"values": [_exception(e) for e in exc.get("values") or [] if isinstance(e, dict)]}
    threads = event.get("threads")
    if isinstance(threads, dict):
        out["threads"] = {"values": [{k: (_frames(v) if k == "stacktrace" else v) for k, v in t.items()
                                      if k in ("id", "name", "crashed", "current", "main", "stacktrace")}
                                     for t in threads.get("values") or [] if isinstance(t, dict)]}
    entry = event.get("logentry")
    if isinstance(entry, dict):
        out["logentry"] = {k: clean_text(entry[k]) for k in ("message", "formatted") if entry.get(k) is not None}
        if isinstance(entry.get("params"), (list, tuple)):
            out["logentry"]["params"] = [clean_text(p) for p in entry["params"]]
    if event.get("message") is not None:
        out["message"] = clean_text(event["message"]) if isinstance(event["message"], str) else None
    if isinstance(event.get("transaction"), str):
        out["transaction"] = clean_text(event["transaction"])
    contexts = event.get("contexts") if isinstance(event.get("contexts"), dict) else {}
    out["contexts"] = {k: v for k, v in contexts.items() if k in _RUNTIME_CONTEXTS and isinstance(v, dict)}
    if isinstance(contexts.get("trace"), dict):
        out["contexts"]["trace"] = {k: v for k, v in contexts["trace"].items() if k in _TRACE_KEYS}
    crumbs = event.get("breadcrumbs")
    values = crumbs.get("values") if isinstance(crumbs, dict) else crumbs if isinstance(crumbs, list) else []
    out["breadcrumbs"] = {"values": [c for c in (_breadcrumb(c) for c in values or []) if c]}
    tags = event.get("tags") if isinstance(event.get("tags"), dict) else {}
    out["tags"] = {str(k)[:32]: clean_text(v)[:200] for k, v in tags.items()}
    request = event.get("request")
    if isinstance(request, dict) and isinstance(request.get("method"), str):
        out["request"] = {"method": request["method"][:10]}
    return {k: v for k, v in out.items() if v is not None}


def _scrub_breadcrumb(crumb, hint=None):
    return _breadcrumb(crumb)


def _drop(*_args, **_kw):
    return None


# --- turning it on ------------------------------------------------------------------------------------------------

def enabled(settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    return s.sentry_dsn is not None and bool(s.sentry_dsn.get_secret_value().strip())


def environment(settings: Settings | None = None) -> str:
    s = settings or get_settings()
    if s.sentry_environment:
        return s.sentry_environment
    if s.demo_mode:
        return "demo"
    if s.staging:
        return "staging"
    return "production"


def release(settings: Settings | None = None) -> str:
    """vaundro@<version>+<commit> where the host says which commit it runs (Railway, from GitHub), else
    vaundro@<version>. SENTRY_RELEASE wins."""
    s = settings or get_settings()
    if s.sentry_release:
        return s.sentry_release
    try:
        version = metadata.version("vaundro")
    except metadata.PackageNotFoundError:
        version = "1.0.0"
    commit = (os.environ.get("RAILWAY_GIT_COMMIT_SHA") or os.environ.get("SOURCE_COMMIT") or "").strip()
    return f"vaundro@{version}+{commit[:12]}" if re.fullmatch(r"[0-9a-fA-F]{7,40}", commit) else f"vaundro@{version}"


def options(service: str, settings: Settings | None = None) -> dict:
    """The keyword arguments for sentry_sdk.init (without integrations and the DSN)."""
    s = settings or get_settings()
    return dict(
        environment=environment(s),
        release=release(s),
        sample_rate=1.0,
        traces_sample_rate=0.0,          # no performance tracing
        trace_propagation_targets=[],    # no sentry-trace/baggage headers on calls to Polar, AI providers, ...
        auto_enabling_integrations=False,  # no automatic AI, database or HTTP client integrations
        default_integrations=True,       # excepthook, threading, dedupe, atexit, modules, argv, stdlib
        attach_stacktrace=True,
        max_request_body_size="never",
        max_breadcrumbs=30,
        send_client_reports=False,
        auto_session_tracking=False,     # no release-health sessions
        in_app_include=["app"],
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_headers": {"request": {"mode": "off"}},
            "http_bodies": [],
            "url_query_params": {"mode": "off"},
            "graphql": {"document": False, "variables": False},
            "gen_ai": {"inputs": False, "outputs": False},
            "mcp": {"inputs": False, "outputs": False},
            "database_query_data": False,
            "queues": False,
            "stack_frame_variables": False,
        },
        before_send=scrub,
        before_breadcrumb=_scrub_breadcrumb,
        before_send_log=_drop,
        before_send_metric=_drop,
        before_send_span=_drop,
    )


def init(service: str, *, transport=None, settings: Settings | None = None) -> bool:
    """Start error reports for this process, as `service` ("app" or "transcribe"). Does nothing (and imports
    nothing) without SENTRY_DSN. Returns whether reports are on. `transport` is for tests."""
    global _started
    s = settings or get_settings()
    if not enabled(s):
        return False
    with _lock:
        if _started:
            return True
        os.environ.setdefault("SENTRY_AGENT_HINTS", "0")   # the SDK's setup tips are for developers, not server logs
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.logging import LoggingIntegration
        from sentry_sdk.integrations.starlette import StarletteIntegration

        kwargs = options(service, s)
        if transport is not None:
            kwargs["transport"] = transport
        sentry_sdk.init(
            dsn=s.sentry_dsn.get_secret_value().strip(),
            integrations=[
                # No Sentry logs (level=None); ERROR and above become events; INFO and above become breadcrumbs.
                LoggingIntegration(level=None, event_level=logging.ERROR, breadcrumb_level=logging.INFO),
                StarletteIntegration(failed_request_status_codes={*range(500, 600)}),
                FastApiIntegration(failed_request_status_codes={*range(500, 600)}),
            ],
            **kwargs,
        )
        sentry_sdk.set_tag("service", service)
        _started = service
    log.info("error reports on: environment %s, release %s, service %s", environment(s), release(s), service)
    return True


def send_test(service: str = "app") -> bool:
    """Send one test report (an error with a short stack trace) so the setup can be checked. Returns whether
    reports are on."""
    if not _started and not init(service):
        return False
    import sentry_sdk
    try:
        raise RuntimeError("Vaundro test error report: error reports work")
    except RuntimeError as e:
        sentry_sdk.capture_exception(e)
    sentry_sdk.flush(timeout=5)
    return True


def stop() -> None:
    """Close the client (tests)."""
    global _started
    with _lock:
        if not _started:
            return
        import sentry_sdk
        sentry_sdk.get_client().close(timeout=2)
        sentry_sdk.init(dsn="")   # an inactive client: nothing is sent, the patched integrations pass through
        _started = None
