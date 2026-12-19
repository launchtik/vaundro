"""Exports from call recorders and note-takers.

The sample files here are built from each tool's public help pages and API docs,
not from real exports (see the notes on each test). Replace them with real files
when we get some.
"""
import datetime as dt
import json
from pathlib import Path

import pytest

from app.importers.transcripts import TranscriptFormatError, parse_file, parse_text
from tests.helpers import make_docx, make_project

FIXTURES = Path(__file__).parent / "fixtures" / "recorders"


@pytest.mark.parametrize(("filename", "fmt", "speakers", "starts", "ends", "text"), [
    ("fireflies.json", "json", ["Sam Lee", "Ana Lima"], [480, 5200], [1900, 8750], "saved us time."),
    ("fireflies.csv", "csv", ["Sam Lee", "Ana Lima"], [480, 5200], [5200, None], "Mostly in spreadsheets, honestly."),
    ("fireflies.md", "text+speakers", ["Sam Lee", "Ana Lima"], [480, 5200], [5200, None], "saved us time."),
    ("fireflies-docx.txt", "text+speakers", ["Sam Lee", "Ana Lima"], [480, 5200], [5200, None], "saved us time."),
    ("fireflies.srt", "srt", ["Sam Lee", "Ana Lima"], [480, 5200], [1900, 8750], "saved us time."),
    ("grain.md", "text+speakers", ["Sam Lee", "Ana Lima"], [3000, 9125], [9125, None], "a whole afternoon."),
    ("grain-standard.md", "text+speakers", ["Sam Lee", "Ana Lima"], [3000, 9125], [9125, None], "saved us time."),
    ("grain.vtt", "vtt", ["Sam Lee", "Ana Lima"], [3000, 9125], [5500, 12_000], "saved us time."),
    ("grain.srt", "srt", ["Sam Lee", "Ana Lima"], [3000, 9125], [5500, 12_000], "saved us time."),
    ("otter.txt", "text+speakers", ["Sam Lee", "Ana Lima"], [3000, 9000], [9000, None], "a whole afternoon."),
    ("otter.srt", "srt", ["Sam Lee", "Ana Lima"], [3000, 9125], [5500, 12_000], "saved us time."),
    ("fathom.txt", "text+speakers", ["Sam Lee", "Ana Lima"], [3000, 9000], [9000, None], "saved us time."),
    ("fathom.json", "json", ["Sam Lee", "Ana Lima"], [3000, 9000], [9000, None], "saved us time."),
    ("tldv.txt", "text+speakers", ["Sam Lee", "Ana Lima"], [3250, 9125], [9125, None], "saved us time."),
    ("zoom.vtt", "vtt", ["Sam Lee", "Ana Lima"], [3000, 9125], [5500, 12_000], "a whole afternoon."),
    ("google-meet.txt", "text+speakers", ["Sam Lee", "Ana Lima", "Sam Lee"], [0, None, 300_000],
     [None, None, None], "What changed?"),
    ("google-meet-short.txt", "text+speakers", ["Ana Lima"], [0], [None], "moved our interviews on Friday."),
])
def test_recorder_download(filename, fmt, speakers, starts, ends, text):
    data = (FIXTURES / filename).read_bytes()
    if filename == "fireflies-docx.txt":
        data = make_docx(data.decode().splitlines())
        filename = "fireflies.docx"
    parsed = parse_file(filename, data)
    segments = [s for s in parsed.segments if s["speaker"]]
    assert parsed.fmt == fmt
    assert [(s["speaker"], s["start_ms"], s["end_ms"]) for s in segments] == list(zip(speakers, starts, ends))
    assert parsed.body.endswith(text)
    for seg in parsed.segments:
        start = seg["offset"]
        line = f"{seg['speaker']}: {seg['text']}" if seg["speaker"] else seg["text"]
        assert parsed.body[start:start + seg["length"]] == line
    if filename == "grain.md":
        assert "send the pricing sheet" not in parsed.body
        assert parsed.title == "Weekly sync with Acme" and parsed.interview_date == dt.date(2026, 12, 3)


@pytest.mark.parametrize("fixture", ["grain-standard.md", "otter.txt", "google-meet.txt"])
def test_recorder_docx(fixture):
    text = (FIXTURES / fixture).read_text(encoding="utf-8")
    expected = parse_file(fixture, text.encode())
    parsed = parse_file(f"{Path(fixture).stem}.docx", make_docx(text.splitlines()))
    assert parsed == expected


@pytest.mark.parametrize("fixture", ["fathom.txt", "tldv.txt"])
def test_recorder_clipboard(fixture):
    data = (FIXTURES / fixture).read_bytes()
    assert parse_text(data.decode()) == parse_file(fixture, data)


def test_unknown_recorder_file_lists_supported_formats():
    with pytest.raises(TranscriptFormatError, match=r"supported formats: .*\.vtt.*\.txt.*\.csv"):
        parse_file("unknown.bin", b"unknown")


# --- Fireflies: JSON and CSV downloads --------------------------------------------------------
# Fireflies' help centre lists PDF, DOCX, SRT, CSV, JSON and MD downloads but does not describe the
# files. The JSON below follows its public API schema (title, date, sentences[] with speaker_name,
# text, start_time and end_time in seconds). Unverified against a real download.
FIREFLIES = {
    "id": "abc123",
    "title": "Acme onboarding interview",
    "date": "2026-12-03T05:00:00.000Z",
    "duration": 32,
    "participants": ["ana@acme.example", "sam@vaundro.example"],
    "speakers": [{"id": 0, "name": "Ana Lima"}, {"id": 1, "name": "Sam Lee"}],
    "sentences": [
        {"index": 0, "speaker_name": "Sam Lee", "speaker_id": 1, "text": "Thanks for joining.", "raw_text": "thanks for joining",
         "start_time": 0.48, "end_time": 1.9},
        {"index": 1, "speaker_name": "Sam Lee", "speaker_id": 1, "text": "How do you run interviews today?",
         "raw_text": "how do you run interviews today", "start_time": 2.1, "end_time": 4.0},
        {"index": 2, "speaker_name": "Ana Lima", "speaker_id": 0, "text": "Mostly in spreadsheets, honestly.",
         "raw_text": "mostly in spreadsheets honestly", "start_time": 5.2, "end_time": 8.75},
    ],
}


def test_fireflies_json():
    p = parse_file("Acme onboarding interview.json", json.dumps(FIREFLIES).encode())
    assert p.fmt == "json"
    assert p.body == "Sam Lee: Thanks for joining. How do you run interviews today?\nAna Lima: Mostly in spreadsheets, honestly."
    assert p.segments[0]["start_ms"] == 480 and p.segments[0]["end_ms"] == 4000
    assert p.segments[1]["start_ms"] == 5200
    assert p.title == "Acme onboarding interview"
    assert p.interview_date == dt.date(2026, 12, 3)


def test_fireflies_api_response_and_millisecond_date():
    # What the GraphQL API returns (and what scripts that "download from Fireflies" save): the transcript
    # inside data.transcript, with date as epoch milliseconds.
    doc = {"data": {"transcript": dict(FIREFLIES, date=1_764_738_000_000)}}
    p = parse_file("ff.json", json.dumps(doc).encode())
    assert p.title == "Acme onboarding interview" and p.interview_date == dt.date(2025, 12, 3)
    assert p.body.startswith("Sam Lee: Thanks")


def test_generic_json_lists():
    # A bare list with start/end in milliseconds, and nested speaker objects with word lists.
    ms = [{"speaker": "A", "start": 1000, "end": 2000, "text": "Hi."},
          {"speaker": "B", "start": 95_000, "end": 97_500, "text": "Later."}]
    p = parse_file("call.json", json.dumps(ms).encode())
    assert [s["start_ms"] for s in p.segments] == [1000, 95_000] and p.segments[1]["end_ms"] == 97_500
    nested = {"utterances": [{"speaker": {"name": "Ana"}, "startMs": 1500, "words": [{"word": "Hello"}, {"word": "there"}]},
                             {"speaker": {"name": "Sam"}, "startMs": 3000, "words": ["Hi"]}]}
    p = parse_file("call.json", json.dumps(nested).encode())
    assert p.body == "Ana: Hello there\nSam: Hi" and p.segments[0]["start_ms"] == 1500
    assert p.segments[0]["end_ms"] == 3000  # filled from the next turn


def test_json_millisecond_guess_keeps_explicit_times():
    turns = [{"speaker": "Sam", "text": "Hi.", "timestamp": "00:00:05.250", "endMs": 6000},
             {"speaker": "Ana", "text": "Yes.", "start": 100_000, "end": 105_000},
             {"speaker": "Sam", "text": "Right.", "startSeconds": 120, "endSeconds": 122}]
    parsed = parse_file("call.json", json.dumps(turns).encode())
    assert [(s["start_ms"], s["end_ms"]) for s in parsed.segments] == [
        (5250, 6000), (100_000, 105_000), (120_000, 122_000),
    ]


def test_json_errors():
    with pytest.raises(TranscriptFormatError, match="not valid JSON"):
        parse_file("call.json", b"{nope")
    with pytest.raises(TranscriptFormatError, match="no transcript found"):
        parse_file("call.json", b'{"title": "x", "items": []}')


def test_fireflies_csv():
    # Column names guessed from the API schema and common spellings; unverified against a real download.
    csv_text = ("Speaker,Start Time,End Time,Text\n"
                "Sam Lee,00:00:00,00:00:04,Thanks for joining.\n"
                "Ana Lima,00:00:05,00:00:09,\"Mostly in spreadsheets, honestly.\"\n")
    p = parse_file("acme.csv", csv_text.encode())
    assert p.fmt == "csv"
    assert p.body == "Sam Lee: Thanks for joining.\nAna Lima: Mostly in spreadsheets, honestly."
    assert p.segments[1]["start_ms"] == 5000
    semi = "speaker_name;start_time;sentence\nSam;0.5;Hi\nAna;2;Hello\n"
    assert parse_file("a.csv", semi.encode()).segments[1]["start_ms"] == 2000


def test_csv_errors_point_to_the_right_place():
    with pytest.raises(TranscriptFormatError, match="Import from Dovetail"):
        parse_file("highlights.csv", b"Highlight,Tags,Source\nSlow,pain,call 1\n")
    with pytest.raises(TranscriptFormatError, match="no text column"):
        parse_file("a.csv", b"name,email\nAna,a@x.example\n")


def test_fireflies_markdown():
    # Fireflies' MD download, assumed layout: a title heading, then bold speaker lines with times.
    md = ("# Acme onboarding interview\n\nDate: Dec 3, 2026\n\n"
          "**Sam Lee** (00:00:00): Thanks for joining.\n\n**Ana Lima** (00:00:05): Mostly in spreadsheets.\n")
    p = parse_file("acme.md", md.encode())
    assert p.fmt == "text+speakers"
    assert p.body.splitlines()[-2:] == ["Sam Lee: Thanks for joining.", "Ana Lima: Mostly in spreadsheets."]
    assert p.title == "Acme onboarding interview" and p.interview_date == dt.date(2026, 12, 3)


# --- Grain: "MD - Best for AI" ------------------------------------------------------------------
# Grain's help page says the file starts with the meeting's title, date, length and a link, then
# participants and earlier action items, then a speaker-labelled, timestamped transcript. It shows no
# example lines, so the layout below is a guess.
GRAIN_MD = """---
title: Weekly sync with Acme
date: 2026-12-03
---
# Weekly sync with Acme

- **Date:** December 3, 2026
- **Length:** 32 minutes
- **Recording:** [Open in Grain](https://grain.example/share/abc)

## Participants
- **Ana Lima**: Head of Operations, Acme (met 3 times)
- **Sam Lee**: Researcher

## Previous action items
- Sam: send the pricing sheet

## Transcript

**Sam Lee** [00:00:03]: Thanks for joining again.

**Ana Lima** [00:00:09]: Happy to. The new export saved us a lot of time.
It used to take a whole afternoon.

**Sam Lee** [00:00:21]: What changed?
"""


def test_grain_markdown_header_is_metadata():
    p = parse_file("weekly-sync.md", GRAIN_MD.encode())
    assert p.fmt == "text+speakers"
    assert p.body.splitlines() == [
        "Sam Lee: Thanks for joining again.",
        "Ana Lima: Happy to. The new export saved us a lot of time. It used to take a whole afternoon.",
        "Sam Lee: What changed?"]
    assert [s["start_ms"] for s in p.segments] == [3000, 9000, 21000]
    assert p.title == "Weekly sync with Acme" and p.interview_date == dt.date(2026, 12, 3)


# --- Microsoft Teams ---------------------------------------------------------------------------
# Teams offers .docx and .vtt. Older files (and Stream) write unpadded cue times like 0:0:0.0 and put
# the speaker on its own line; current .docx files use "Name   0:03" headers.


def test_teams_unpadded_vtt():
    vtt = ("WEBVTT\n\n0:0:0.0 --> 0:0:5.270\n<v Jane Doe>Hello, thanks for making time.</v>\n\n"
           "0:0:5.270 --> 0:0:9.80\n<v Sam Lee>Of course.</v>\n")
    p = parse_text(vtt)
    assert p.body == "Jane Doe: Hello, thanks for making time.\nSam Lee: Of course."
    assert p.segments[0]["end_ms"] == 5270 and p.segments[1]["end_ms"] == 9800


def test_teams_docx_arrow_layout():
    data = make_docx(["0:0:0.0 --> 0:0:5.270", "Jane Doe", "Hello.",
                      "0:0:5.270 --> 0:0:8.10", "Sam Lee", "Okay.",
                      "0:0:8.10 --> 0:0:12.0", "Jane Doe", "Okay.",
                      "0:0:12.0 --> 0:0:14.0", "Okay.", "Sounds good.",
                      "0:0:14.0 --> 0:0:20.0", "Jane Doe", "Nobody could ever find who started transcription.",
                      "Sam Lee stopped transcription"])
    p = parse_file("Interview.docx", data)
    assert p.fmt == "vtt"
    # "Okay." opens a cue twice but ends in a full stop, so it stays speech.
    assert p.body.splitlines() == ["Jane Doe: Hello.", "Sam Lee: Okay.", "Jane Doe: Okay.", "Okay. Sounds good.",
                                   "Jane Doe: Nobody could ever find who started transcription."]
    assert p.segments[1]["start_ms"] == 5270


def test_teams_docx_headers_and_notices():
    data = make_docx(["Interview with Jane", "December 3, 2026, 10:00AM", "35m 12s",
                      "Sam Lee started transcription",
                      "Jane Doe   0:03", "We tried three tools last year.",
                      "Sam Lee   0:41", "Why did they not stick?",
                      "Sam Lee stopped transcription"])
    p = parse_file("Interview with Jane.docx", data)
    assert "started transcription" not in p.body and "stopped transcription" not in p.body
    assert p.body.splitlines()[-2:] == ["Jane Doe: We tried three tools last year.", "Sam Lee: Why did they not stick?"]
    assert p.interview_date == dt.date(2026, 12, 3)
    assert p.title is None  # a plain first line is not trusted as a title; the file name is used


def test_teams_copy_paste():
    # Layout as described by another open-source importer; unverified against a real paste.
    text = ("JD\nJane Doe\n0 minutes 3 seconds0:03\nJane Doe 0 minutes 3 seconds\nWe tried three tools last year.\n"
            "SL\nSam Lee\n1 minute1:00\nSam Lee 1 minute\nWhy did they not stick?\n")
    p = parse_text(text)
    assert p.body == "Jane Doe: We tried three tools last year.\nSam Lee: Why did they not stick?"
    assert [s["start_ms"] for s in p.segments] == [3000, 60000]


def test_spoken_minutes_in_speech_stay_speech():
    text = "Jane: wait 30 seconds\nSam: Sure, 10 minutes is fine."
    assert parse_text(text).body == text


# --- Google Meet, Zoom, Otter, tl;dv, Fathom -----------------------------------------------------


def test_meet_transcript_doc():
    # Meet saves a Google Doc in the organizer's Drive; downloaded as .docx or .txt.
    text = ("Weekly sync (2026-12-03 10:02 GMT+9) - Transcript\n\nAttendees\n\nAna Lima, Sam Lee\n\nTranscript\n\n"
            "00:00:00\n\nSam Lee: Thanks for joining.\nAna Lima: Happy to.\n\n00:05:00\n\nSam Lee: Next question.\n")
    p = parse_file("Weekly sync - Transcript.txt", text.encode())
    assert p.body.splitlines() == ["Sam Lee: Thanks for joining.", "Ana Lima: Happy to.", "Sam Lee: Next question."]
    assert p.title == "Weekly sync" and p.interview_date == dt.date(2026, 12, 3)
    assert p.segments[2]["start_ms"] == 300_000


def test_zoom_vtt():
    vtt = ("WEBVTT\n\n1\n00:00:01.020 --> 00:00:04.110\nAna Lima: We run about twelve interviews a month.\n\n"
           "2\n00:00:04.500 --> 00:00:06.000\nSam Lee: And then?\n")
    p = parse_file("GMT20261203-010000_Recording.transcript.vtt", vtt.encode())
    assert p.body == "Ana Lima: We run about twelve interviews a month.\nSam Lee: And then?"


def test_header_lines_are_not_speakers():
    text = "Title: Call with Dana\nDate: 2026-12-01\nDana: The export is slow.\nInterviewer: How slow?"
    p = parse_text(text)
    assert [s["speaker"] for s in p.segments] == [None, None, "Dana", "Interviewer"]
    assert p.title == "Call with Dana" and p.interview_date == dt.date(2026, 12, 1)


# --- Upload end to end --------------------------------------------------------------------------


def test_upload_uses_title_and_date_from_the_file(client):
    _, proj = make_project(client)
    files = [("files", ("ff.json", json.dumps(FIREFLIES).encode(), "application/json")),
             ("files", ("notes.csv", b"Speaker,Text\nAna,Hi\nSam,Hello\n", "text/csv"))]
    res = client.post(f"/api/v1/projects/{proj['id']}/transcripts/upload-batch", files=files).json()
    assert [r["format"] for r in res] == ["json", "csv"]
    first = res[0]["transcript"]
    assert first["title"] == "Acme onboarding interview" and first["interview_date"] == "2026-12-03"
    assert res[1]["transcript"]["title"] == "Notes"
    # A title typed by the user still wins.
    one = client.post(f"/api/v1/projects/{proj['id']}/transcripts/upload",
                      files={"file": ("ff.json", json.dumps(FIREFLIES).encode())}, data={"title": "Ana, Dec", "allow_duplicate": "true"}).json()
    assert one["title"] == "Ana, Dec"


def test_unpunctuated_auto_captions_keep_their_words():
    """A repeated first line in auto-captions ("and then we") is speech, not a speaker; "[laughs]" is a sound."""
    srt = ("1\n00:00:01,000 --> 00:00:02,000\nand then we\ntried the export\n\n"
           "2\n00:00:03,000 --> 00:00:04,000\nit was slow\nreally slow\n\n"
           "3\n00:00:05,000 --> 00:00:06,000\nand then we\ngave up on it\n\n"
           "4\n00:00:07,000 --> 00:00:08,000\n[laughs] yeah that was painful\n")
    p = parse_file("captions.srt", srt.encode())
    assert "and then we tried the export" in p.body and "[laughs] yeah that was painful" in p.body
    assert {s["speaker"] for s in p.segments} == {None}
