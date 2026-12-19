"""A research report as a PDF (app/reports.py has the content; this only lays it out).

Same typefaces as the app (Literata for reading, IBM Plex Mono for labels), bundled in app/fonts as static,
subset TTFs (Latin, Greek, Cyrillic) under the SIL Open Font License. Text in other scripts, such as Korean or
Japanese, uses a system font when one is installed (fonts-noto-cjk on Debian and Ubuntu); otherwise those
characters are left out of the PDF, and the page in Vaundro says so before anyone downloads it.

Every quote ends with its source: the participant, the interview and the date, a link that opens the quote in
its transcript in Vaundro (for people with access to the project), and the source number in the Sources list.

A workspace's branding (app/report_branding.py) puts its logo at the top of the first page, its colour in place of
the blue accent, and its footer line at the foot of every page.
"""
from __future__ import annotations

import io
import logging
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import XPos, YPos

from app.report_branding import Brand
from app.reports import FindingView, QuoteView, ReportView

FONTS = Path(__file__).parent / "fonts"
# Fonts that cover Korean, Japanese and Chinese, where a server has them installed. The first one found is used.
FALLBACK_FONTS = (
    "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSerifCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/nanum/NanumMyeongjo.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
)

INK = (26, 27, 34)
MUTED = (99, 101, 111)
LINE = (220, 221, 227)
ACCENT = (26, 67, 212)
AGAINST = (160, 92, 24)       # a quote against a finding: a warm bar, so it can't be mistaken for support

BODY, BODY_LH = 10.5, 5.6     # pt, mm
SMALL = 7.6

# fpdf2 reports every missing glyph through logging; one line per report is enough.
logging.getLogger("fpdf.output").setLevel(logging.ERROR)


@lru_cache(maxsize=1)
def fallback_font() -> str | None:
    return next((p for p in FALLBACK_FONTS if Path(p).is_file()), None)


@lru_cache(maxsize=1)
def _covered() -> frozenset[int]:
    from fontTools.ttLib import TTFont
    cps: set[int] = set()
    for name in ("Literata-Regular.ttf", "IBMPlexMono-Regular.ttf"):
        cps.update(TTFont(FONTS / name).getBestCmap())
    return frozenset(cps)


def missing_characters(text: str) -> set[str]:
    """Characters the PDF can't draw on this server (no bundled or installed font has them)."""
    if fallback_font():
        return set()  # a CJK font covers almost everything people type; emoji are the usual gap
    have = _covered()
    return {c for c in text if ord(c) > 0x7f and not c.isspace() and ord(c) not in have}


def _day(d) -> str:
    return f"{d.day} {d:%B %Y}" if d else ""


class _Doc(FPDF):
    def __init__(self, title: str, brand: Brand | None = None):
        super().__init__(format="A4", unit="mm")
        self.report_title = title
        self.brand_footer = brand.footer if brand else ""
        self.accent = (brand.rgb if brand else None) or ACCENT
        self.set_margins(22, 20, 22)
        self.set_auto_page_break(True, margin=20)
        self.add_font("Literata", "", FONTS / "Literata-Regular.ttf")
        self.add_font("Literata", "I", FONTS / "Literata-Italic.ttf")
        self.add_font("Literata", "B", FONTS / "Literata-SemiBold.ttf")
        self.add_font("Plex", "", FONTS / "IBMPlexMono-Regular.ttf")
        self.add_font("Plex", "B", FONTS / "IBMPlexMono-Medium.ttf")
        extra = fallback_font()
        if extra:
            try:
                self.add_font("Fallback", "", extra, collection_font_number=0)
                self.set_fallback_fonts(["Fallback"], exact_match=False)
            except Exception:  # a damaged or unusual font file must not stop the export
                logging.getLogger(__name__).warning("could not load fallback font %s", extra)
        self.set_title(title)
        self.set_creator("Vaundro")
        self.alias_nb_pages()

    def footer(self):
        self.set_font("Plex", "", SMALL)
        self.set_text_color(*MUTED)
        if self.brand_footer:
            self.set_y(-17 if self.page_no() > 1 else -13)
            self.cell(0, 4, self.brand_footer if len(self.brand_footer) <= 110 else self.brand_footer[:109] + "…")
        if self.page_no() == 1:
            return
        self.set_y(-13)
        title = self.report_title if len(self.report_title) <= 70 else self.report_title[:69] + "…"
        self.cell(self.epw - 20, 4, title)
        self.cell(20, 4, f"{self.page_no()} / {{nb}}", align="R")

    # -- pieces -----------------------------------------------------------------------------------

    def label(self, text: str, color=MUTED, gap: float = 1.5):
        self.set_font("Plex", "B", SMALL)
        self.set_text_color(*color)
        self.set_char_spacing(0.6)
        self.multi_cell(0, 4, text.upper(), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_char_spacing(0)
        self.ln(gap)

    def para(self, text: str, size: float = BODY, style: str = "", color=INK, lh: float = BODY_LH):
        self.set_font("Literata", style, size)
        self.set_text_color(*color)
        for block in [b for b in text.split("\n\n") if b.strip()]:
            self.multi_cell(0, lh, block.strip(), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            self.ln(lh * 0.55)

    def counts(self, text: str, note: str = ""):
        self.set_font("Plex", "", 8.2)
        self.set_text_color(*INK)
        self.multi_cell(0, 4.4, text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        if note:
            self.set_text_color(*MUTED)
            self.set_font("Plex", "", SMALL)
            self.multi_cell(0, 4, note, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def section(self, title: str):
        self.keep_room(24)
        self.ln(4)
        self.set_draw_color(*LINE)
        self.set_line_width(0.2)
        self.line(self.l_margin, self.get_y(), self.l_margin + self.epw, self.get_y())
        self.ln(3.2)
        self.label(title, self.accent, gap=2.2)

    def keep_room(self, mm: float):
        if self.get_y() + mm > self.page_break_trigger:
            self.add_page()

    def quote(self, qv: QuoteView, base: str, against: bool = False):
        indent = 5.5
        width = self.epw - indent
        text = f"“{qv.text.strip()}”"
        self.set_font("Literata", "", 10)
        h = self.multi_cell(width, 5.2, text, dry_run=True, output="HEIGHT") + 9
        if h < self.eph:
            self.keep_room(h)
        y0, page0 = self.get_y(), self.page_no()
        self.set_x(self.l_margin + indent)
        self.set_text_color(*INK)
        self.multi_cell(width, 5.2, text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        # Where it came from: who, which interview, when, the time in the recording, and the source number.
        self.set_x(self.l_margin + indent)
        self.set_font("Plex", "", SMALL)
        self.set_text_color(*MUTED)
        bits = [qv.attribution]
        if qv.start_ms is not None and not qv.removed:
            s = max(qv.start_ms, 0) // 1000
            bits.append(f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}")
        if qv.removed:
            bits.append("since removed from the project")
        line = " · ".join(b for b in bits if b)
        ref = f"[{qv.source.label}]" if qv.source else ""
        self.multi_cell(width - (12 if ref else 0), 4, line, new_x=XPos.RIGHT, new_y=YPos.TOP)
        if ref:
            self.set_font("Plex", "B", SMALL)
            self.set_text_color(*(AGAINST if against else self.accent))
            link = base + qv.link if qv.link else ""
            self.cell(12, 4, ref, align="R", link=link)
        self.set_xy(self.l_margin, self.get_y() + 4.4)
        if self.page_no() == page0:  # the bar beside the quote (skipped when a very long quote runs over a page)
            self.set_draw_color(*(AGAINST if against else self.accent))
            self.set_line_width(0.6 if not against else 0.5)
            if against:
                self.set_dash_pattern(dash=1.2, gap=0.9)
            self.line(self.l_margin + 0.6, y0 + 0.6, self.l_margin + 0.6, self.get_y() - 0.4)
            self.set_dash_pattern()
        self.ln(3.2)


def _finding(pdf: _Doc, fv: FindingView, base: str):
    pdf.keep_room(40)
    pdf.ln(1.5)
    pdf.label(f"Finding {fv.n}", gap=0.8)
    pdf.set_font("Literata", "B", 13.5)
    pdf.set_text_color(*INK)
    pdf.multi_cell(0, 6.6, fv.f.title, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(1.5)
    if fv.f.body:
        pdf.para(fv.f.body)
    if fv.supports:
        pdf.counts("Evidence: " + fv.support_spread.label, fv.support_spread.note)
        pdf.ln(2)
        for qv in fv.supports:
            pdf.quote(qv, base)
    if fv.contradicts:
        pdf.keep_room(22)
        pdf.set_font("Plex", "B", 8.2)
        pdf.set_text_color(*AGAINST)
        pdf.multi_cell(0, 4.4, "Against this finding: " + fv.against_spread.label,
                       new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(2)
        for qv in fv.contradicts:
            pdf.quote(qv, base, against=True)
    pdf.ln(2)


def render(rv: ReportView, project_name: str, base_url: str, made: datetime | None = None,
           brand: Brand | None = None) -> bytes:
    """The PDF's bytes. ``base_url`` makes the quote links absolute (https://app.example.com)."""
    r = rv.report
    base = base_url.rstrip("/")
    made = made or datetime.now()
    pdf = _Doc(r.title, brand)
    pdf.add_page()
    if brand and brand.logo:
        try:  # at most 48 x 14 mm, top left; the head moves down under it
            pdf.image(io.BytesIO(brand.logo), x=pdf.l_margin, y=pdf.t_margin, w=48, h=14, keep_aspect_ratio=True)
            pdf.set_y(pdf.t_margin + 14 + 6)
        except Exception:  # a logo fpdf2 can't draw must not stop the export
            logging.getLogger(__name__).warning("could not draw the workspace logo")

    # Head: what it is, the title, and how much evidence stands behind it.
    pdf.set_font("Plex", "B", SMALL)
    pdf.set_text_color(*pdf.accent)
    pdf.set_char_spacing(0.6)
    head = f"RESEARCH REPORT · {project_name.upper()}"
    pdf.cell(pdf.epw - 45, 4, head if len(head) <= 60 else head[:59] + "…")
    pdf.set_char_spacing(0)
    pdf.set_font("Plex", "", SMALL)
    pdf.set_text_color(*MUTED)
    pdf.cell(45, 4, _day(made.date()), align="R", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(9)
    pdf.set_font("Literata", "B", 24)
    pdf.set_text_color(*INK)
    pdf.multi_cell(0, 10.5, r.title, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(4)
    if rv.total.highlights:
        pdf.counts(rv.total.label, rv.total.note)
    if rv.removed:
        pdf.set_font("Plex", "", SMALL)
        pdf.set_text_color(*MUTED)
        one = rv.removed == 1
        pdf.multi_cell(0, 4, f"{rv.removed} quote{'' if one else 's'} {'was' if one else 'were'} removed from the "
                       f"project after {'it was' if one else 'they were'} added. {'It is' if one else 'They are'} "
                       f"kept as {'it was' if one else 'they were'} and not counted.",
                       new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    if r.summary:
        pdf.section("Summary")
        pdf.para(r.summary, size=11.5, lh=6.2)
    if r.objectives:
        pdf.section("Objectives")
        pdf.para(r.objectives)
    if rv.participants:
        pdf.section("Participants")
        _participants(pdf, rv)
    if rv.findings:
        pdf.section("Findings")
        for fv in rv.findings:
            _finding(pdf, fv, base)
    if rv.quotes:
        pdf.section("Quotes")
        for qv in rv.quotes:
            pdf.quote(qv, base)
    if r.limitations:
        pdf.section("Limitations")
        pdf.para(r.limitations)
    if r.recommendations:
        pdf.section("Recommendations")
        pdf.para(r.recommendations)
    if rv.sources:
        pdf.section("Sources")
        _sources(pdf, rv, base)
    return bytes(pdf.output())


def _participants(pdf: _Doc, rv: ReportView):
    pdf.set_font("Plex", "", 8.2)
    pdf.set_text_color(*INK)
    with pdf.table(col_widths=(52, 88, 26), text_align=("LEFT", "LEFT", "RIGHT"), line_height=5.2,
                   borders_layout="HORIZONTAL_LINES", headings_style=_head_style(), padding=(1.2, 1.5),
                   first_row_as_headings=True) as t:
        row = t.row()
        for h in ("Participant", "Interviews", "Quotes"):
            row.cell(h)
        for p in rv.participants:
            row = t.row()
            row.cell(p.name or "No name given")
            row.cell(_some(p.interviews))
            row.cell(str(p.quotes))
    pdf.set_draw_color(*LINE)


def _some(names: list[str], most: int = 600) -> str:
    """The interviews, cut to what fits a table row: fpdf2 refuses a row taller than a page."""
    shown, size = [], 0
    for n in names:
        if shown and size + len(n) > most:
            return "; ".join(shown) + f"; and {len(names) - len(shown)} more"
        shown.append(n[:most])
        size += len(n) + 2
    return "; ".join(shown)


def _head_style():
    from fpdf.fonts import FontFace
    return FontFace(family="Plex", emphasis="BOLD", size_pt=SMALL, color=MUTED)


def _sources(pdf: _Doc, rv: ReportView, base: str):
    for s in rv.sources:
        pdf.keep_room(10)
        pdf.set_font("Plex", "B", SMALL)
        pdf.set_text_color(*pdf.accent)
        pdf.cell(11, 4.6, s.label)
        pdf.set_font("Literata", "", 9.5)
        pdf.set_text_color(*INK)
        bits = [s.title, s.participant, _day(s.interview_date)]
        text = ", ".join(b for b in bits if b)
        if s.transcript_id is None:
            text += " (deleted from the project)"
        link = f"{base}/p/{rv.report.project_id}/t/{s.transcript_id}" if s.transcript_id else ""
        pdf.multi_cell(0, 4.6, text, link=link, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(0.8)
    pdf.ln(2)
    pdf.set_font("Plex", "", SMALL)
    pdf.set_text_color(*MUTED)
    pdf.multi_cell(0, 4, "Source numbers and interview names link to the quote in Vaundro for people who can "
                   "see this project.", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
