"""A report as Markdown, for pasting into a wiki, a doc or a pull request.

Same order as the PDF (app/report_pdf.py). Quotes are blockquotes with their source number linked to the passage in
Vaundro; the links open only for people who can see the project.
"""
from __future__ import annotations

import re
from datetime import datetime

from app.reports import FindingView, QuoteView, ReportView

_CELL = re.compile(r"([|\\])")


def _inline(text: str) -> str:
    return re.sub(r"([\\*_`\[\]<>])", r"\\\1", text)


def _day(d) -> str:
    return f"{d.day} {d:%B %Y}" if d else ""


def _ms(ms: int | None) -> str:
    if ms is None:
        return ""
    s = max(ms, 0) // 1000
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def _cell(text: str) -> str:
    return _CELL.sub(r"\\\1", " ".join(text.split()))


def _url(base: str, link: str | None) -> str:
    return f"{base}{link}" if link else ""


def _quote(q: QuoteView, base: str) -> list[str]:
    body = [line.rstrip() for line in q.text.strip().splitlines()] or [""]
    body[0] = "“" + body[0]
    body[-1] += "”"
    lines = [f"> {line}" if line else ">" for line in body]
    who = q.attribution + (f", {_ms(q.start_ms)}" if q.start_ms is not None else "")
    if q.removed:
        who += " (since removed from the project)"
    label = f"[{q.source.label}]({_url(base, q.link)})" if q.source and q.link else (
        f"[{q.source.label}]" if q.source else "")
    lines.append(">")
    lines.append(f"> — {who}" + (f" {label}" if label else ""))
    return lines + [""]


def _finding(fv: FindingView, base: str) -> list[str]:
    out = [f"### {fv.n}. {fv.f.title}", ""]
    if fv.f.body:
        out += [fv.f.body.strip(), ""]
    if fv.supports:
        out += [f"*Evidence: {fv.support_spread.label}*", ""]
        for q in fv.supports:
            out += _quote(q, base)
    if fv.contradicts:
        out += [f"*Against this finding: {fv.against_spread.label}*", ""]
        for q in fv.contradicts:
            out += _quote(q, base)
    return out


def render(rv: ReportView, project_name: str, base_url: str, made: datetime | None = None, brand=None) -> str:
    """``brand`` (app/report_branding.py): its footer line goes under the head. Markdown has no place for the logo
    or colour."""
    r = rv.report
    base = base_url.rstrip("/")
    made = made or datetime.now()
    out = [f"# {r.title}", "", f"Research report · {project_name} · {_day(made.date())}", ""]
    if brand and brand.footer:
        out += [f"*{_inline(brand.footer)}*", ""]
    if rv.total.highlights:
        out += [f"**{rv.total.label}**" + (f" — {rv.total.note}" if rv.total.note else ""), ""]
    for name, text in (("Summary", r.summary), ("Objectives", r.objectives)):
        if text:
            out += [f"## {name}", "", text.strip(), ""]
    if rv.participants:
        out += ["## Participants", "", "| Participant | Interviews | Quotes |", "| --- | --- | ---: |"]
        out += [f"| {_cell(p.name or 'No name given')} | {_cell('; '.join(p.interviews))} | {p.quotes} |"
                for p in rv.participants]
        out.append("")
    if rv.findings:
        out += ["## Findings", ""]
        for fv in rv.findings:
            out += _finding(fv, base)
    if rv.quotes:
        out += ["## Quotes", ""]
        for q in rv.quotes:
            out += _quote(q, base)
    for name, text in (("Limitations", r.limitations), ("Recommendations", r.recommendations)):
        if text:
            out += [f"## {name}", "", text.strip(), ""]
    if rv.sources:
        out += ["## Sources", ""]
        for s in rv.sources:
            bits = ", ".join(b for b in (s.title, s.participant, _day(s.interview_date)) if b)
            link = f"{base}/p/{r.project_id}/t/{s.transcript_id}" if s.transcript_id else ""
            out.append(f"- **{s.label}** " + (f"[{bits}]({link})" if link else bits))
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def quote_with_source(text: str, attribution: str, start_ms: int | None) -> str:
    """What "Copy with source" puts on the clipboard, before the link (added in the browser from the page's address):
    the quote, then who said it, where and when."""
    who = attribution + (f", {_ms(start_ms)}" if start_ms is not None else "")
    return f"“{' '.join(text.split())}”\n— {who}"
