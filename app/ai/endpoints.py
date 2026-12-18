"""Checking the base URL of an OpenAI-compatible AI server before Vaundro sends anything to it.

A workspace owner can point AI at their own server (Ollama, vLLM, LM Studio …). On a shared,
hosted instance that must not become a way to make Vaundro's own server call addresses on its
private network (the database, the hosting platform's internal services, cloud metadata), so
private, loopback and link-local addresses are refused there. Self-hosted instances allow them
by default: "Ollama on the same machine" is the main reason to use this provider.

AI_ALLOW_PRIVATE_URLS overrides the default either way. The server's own AI_BASE_URL is set by
whoever runs the server and is never checked.
"""
from __future__ import annotations

import ipaddress
import re
import socket
from urllib.parse import parse_qs, unquote, urlsplit, urlunsplit

from app.ai.providers import AIError
from app.config import get_settings

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"


def normalize(url: str) -> str:
    """Tidy a base URL as typed: trailing slash and a pasted `/chat/completions` removed.

    Raises AIError (422) for anything that is not a plain http(s) URL.
    """
    url = (url or "").strip()
    if not url:
        raise AIError("Enter the server's base URL, for example http://localhost:11434/v1 for Ollama.", 422)
    if len(url) > 500:
        raise AIError("The base URL is too long.", 422)
    try:
        parts = urlsplit(url)
    except ValueError:
        raise AIError("The base URL is not a valid URL.", 422)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise AIError("The base URL must start with http:// or https:// and name a server.", 422)
    if parts.username or parts.password:
        raise AIError("Put the API key in the key field, not in the base URL.", 422)
    if parts.query or parts.fragment:
        raise AIError("The base URL cannot have a query (?…) or fragment (#…).", 422)
    try:
        parts.port  # noqa: B018  (raises for a bad port)
    except ValueError:
        raise AIError("The base URL has an invalid port.", 422)
    path = parts.path.rstrip("/")
    for suffix in ("/chat/completions", "/completions"):
        if path.endswith(suffix):
            path = path[: -len(suffix)]
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


_API_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,39}$")


def normalize_azure(url: str, api_version: str | None = None) -> tuple[str, str | None, str | None]:
    """(endpoint, deployment found in the URL or None, api version) from what was typed.

    Takes the resource endpoint (https://NAME.openai.azure.com, …cognitiveservices.azure.com,
    …services.ai.azure.com, or a gateway in front of them) or a full URL copied from Azure, such as
    https://NAME.openai.azure.com/openai/deployments/gpt-4o/chat/completions?api-version=2024-10-21.
    """
    url = (url or "").strip()
    if not url:
        raise AIError("Enter the Azure resource endpoint, for example https://NAME.openai.azure.com.", 422)
    try:
        parts = urlsplit(url)
    except ValueError:
        raise AIError("The endpoint is not a valid URL.", 422)
    version = (api_version or "").strip() or None
    query_version = parse_qs(parts.query).get("api-version", [None])[0]
    version = version or query_version
    if version and not _API_VERSION.match(version):
        raise AIError("The API version should look like 2024-10-21 (or leave it empty for Azure's v1 API).", 422)
    path, deployment = parts.path, None
    i = path.find("/openai/")
    if i < 0 and path.rstrip("/").endswith("/openai"):
        i = len(path.rstrip("/")) - len("/openai")
    if i >= 0:
        rest = path[i + len("/openai"):].strip("/").split("/")
        if len(rest) >= 2 and rest[0] == "deployments" and rest[1]:
            deployment = unquote(rest[1])
        path = path[:i]
    endpoint = normalize(urlunsplit((parts.scheme, parts.netloc, path, "", "")))
    return endpoint, deployment, version


def private_urls_allowed() -> bool:
    s = get_settings()
    return s.ai_allow_private_urls if s.ai_allow_private_urls is not None else not s.hosted


def _is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    # is_global is False for private, loopback, link-local, shared (100.64/10) and reserved ranges.
    return ip.is_global and not ip.is_multicast


def check_reachable_from_here(url: str) -> str | None:
    """Refuse a workspace's base URL that points into the server's private network, when that is not allowed.

    Called when the setting is saved and again before every request (the name could resolve
    somewhere else later). Returns the address checked, for the request to connect to (``pinned``), or None
    when any address is allowed.
    """
    if private_urls_allowed():
        return None
    host = urlsplit(url).hostname or ""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError):
        raise AIError(f"Could not find the server {host!r}. Check the base URL.", 400)
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%", 1)[0])
        if not _is_public(ip):
            raise AIError("This server only connects to AI servers on the public internet. "
                          f"{host!r} is a private or local address.", 400)
    return infos[0][4][0].split("%", 1)[0]


def pinned(url: str, ip: str) -> str:
    """``url`` with its host name replaced by ``ip``: looking the name up again could give a private address."""
    parts = urlsplit(url)
    host = f"[{ip}]" if ":" in ip else ip
    return urlunsplit(parts._replace(netloc=host + (f":{parts.port}" if parts.port else "")))


def host_of(url: str) -> str:
    return urlsplit(url).netloc
