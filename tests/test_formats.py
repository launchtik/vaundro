import pytest

from app.importers.transcripts import TranscriptFormatError, parse_file, parse_text
from app.importers.vtt import parse_srt
from tests.helpers import make_docx

SRT = """1
00:00:01,000 --> 00:00:03,000
Interviewer: What did you try before?

2
00:00:03,500 --> 00:00:06,000
[Marco] Spreadsheets, mostly.

3
00:00:06,100 --> 00:00:08,000
[Marco] And a shared drive nobody opened.
"""


def test_srt_speakers_and_merge():
    body, segs = parse_srt(SRT, merge=True)
    assert body.splitlines() == ["Interviewer: What did you try before?",
                                 "Marco: Spreadsheets, mostly. And a shared drive nobody opened."]
    assert segs[1]["start_ms"] == 3500 and segs[1]["end_ms"] == 8000


def test_otter_style_headers():
    text = "Ana Lima  0:03\nWe run about twelve interviews a month.\nMost go nowhere.\n\nInterviewer  0:15\nWhy?\n"
    p = parse_text(text)
    assert p.fmt == "text+speakers"
    assert p.body == "Ana Lima: We run about twelve interviews a month. Most go nowhere.\nInterviewer: Why?"
    assert [s["start_ms"] for s in p.segments] == [3000, 15000]
    assert p.segments[0]["end_ms"] == 15000


def test_fathom_and_inline_timestamps():
    fathom = parse_text("0:00 - Joe Park\nHi there.\n0:05 - Interviewer\nThanks for joining.")
    assert fathom.body.splitlines()[0] == "Joe Park: Hi there."
    inline = parse_text("[00:01:02] Joe: First point.\n[00:01:09] Interviewer: Go on.")
    assert inline.segments[0]["start_ms"] == 62000 and inline.segments[1]["speaker"] == "Interviewer"


def test_meet_bare_time_then_name_colon():
    p = parse_text("00:00:00\nSam Ortiz: Hello.\n00:00:04\nInterviewer: Hi Sam.")
    assert p.fmt == "text+speakers" and p.segments[1]["start_ms"] == 4000


def test_plain_prose_stays_plain():
    prose = "We met on Tuesday. The customer said onboarding was slow.\nNote: follow up next week.\nThey liked the price."
    p = parse_text(prose)
    assert p.fmt == "text" and p.segments is None and p.body == prose


def test_docx_that_unpacks_too_large(monkeypatch):
    import app.importers.transcripts as transcripts
    data = make_docx(["Priya  0:01", "Search is the worst part."])
    monkeypatch.setattr(transcripts, "DOCX_MAX_UNPACKED", 1000)
    with pytest.raises(TranscriptFormatError, match="too large"):
        parse_file("call.docx", data)


def test_docx_with_speakers():
    data = make_docx(["Priya  0:01", "Search is the worst part.", "Interviewer  0:09", "Tell me more."])
    p = parse_file("call.docx", data)
    assert p.body.splitlines()[0] == "Priya: Search is the worst part."


def test_unsupported_and_empty():
    with pytest.raises(TranscriptFormatError, match="save as .docx"):
        parse_file("call.pdf", b"%PDF")
    with pytest.raises(TranscriptFormatError, match="empty"):
        parse_file("call.txt", b"   \n")
    with pytest.raises(TranscriptFormatError, match="UTF-8"):
        parse_file("call.txt", "café".encode("latin-1"))


def test_utf16_text():
    p = parse_file("call.txt", "Hello from Teams".encode("utf-16"))
    assert p.body == "Hello from Teams"


def test_title_from_filename():
    from app.services import title_from_filename as t
    assert t("01-hana-kim-bakery.vtt") == "Hana Kim Bakery"
    assert t("zoom_recording_2026-12-01.vtt") == "Zoom Recording 2026-12-01"
    assert t("Call with Dana (Acme).txt") == "Call with Dana (Acme)"
    assert t(".vtt") == "Transcript"


@pytest.mark.parametrize("name, text", [
    ("a.txt", "x" + "\n" * 100_000 + "x"),  # SRT sniffing over blank lines
    ("a.md", "x" + "[" * 100_000 + "x"),  # Markdown links
    ("a.vtt", "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v" + " " * 100_000 + "x\n"),  # voice tag
    ("a.vtt", "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n" + "<" * 100_000 + "\n"),  # other tags
    ("a.md", "---\nA" + " " * 100_000 + "B\n---\nhello there\n"),  # " - Transcript" title ending
    ("a.txt", "W " + "(1" * 50_000 + ") - Transcript\nhello\n"),  # "(date)" title ending
    ("a.txt", "Meeting\n0:03\nAna " + "1" * 100_000 + "\nhello\n"),  # Teams "1 minute" header
])
def test_crafted_text_parses_in_linear_time(name, text):
    """Each of these took minutes to hours at the 5 MB upload limit (quadratic regex backtracking), holding up
    every request meanwhile. 100k characters took seconds before; now milliseconds."""
    import time
    t = time.perf_counter()
    parse_file(name, text.encode())
    assert time.perf_counter() - t < 1.0
