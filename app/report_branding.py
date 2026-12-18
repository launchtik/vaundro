"""Branded reports (master plan step 77, plan feature "report_branding", Business).

Workspace owners set a logo, a main colour and a footer line (``report_settings``, migration 0058). The PDF
(app/report_pdf.py), the Markdown download (app/report_md.py) and shared pages (app/share_web.py) use them; pages
inside Vaundro keep Vaundro's own look. Without the plan feature nothing is branded, but the settings are kept.

Logos are PNG or SVG, at most 200 KB, kept in Postgres. An SVG is refused (never cleaned up) if it holds anything
that can run, load or point outside the file: scripts, event attributes, foreignObject, outside links, DOCTYPE or
entities. Logos are shown as data: images, which browsers never run scripts in, so that check is a second wall.
The colour must be dark enough to read as small text on white (contrast 4.5:1), because the PDF uses it for labels.
"""
from __future__ import annotations

import base64
import re
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app import billing
from app.models import ReportSettings, Workspace

FEATURE = "report_branding"
LOGO_MAX = 200 * 1024
FOOTER_MAX = 200
OUTSIDE_URL = re.compile(r"url\(\s*['\"]?\s*[^#'\"\s)]", re.I)  # url(#grad) is fine; url(http...) is not
PNG = b"\x89PNG\r\n\x1a\n"
BAD_TAGS = {"script", "foreignobject", "iframe", "embed", "object", "audio", "video", "animate", "set",
            "animatetransform", "animatemotion", "handler", "listener"}


class BrandError(ValueError):
    """Something an owner asked for that can't be saved; the message says why in plain words."""


@dataclass(frozen=True)
class Brand:
    logo: bytes | None
    logo_type: str | None
    color: str | None       # "#1a43d4"
    footer: str

    @property
    def rgb(self) -> tuple[int, int, int] | None:
        return tuple(int(self.color[i:i + 2], 16) for i in (1, 3, 5)) if self.color else None

    @property
    def logo_src(self) -> str | None:
        """A data: address for an <img>."""
        if not self.logo:
            return None
        return f"data:{self.logo_type};base64,{base64.b64encode(self.logo).decode()}"

    @property
    def empty(self) -> bool:
        return not (self.logo or self.color or self.footer)


def settings(db: Session, ws_id: uuid.UUID) -> ReportSettings | None:
    return db.get(ReportSettings, ws_id)


def for_workspace(db: Session, ws: Workspace, st: billing.PlanState | None = None) -> Brand | None:
    """The brand to put on this workspace's reports, or None (nothing set, or the plan doesn't include it)."""
    s = settings(db, ws.id)
    if s is None or not billing.allows(db, ws, FEATURE, st):
        return None
    b = Brand(s.logo, s.logo_type, s.brand_color, s.footer or "")
    return None if b.empty else b


# --- checking what an owner uploads ---------------------------------------------------------------------------

def check_logo(data: bytes) -> str:
    """The logo's type ("image/png" or "image/svg+xml"), or BrandError saying why it can't be used."""
    if not data:
        raise BrandError("Choose a PNG or SVG file.")
    if len(data) > LOGO_MAX:
        raise BrandError("Use a logo under 200 KB.")
    if data.startswith(PNG):
        return "image/png"
    if (problem := _svg_problem(data)) is None:
        return "image/svg+xml"
    raise BrandError(problem)


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1].lower()


def _svg_problem(data: bytes) -> str | None:
    """None if ``data`` is an SVG that only draws; otherwise why it's refused."""
    low = data.lower()
    if b"<svg" not in low:
        return "Use a PNG or SVG file."
    if b"<!doctype" in low or b"<!entity" in low:
        return "That SVG has a DOCTYPE or entities. Export it again as plain SVG."
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return "That SVG file can't be read."
    if _local(root.tag) != "svg":
        return "Use a PNG or SVG file."
    for el in root.iter():
        if _local(el.tag) in BAD_TAGS:
            return "That SVG has scripts, animation or embedded content. Use a plain drawing."
        for k, v in el.attrib.items():
            name, val = _local(k), (v or "").strip().lower()
            if name.startswith("on"):
                return "That SVG has scripts, animation or embedded content. Use a plain drawing."
            if name == "href" and not val.startswith("#"):
                return "That SVG links to other files. Use one that draws everything itself."
            if OUTSIDE_URL.search(val):
                return "That SVG links to other files. Use one that draws everything itself."
            if "javascript:" in val or "@import" in val:
                return "That SVG has scripts, animation or embedded content. Use a plain drawing."
        if _local(el.tag) == "style" and el.text and ("@import" in el.text.lower() or OUTSIDE_URL.search(el.text)):
            return "That SVG links to other files. Use one that draws everything itself."
    return None


def check_color(raw: str) -> str | None:
    """"#1a43d4" from "#1A43D4" or "1a43d4"; None for empty. Too light to read on white: BrandError."""
    raw = (raw or "").strip().lower()
    if not raw:
        return None
    if not re.fullmatch(r"#?[0-9a-f]{6}", raw):
        raise BrandError("Give the colour as six hex digits, like #1a43d4.")
    color = "#" + raw.lstrip("#")
    if contrast_on_white(color) < 4.5:
        raise BrandError("That colour is too light to read as text on white. Pick a darker shade.")
    return color


def contrast_on_white(color: str) -> float:
    def lin(c: int) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    lum = 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
    return 1.05 / (lum + 0.05)


def check_footer(raw: str) -> str:
    text = " ".join((raw or "").split())
    if len(text) > FOOTER_MAX:
        raise BrandError(f"Keep the footer under {FOOTER_MAX} characters.")
    return text
