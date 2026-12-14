"""Quality gate for speech-to-text: transcribe the test set (tests/qc) and fail if it gets worse.

A failing test here blocks the release, like any other failing test (see .github/workflows/tests.yml).

What is measured, per speech model offered:
- word error rate (WER): the share of words wrong, missing or added, against what was said. Case,
  punctuation, "10"/"ten" and British/American spelling don't count (app/transcription/qc.py).
- speaker accuracy: the share of speech put under the right speaker, for the interviews (two- and
  three-person), and that the number of speakers found is the number who spoke.
- that the parts the model is unsure of are marked when the model gives confidence (Parakeet).

Limits, and why:
- all clips together: at most 3% WER. Measured Dec 2026: Whisper turbo 1.0%, Parakeet 1.6%. Good
  human transcription is around 4%; 3% leaves room for small model or library updates and still
  catches anything that matters (a broken chunking change took phone audio to 50%+).
- any one clip: at most 7% WER, unless only one word is wrong (one name on an 11-word clip is
  9%). Measured worst clip: 2.8% (Parakeet, phone-call copy).
- Whisper results differ between CPUs. On GitHub's runner, before repeats were removed
  (engine.drop_repeats), Whisper looped on three short questions and scored 7.5%.
- speakers: at least 95% of speech under the right speaker on every interview. Measured 98-100%.

The models are downloaded once (about 1.6 GB for both) into TRANSCRIBE_MODEL_DIR. Without the
speech libraries or the model files these tests are skipped, unless VAUNDRO_REQUIRE_QC=1 (set in
CI), which downloads the models and turns a skip into a failure.
Run them: VAUNDRO_REQUIRE_QC=1 TRANSCRIBE_MODEL_DIR=~/.cache/vaundro-models pytest tests/test_transcription_quality.py
"""
from __future__ import annotations

import json
import os
import tempfile
import wave
from pathlib import Path

import pytest

from app.transcription import qc

QC_DIR = Path(__file__).parent / "qc"
MAX_CORPUS_WER = 0.03
MAX_CLIP_WER = 0.07
MIN_SPEAKER_ACCURACY = 0.95
MODELS = [m for m in os.environ.get("VAUNDRO_QC_MODELS", "whisper-turbo,parakeet-v3").split(",") if m]
REQUIRE = os.environ.get("VAUNDRO_REQUIRE_QC") == "1"
INTERVIEWS = ["interview-onboarding", "interview-pricing", "interview-clinic", "interview-team"]
READ_SPEECH = ["librispeech-0", "librispeech-1", "librispeech-8k"]


# --- the scoring itself (always runs) -----------------------------------------------------

def test_wer_counts_real_mistakes_only():
    assert qc.wer("We pay 10 dollars per seat, honestly.", "we pay ten dollars per seat honestly") == 0
    assert qc.wer("The colour of the organisation", "the color of the organization") == 0
    assert qc.wer("one two three four", "one two four") == 0.25          # a missing word
    assert qc.wer("one two three four", "one too three four five") == 0.5  # a wrong word and an added word
    assert qc.corpus_wer([("a b c d", "a b c d"), ("e f", "e x")]) == pytest.approx(1 / 6)


def test_speaker_accuracy_ignores_label_names():
    ref = [{"speaker": "A", "start": 0, "end": 5}, {"speaker": "B", "start": 5, "end": 10}]
    hyp = [{"speaker": "Speaker 2", "start_ms": 0, "end_ms": 5000}, {"speaker": "Speaker 1", "start_ms": 5000, "end_ms": 10000}]
    assert qc.speaker_accuracy(ref, hyp) == 1.0
    hyp[1]["speaker"] = "Speaker 2"
    assert qc.speaker_accuracy(ref, hyp) == 0.5


# --- the gate (needs the speech libraries and models) --------------------------------------

def _skip_or_fail(why: str):
    if REQUIRE:
        pytest.fail(why + " (VAUNDRO_REQUIRE_QC=1)")
    pytest.skip(why)


def _model_dir() -> str:
    from app.config import get_settings
    return os.path.expanduser(os.environ.get("TRANSCRIBE_MODEL_DIR") or get_settings().transcribe_model_dir)


def _degraded(name: str, kind: str, workdir: str) -> str:
    """A noisy or phone-call copy of a clip, made the same way every time."""
    import numpy as np
    from app.transcription.engine import decode_audio

    x = decode_audio(str(QC_DIR / f"{name}.flac"))
    sr = 16000
    rng = np.random.default_rng(7 + INTERVIEWS.index(name))
    if kind == "noisy":  # pink-ish noise plus mains hum, 10 dB below the voices
        w = rng.standard_normal(len(x)).astype(np.float32)
        pink = np.cumsum(w)
        pink -= np.convolve(pink, np.ones(200) / 200, mode="same")
        pink /= np.abs(pink).max()
        n = pink + 0.3 * np.sin(2 * np.pi * 50 * np.arange(len(x)) / sr).astype(np.float32)
        p_s = np.mean(x[np.abs(x) > 0.01] ** 2)
        y = x + n * np.sqrt(p_s / (np.mean(n ** 2) * 10))
        y = y / max(1.0, float(np.abs(y).max()))
        out_sr = sr
    else:  # phone line: 8 kHz, 300-3400 Hz, 8-bit mu-law
        t8 = np.arange(0, len(x) / sr, 1 / 8000)
        y = np.interp(t8, np.arange(len(x)) / sr, x)
        spec = np.fft.rfft(y)
        f = np.fft.rfftfreq(len(y), 1 / 8000)
        spec[(f < 300) | (f > 3400)] = 0
        y = np.fft.irfft(spec, len(y))
        mu = 255
        q = np.sign(y) * np.log1p(mu * np.abs(np.clip(y, -1, 1))) / np.log1p(mu)
        q = np.round(q * 127) / 127
        y = np.sign(q) * ((1 + mu) ** np.abs(q) - 1) / mu
        out_sr = 8000
    path = os.path.join(workdir, f"{name}-{kind}.wav")
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(out_sr)
        wf.writeframes((np.clip(y, -1, 1) * 32767).astype("<i2").tobytes())
    return path


def _clips(workdir: str) -> list[tuple[str, str, dict]]:
    out = []
    for name in INTERVIEWS:
        ref = json.loads((QC_DIR / f"{name}.json").read_text())
        out.append((name, str(QC_DIR / f"{name}.flac"), ref))
        for kind in ("noisy", "phone"):
            out.append((f"{name}-{kind}", _degraded(name, kind, workdir), ref))
    for name in READ_SPEECH:
        out.append((name, str(QC_DIR / f"{name}.flac"), json.loads((QC_DIR / f"{name}.json").read_text())))
    return out


@pytest.fixture(scope="module")
def clips():
    try:
        import av  # noqa: F401
        import numpy  # noqa: F401
        import sherpa_onnx  # noqa: F401
    except ImportError:
        _skip_or_fail('speech libraries not installed (pip install ".[transcribe]")')
    with tempfile.TemporaryDirectory() as d:
        yield _clips(d)


@pytest.mark.parametrize("model", MODELS)
def test_transcription_quality(model, clips):
    from app.transcription import models as mdl
    from app.transcription.engine import Transcriber, decode_audio

    needed = [model, "silero-vad", "pyannote-seg-3.0", "speaker-embedding"]
    if not REQUIRE and not all(mdl.is_downloaded(n, _model_dir()) for n in needed):
        pytest.skip(f"{model} files not downloaded (vaundro transcribe download --model {model})")
    tr = Transcriber(model, _model_dir(), threads=int(os.environ.get("TRANSCRIBE_THREADS", "4")), language="en")

    rows, pairs, problems = [], [], []
    for name, path, ref in clips:
        result = tr.transcribe(decode_audio(path))
        hyp = " ".join(p.text for p in result.parts)
        clip_wer = qc.wer(ref["text"], hyp)
        pairs.append((ref["text"], hyp))
        row = {"clip": name, "wer": round(clip_wer, 4), "words": len(qc.normalize(ref["text"]))}
        if clip_wer > 0.02:
            row["changes"] = qc.word_changes(ref["text"], hyp)
        wrong = sum(qc.edit_ops(qc.normalize(ref["text"]), qc.normalize(hyp)))
        if clip_wer > MAX_CLIP_WER and wrong > 1:
            problems.append(f"{name}: {clip_wer:.1%} of words wrong (limit {MAX_CLIP_WER:.0%})")
        if "turns" in ref:
            acc = qc.speaker_accuracy(ref["turns"], [{"speaker": p.speaker or "?", "start_ms": p.start_ms,
                                                       "end_ms": p.end_ms} for p in result.parts])
            row["speakers"] = round(acc, 4)
            if acc < MIN_SPEAKER_ACCURACY:
                problems.append(f"{name}: {acc:.0%} of speech under the right speaker (limit {MIN_SPEAKER_ACCURACY:.0%})")
            spoke = len({t["speaker"] for t in ref["turns"]})
            if result.speakers != spoke:
                problems.append(f"{name}: found {result.speakers} speakers, not {spoke}")
        if mdl.MODELS[model].kind == "transducer" and any(p.confidence is None for p in result.parts):
            problems.append(f"{name}: {model} should give a confidence for every part")
        rows.append(row)
    total = qc.corpus_wer(pairs)
    if total > MAX_CORPUS_WER:
        problems.append(f"all clips: {total:.2%} of words wrong (limit {MAX_CORPUS_WER:.0%})")
    _report(model, total, rows)
    assert not problems, "Transcription quality check failed:\n" + "\n".join(problems)


def _report(model: str, total: float, rows: list[dict]) -> None:
    lines = [f"### Transcription quality: {model}", "", f"All clips: **{total:.2%}** of words wrong "
             f"(limit {MAX_CORPUS_WER:.0%})", "", "| Clip | Words wrong | Right speaker |", "|---|---|---|"]
    lines += [f"| {r['clip']} | {r['wer']:.1%} | {'' if 'speakers' not in r else format(r['speakers'], '.0%')} |"
              for r in rows]
    for r in rows:
        if r.get("changes"):
            lines += ["", f"{r['clip']} (reference -> transcript):", ""]
            lines += [f"    {c}" for c in r["changes"][:15]]
    text = "\n".join(lines) + "\n"
    print("\n" + text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(text + "\n")
