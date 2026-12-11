from app.importers.vtt import parse_vtt

SAMPLE = """WEBVTT

1
00:00:01.000 --> 00:00:04.500
<v Interviewer>How do you store interview notes today?

2
00:00:05.000 --> 00:00:09.250
<v Priya>Honestly, a mess of Google Docs and a Notion page.

00:01:10.000 --> 00:01:12.000
Priya: Search is the worst part.
"""


def test_parse_vtt_speakers_times_offsets():
    body, segs = parse_vtt(SAMPLE)
    assert body.splitlines()[1] == "Priya: Honestly, a mess of Google Docs and a Notion page."
    assert [s["speaker"] for s in segs] == ["Interviewer", "Priya", "Priya"]
    assert segs[2]["start_ms"] == 70_000
    for s in segs:
        line = body[s["offset"]: s["offset"] + s["length"]]
        assert line.endswith(s["text"])
