"""Links to a team's own copy of an interview recording (YouTube, Vimeo, Loom, a file on S3 or a
NAS, Google Drive, Zoom cloud...). Vaundro stores only the address, never the recording.

`clean_url` checks an address someone typed. `play_link` turns it and a time into the address
to open: for hosts whose links can carry a start time it jumps there, for the rest it opens the
recording and the page shows the time to skip to.

Start times, as each host documents them:
- YouTube: `t=<seconds>` on watch, youtu.be and shorts links; `start=<seconds>` on /embed/ links.
- Vimeo: `#t=<seconds>s` (help.vimeo.com, "Start playback at a specific timecode").
- Loom: `t=<seconds>` (Loom's help documents it for embeds; share links take it too).
- A media file opened in the browser (.mp4, .webm, .mp3, .m4a ...): `#t=<seconds>`, the W3C
  media fragment. A fragment never reaches the server, so signed S3/R2 links keep working.
Zoom, Google Drive, Dropbox, Microsoft Stream/SharePoint and others: no start time.
"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MAX_LENGTH = 2000

MEDIA_EXTENSIONS = (".mp4", ".m4v", ".webm", ".mov", ".ogv", ".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus",
                    ".wav", ".flac")

PROBLEM = ("The recording link has to be a full web address starting with https:// or http://, "
           "without a username or password in it.")


class BadRecordingUrl(ValueError):
    pass


def clean_url(raw: str | None) -> str | None:
    """The address to store, None for an empty one, or BadRecordingUrl. Only http and https; no
    user:password@ part (it would put a password in front of every member, and is a common
    way to disguise where a link goes); no spaces or control characters."""
    s = (raw or "").strip()
    if not s:
        return None
    if len(s) > MAX_LENGTH:
        raise BadRecordingUrl(f"The recording link is longer than {MAX_LENGTH} characters.")
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in s):
        raise BadRecordingUrl(PROBLEM)
    try:
        parts = urlsplit(s)
        host = parts.hostname
        parts.port  # raises ValueError for a port that isn't a number
    except ValueError:
        raise BadRecordingUrl(PROBLEM) from None
    if parts.scheme.lower() not in ("http", "https") or not host or "@" in parts.netloc:
        raise BadRecordingUrl(PROBLEM)
    return urlunsplit(parts._replace(scheme=parts.scheme.lower()))


def _host(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def host_label(url: str | None) -> str:
    """Short name for the link, e.g. "youtube.com" or "nas.example.org"."""
    return _host(url) if url else ""


def _with_query(parts, key: str, value: str, drop: tuple[str, ...] = ()) -> str:
    q = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != key and k not in drop]
    q.append((key, value))
    return urlunsplit(parts._replace(query=urlencode(q)))


@dataclass(frozen=True)
class PlayLink:
    href: str
    jumps: bool  # True: opening href starts at the time; False: the person has to skip there


def play_link(url: str | None, ms: int | None) -> PlayLink | None:
    """Where to send someone who wants to hear a quote that starts `ms` into the recording.
    None when there is no recording link or no time."""
    if not url or ms is None or ms < 0:
        return None
    s = ms // 1000
    parts = urlsplit(url)
    host, path = _host(url), parts.path.lower()
    if host in ("youtube.com", "m.youtube.com", "music.youtube.com", "youtube-nocookie.com"):
        if path.startswith("/embed/"):
            return PlayLink(_with_query(parts, "start", str(s), drop=("t",)), True)
        if path == "/watch" or path.startswith(("/shorts/", "/live/")):
            return PlayLink(_with_query(parts, "t", str(s), drop=("start",)), True)
    elif host == "youtu.be" and len(path) > 1:
        return PlayLink(_with_query(parts, "t", str(s)), True)
    elif host in ("vimeo.com", "player.vimeo.com") and len(path) > 1:
        return PlayLink(urlunsplit(parts._replace(fragment=f"t={s}s")), True)
    elif host == "loom.com" and path.startswith(("/share/", "/embed/")):
        return PlayLink(_with_query(parts, "t", str(s)), True)
    if path.endswith(MEDIA_EXTENSIONS):
        return PlayLink(urlunsplit(parts._replace(fragment=f"t={s}")), True)
    return PlayLink(url, False)
