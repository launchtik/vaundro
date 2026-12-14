"""Speech-to-text on this server: audio in, timestamped speaker turns out.

Runs open models through sherpa-onnx (ONNX Runtime on the CPU, no PyTorch, no GPU):

- voice activity detection: Silero VAD
- speaker turns: pyannote segmentation 3.0 + a speaker-embedding model, clustered
- speech-to-text: NVIDIA Parakeet TDT 0.6B v3 (25 European languages, fast, word confidence)
  or OpenAI Whisper (99 languages incl. Korean, slower, no confidence scores)

Nothing here talks to the network except `models.ensure_model`, which downloads model files
once from the sherpa-onnx GitHub releases. The audio never leaves the machine.

Optional dependency: `pip install vaundro[transcribe]` (sherpa-onnx, av, numpy).
"""
from __future__ import annotations

import logging
import math
import re
import zlib
from dataclasses import dataclass, field
from typing import Callable

from app.transcription import models as mdl

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
# A word whose probability is below this is marked for checking (Parakeet only).
LOW_WORD_PROB = 0.5
# A part whose mean word probability is below this is marked for checking.
LOW_PART_CONFIDENCE = 0.80

Progress = Callable[[str, float], None]   # (stage, 0..1)


class TranscriptionError(Exception):
    """A problem with the recording itself (no audio track, unreadable, too long). Shown to the user."""


@dataclass
class Part:
    """A stretch of one speaker's speech, with its own timing and confidence."""
    start_ms: int
    end_ms: int
    speaker: str | None
    text: str
    confidence: float | None = None          # mean word probability, None when the model gives none
    low_words: list[tuple[int, int]] = field(default_factory=list)  # (start, end) char spans in text
    flags: list[str] = field(default_factory=list)  # why this part should be checked


@dataclass
class Result:
    parts: list[Part]
    duration_s: float
    model: str
    language: str | None
    speakers: int


# --- audio ---------------------------------------------------------------------------------

def decode_audio(path: str, max_seconds: float | None = None):
    """Any audio or video file ffmpeg can read -> mono float32 at 16 kHz (numpy array)."""
    import av
    import numpy as np

    try:
        container = av.open(path)
    except (av.error.FFmpegError, OSError) as e:  # type: ignore[attr-defined]
        raise TranscriptionError("This file isn't an audio or video recording Vaundro can read.") from e
    with container:
        streams = [s for s in container.streams if s.type == "audio"]
        if not streams:
            raise TranscriptionError("This file has no sound track.")
        stream = streams[0]
        duration = float(stream.duration * stream.time_base) if stream.duration and stream.time_base else None
        if duration is None and container.duration:
            duration = container.duration / 1_000_000
        if max_seconds and duration and duration > max_seconds + 1:
            raise TranscriptionError(f"The recording is {_fmt_dur(duration)} long; the limit on this server is "
                                     f"{_fmt_dur(max_seconds)}.")
        resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
        chunks = []
        total = 0
        limit = int((max_seconds + 1) * SAMPLE_RATE) if max_seconds else None
        try:
            for frame in container.decode(stream):
                for out in resampler.resample(frame):
                    a = out.to_ndarray().reshape(-1)
                    chunks.append(a)
                    total += len(a)
                if limit and total > limit:
                    raise TranscriptionError(f"The recording is longer than the limit on this server "
                                             f"({_fmt_dur(max_seconds)}).")
            for out in resampler.resample(None):
                chunks.append(out.to_ndarray().reshape(-1))
        except av.error.FFmpegError as e:  # type: ignore[attr-defined]
            if not chunks:
                raise TranscriptionError("The sound track in this file couldn't be read.") from e
            log.warning("decode stopped early: %s", e)  # keep what was readable
    audio = np.concatenate(chunks).astype(np.float32) if chunks else np.zeros(0, dtype=np.float32)
    if len(audio) < SAMPLE_RATE // 2:
        raise TranscriptionError("The recording is too short or silent.")
    return audio


def _fmt_dur(seconds: float) -> str:
    m = int(round(seconds / 60))
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{max(m, 1)} min"


# --- pipeline ------------------------------------------------------------------------------

class Transcriber:
    """Loads the models once; `transcribe` can then be called for many files (one at a time)."""

    def __init__(self, model: str, model_dir: str, *, threads: int = 2, diarize: bool = True,
                 language: str = "", max_chunk_s: float = 28.0):
        import sherpa_onnx as so

        self.spec = mdl.MODELS[model]
        self.model = model
        self.threads = threads
        self.language = language
        self.max_chunk_s = max_chunk_s
        root = mdl.ensure_model(model, model_dir)
        self.recognizer = self.spec.make_recognizer(so, root, threads=threads, language=language)
        vad_path = mdl.ensure_model("silero-vad", model_dir)
        self._vad_path = vad_path
        self.diarizer = None
        if diarize:
            seg = mdl.ensure_model("pyannote-seg-3.0", model_dir)
            emb = mdl.ensure_model("speaker-embedding", model_dir)
            cfg = so.OfflineSpeakerDiarizationConfig(
                segmentation=so.OfflineSpeakerSegmentationModelConfig(
                    pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(model=seg), num_threads=threads),
                embedding=so.SpeakerEmbeddingExtractorConfig(model=emb, num_threads=threads),
                clustering=so.FastClusteringConfig(num_clusters=-1, threshold=0.75),
                min_duration_on=0.3, min_duration_off=0.5)
            if not cfg.validate():
                raise RuntimeError("speaker diarization config is invalid")
            self.diarizer = so.OfflineSpeakerDiarization(cfg)
            self.embedder = so.SpeakerEmbeddingExtractor(
                so.SpeakerEmbeddingExtractorConfig(model=emb, num_threads=threads))

    # -- stages --
    def speech_regions(self, audio) -> list[tuple[float, float]]:
        """Silero VAD -> [(start_s, end_s)] of speech, each at most max_chunk_s long."""
        import sherpa_onnx as so

        cfg = so.VadModelConfig()
        cfg.silero_vad.model = self._vad_path
        cfg.silero_vad.threshold = 0.4
        cfg.silero_vad.min_silence_duration = 0.4
        cfg.silero_vad.min_speech_duration = 0.2
        cfg.silero_vad.max_speech_duration = self.max_chunk_s
        cfg.sample_rate = SAMPLE_RATE
        cfg.num_threads = 1
        window = cfg.silero_vad.window_size
        vad = so.VoiceActivityDetector(cfg, buffer_size_in_seconds=self.max_chunk_s + 10)
        out: list[tuple[float, float]] = []

        def drain():
            while not vad.empty():
                s = vad.front
                out.append((s.start / SAMPLE_RATE, (s.start + len(s.samples)) / SAMPLE_RATE))
                vad.pop()

        for i in range(0, len(audio), window):
            vad.accept_waveform(audio[i:i + window])
            drain()
        vad.flush()
        drain()
        return out

    def speaker_turns(self, audio, on_progress: Progress | None = None) -> list[tuple[float, float, int]]:
        if not self.diarizer:
            return []

        def cb(done, total, _arg=None):
            if on_progress and total:
                on_progress("speakers", done / total)
            return 0

        result = self.diarizer.process(audio, callback=cb).sort_by_start_time()
        return [(s.start, s.end, s.speaker) for s in result]

    def recognize(self, samples) -> dict:
        stream = self.recognizer.create_stream()
        if self.spec.kind == "whisper":
            # sherpa-onnx stops Whisper at 6 tokens a second, which cuts off quick talkers mid-sentence
            # (seen on CI). Allow 10 a second for a piece of a second or more. A shorter piece gets
            # just 3 tokens: enough for "Let's", while more lets Whisper invent words after it
            # ("Let's do it."), measured on the phone-call clips.
            seconds = len(samples) / SAMPLE_RATE
            rate = 10 if seconds >= 1 else max(6, math.ceil(3 / max(seconds, 0.01)))
            stream.set_option("max_tokens_per_second", str(rate))
        stream.accept_waveform(SAMPLE_RATE, samples)
        self.recognizer.decode_stream(stream)
        r = stream.result
        out = {"text": r.text.strip(), "tokens": list(r.tokens), "timestamps": list(r.timestamps),
               "log_probs": list(r.ys_log_probs), "lang": getattr(r, "lang", "") or None,
               "seg_starts": list(getattr(r, "segment_timestamps", []) or []),
               "seg_texts": list(getattr(r, "segment_texts", []) or []), "repeats_removed": False}
        if self.spec.kind == "whisper":
            text, changed = drop_repeats(out["text"])
            if changed:
                # the sentence times no longer match the text: keep one sentence for the piece
                out.update(text=text, seg_starts=[0.0], seg_texts=[text], repeats_removed=True)
        return out

    def transcribe(self, audio, on_progress: Progress | None = None, num_speakers: int | None = None) -> Result:
        duration = len(audio) / SAMPLE_RATE
        if on_progress:
            on_progress("speech", 0.0)
        regions = self.speech_regions(audio)
        turns = self.speaker_turns(audio, on_progress) if regions else []
        regions = add_missed_speech(regions, turns, self.max_chunk_s)
        pieces = split_by_turns(regions, turns)
        if self.diarizer:
            pieces = self.relabel(audio, pieces, num_speakers)
        chunks = join_pieces(pieces, self.max_chunk_s)
        parts: list[Part] = []
        langs: dict[str, int] = {}
        for i, (start, end, spk) in enumerate(chunks):
            if on_progress:
                on_progress("words", i / max(len(chunks), 1))
            a = audio[int(start * SAMPLE_RATE):int(end * SAMPLE_RATE)]
            if len(a) < SAMPLE_RATE // 10:
                continue
            r = self.recognize(a)
            if r["lang"]:
                langs[r["lang"]] = langs.get(r["lang"], 0) + 1
            speaker = None if spk is None else f"Speaker {spk + 1}"
            parts.extend(to_parts(r, start, end, speaker))
        if on_progress:
            on_progress("words", 1.0)
        speakers = len({p.speaker for p in parts if p.speaker})
        if speakers <= 1:  # one voice: no point labelling every line
            for p in parts:
                p.speaker = None
        language = max(langs, key=langs.get) if langs else (self.language or None)
        return Result(parts=parts, duration_s=duration, model=self.model, language=language, speakers=speakers)


    def relabel(self, audio, pieces: list[tuple[float, float, int | None]],
                num_speakers: int | None = None) -> list[tuple[float, float, int | None]]:
        """Decide who speaks each piece from voice fingerprints.

        The segmentation model is good at finding where a turn changes, less good at telling
        voices apart on poor audio (phone calls). So each piece of speech gets a voice
        fingerprint (speaker embedding) and the pieces are grouped by how alike they sound.
        Pieces too short for a reliable fingerprint keep the segmentation model's answer,
        mapped onto the groups."""
        import numpy as np

        def embed(a, b):
            stream = self.embedder.create_stream()
            stream.accept_waveform(SAMPLE_RATE, audio[int(a * SAMPLE_RATE):int(b * SAMPLE_RATE)])
            stream.input_finished()
            v = np.array(self.embedder.compute(stream), dtype=np.float32)
            return v / (np.linalg.norm(v) or 1.0)

        idx = [i for i, (a, b, _) in enumerate(pieces) if b - a >= MIN_EMBED_S]
        if len(idx) < 2:
            return pieces
        vecs = np.stack([embed(*pieces[i][:2]) for i in idx])
        weights = np.array([pieces[i][1] - pieces[i][0] for i in idx])
        labels = cluster(vecs, weights, num_speakers=num_speakers)
        out = list(pieces)
        for i, lab in zip(idx, labels):
            out[i] = (pieces[i][0], pieces[i][1], int(lab))
        # short pieces: the group the segmentation model's speaker mostly fell into, else the nearest piece
        votes: dict[int | None, dict[int, float]] = {}
        for k, (i, lab) in enumerate(zip(idx, labels)):
            v = votes.setdefault(pieces[i][2], {})
            v[int(lab)] = v.get(int(lab), 0.0) + float(weights[k])
        done = set(idx)
        for i, (a, b, spk) in enumerate(pieces):
            if i in done:
                continue
            if spk in votes:
                out[i] = (a, b, max(votes[spk], key=votes[spk].get))
            else:
                j = min(idx, key=lambda k: abs(pieces[k][0] - a))
                out[i] = (a, b, out[j][2])
        return renumber(out)


# Shortest speech that gets its own voice fingerprint.
MIN_EMBED_S = 0.8
# How alike two groups of speech must sound (cosine similarity of their duration-weighted average
# fingerprints) to count as one person, for a recording whose pieces are on average 0.25 alike.
# Fingerprints of real voices on 1-3 s of speech are noisy: the same person scores about 0.5 against
# themselves and different people about 0.15 (titanet-small, measured Dec 2026). Synthetic voices
# score 0.9 against themselves, which is why an older bar of 0.6 (average linkage) passed the test set
# but split a real 3-person recording into 10 speakers.
SAME_SPEAKER_SIMILARITY = 0.5
# Raise the bar by 0.75 x how far the recording's pieces are, on average, more alike than 0.25.
# On a phone line or a heavily compressed file every voice sounds more alike, and a fixed bar joins
# everyone into one speaker.
SIMILARITY_ADAPT = 0.75
SIMILARITY_BAR_RANGE = (0.35, 0.75)
# ...but never above this share of sqrt(average similarity), roughly how alike one piece is to the
# rest of its own speaker's speech, so a one-person recording stays one speaker.
ONE_VOICE_SHARE = 0.87
# A group with less speech than this is almost always one person's voice that came out different
# for a moment (a laugh, a cough, a turn away from the microphone), so it joins the group it sounds
# most like: under 10% of all speech, with at least 3 s and at most 60 s as the cut-off. The same
# goes for a group of a single piece, however long: real speakers come back.
SMALL_GROUP_SHARE = 0.10
SMALL_GROUP_MIN_S = 3.0
SMALL_GROUP_MAX_S = 60.0
SMALL_GROUP_MIN_PIECES = 2


def cluster(vecs, weights, *, num_speakers: int | None = None, threshold: float | None = None):
    """Group unit vectors (voice fingerprints) into speakers. Returns one label per vector,
    0 for the group with the most speech.

    Centroid linkage: the two groups whose duration-weighted average fingerprints are most alike
    are joined first. A group's average gets steadier as it grows, so one person's noisy short
    pieces end up together even when they are not much alike two by two (average linkage keeps
    them apart). With num_speakers, joining stops at that many groups. Without it, joining stops
    when no two groups are alike enough (`similarity_bar`) and small groups are then folded in
    (`SMALL_GROUP_*`)."""
    import numpy as np

    vecs = np.asarray(vecs, dtype=np.float32)
    weights = np.asarray(weights, dtype=np.float64)
    n = len(vecs)
    if n == 0:
        return np.zeros(0, dtype=int)
    if threshold is None:
        threshold = similarity_bar(vecs)
    sums = vecs * weights[:, None].astype(np.float32)        # unnormalised group centroids
    size = weights.copy()
    alive = np.ones(n, dtype=bool)
    members = [[i] for i in range(n)]

    def unit(v):
        return v / (np.linalg.norm(v) or 1.0)

    sim = vecs @ vecs.T
    np.fill_diagonal(sim, -np.inf)

    def join(i, j):
        sums[i] += sums[j]
        size[i] += size[j]
        members[i] += members[j]
        members[j] = []
        alive[j] = False
        sim[j, :] = -np.inf
        sim[:, j] = -np.inf
        live = sums[alive]
        row = ((live @ unit(sums[i])) / np.maximum(np.linalg.norm(live, axis=1), 1e-12)).astype(np.float32)
        sim[i, alive] = row
        sim[alive, i] = row
        sim[i, i] = -np.inf

    groups = n
    while groups > 1:
        flat = int(np.argmax(sim))
        i, j = divmod(flat, n)
        if num_speakers:
            if groups <= num_speakers:
                break
        elif sim[i, j] < threshold:
            break
        join(i, j)
        groups -= 1

    if not num_speakers:
        small = max(SMALL_GROUP_MIN_S, min(SMALL_GROUP_SHARE * float(weights.sum()), SMALL_GROUP_MAX_S))
        while groups > 1:
            live = np.flatnonzero(alive)
            lone = [i for i in live if len(members[i]) < SMALL_GROUP_MIN_PIECES]
            k = int(lone[0]) if lone else int(live[np.argmin(size[live])])
            if not lone and size[k] >= small:
                break
            others = live[live != k]
            j = int(others[np.argmax(sim[k, others])])
            join(j, k)
            groups -= 1

    labels = np.zeros(n, dtype=int)
    order = sorted(np.flatnonzero(alive), key=lambda k: -size[k])
    for lab, k in enumerate(order):
        labels[members[k]] = lab
    return labels


def similarity_bar(vecs) -> float:
    """The similarity two groups need to count as one person, raised for recordings where every
    piece sounds alike (phone lines, heavy compression)."""
    import numpy as np

    n = len(vecs)
    if n < 2:
        return SAME_SPEAKER_SIMILARITY
    s = np.asarray(vecs, dtype=np.float32).sum(axis=0)
    # mean of the off-diagonal cosine similarities, without building the n x n matrix again
    mean = (float(s @ s) - n) / (n * (n - 1))
    lo, hi = SIMILARITY_BAR_RANGE
    bar = min(hi, max(lo, SAME_SPEAKER_SIMILARITY + SIMILARITY_ADAPT * (mean - 0.25)))
    # Everything sounding alike can also mean one person talking the whole time (ONE_VOICE_SHARE).
    return min(bar, ONE_VOICE_SHARE * max(mean, 0.0) ** 0.5)


def renumber(pieces: list[tuple[float, float, int | None]]) -> list[tuple[float, float, int | None]]:
    """Speaker 1 is whoever speaks first, Speaker 2 the next new voice, and so on."""
    seen: dict[int, int] = {}
    out = []
    for a, b, spk in pieces:
        if spk is not None and spk not in seen:
            seen[spk] = len(seen)
        out.append((a, b, None if spk is None else seen[spk]))
    return out


def add_missed_speech(regions: list[tuple[float, float]], turns: list[tuple[float, float, int]],
                      max_len: float, min_len: float = 0.3) -> list[tuple[float, float]]:
    """Speech the speaker model heard but the voice detector missed (it is less sure of itself on
    phone-quality audio) is added back, so no words are skipped."""
    out = list(regions)
    for ts, te, _ in turns:
        gaps = [(ts, te)]
        for rs, re_ in regions:
            nxt = []
            for a, b in gaps:
                if re_ <= a or rs >= b:
                    nxt.append((a, b))
                else:
                    if rs > a:
                        nxt.append((a, rs))
                    if re_ < b:
                        nxt.append((re_, b))
            gaps = nxt
        for a, b in gaps:
            if b - a < min_len:
                continue
            n = max(1, math.ceil((b - a) / max_len))
            step = (b - a) / n
            out.extend((a + k * step, a + (k + 1) * step) for k in range(n))
    return sorted(out)


def split_by_turns(regions: list[tuple[float, float]], turns: list[tuple[float, float, int]],
                   min_piece_s: float = 1.0) -> list[tuple[float, float, int | None]]:
    """Cut each speech region where a speaker turn begins or ends, unless a piece would be
    shorter than min_piece_s (then the region goes to whoever speaks most of it). Speech the
    speaker model did not cover goes to the nearest turn."""
    pieces: list[tuple[float, float, int | None]] = []
    for rs, re_ in regions:
        inner = sorted({t for ts, te, _ in turns for t in (ts, te) if rs + min_piece_s < t < re_ - min_piece_s})
        cuts = [rs]
        for t in inner:
            if t - cuts[-1] >= min_piece_s:
                cuts.append(t)
        cuts.append(re_)
        for a, b in zip(cuts, cuts[1:]):
            pieces.append((a, b, _main_speaker(turns, a, b)))
    return pieces


def _main_speaker(turns: list[tuple[float, float, int]], a: float, b: float) -> int | None:
    share: dict[int, float] = {}
    for ts, te, spk in turns:
        o = min(b, te) - max(a, ts)
        if o > 0:
            share[spk] = share.get(spk, 0.0) + o
    return max(share, key=share.get) if share else _speaker_at(turns, (a + b) / 2)


def plan_chunks(regions, turns, max_chunk_s: float):
    return join_pieces(split_by_turns(regions, turns), max_chunk_s)


def join_pieces(pieces: list[tuple[float, float, int | None]], max_chunk_s: float,
                max_gap_s: float = 1.2) -> list[tuple[float, float, int | None]]:
    """Join neighbouring pieces of the same speaker while they stay under max_chunk_s, so the
    model sees whole sentences; pad each chunk a little, since VAD cuts close to the sound."""
    chunks: list[list] = []
    for a, b, spk in pieces:
        last = chunks[-1] if chunks else None
        if last and last[2] == spk and a - last[1] <= max_gap_s and b - last[0] <= max_chunk_s:
            last[1] = b
        else:
            chunks.append([a, b, spk])
    # pad a little: VAD cuts close to the first and last sound
    out = []
    for i, (a, b, spk) in enumerate(chunks):
        lo = max(a - 0.15, chunks[i - 1][1] if i else 0.0)
        hi = min(b + 0.15, chunks[i + 1][0] if i + 1 < len(chunks) else b + 0.15)
        out.append((lo, hi, spk))
    return out


def _speaker_at(turns: list[tuple[float, float, int]], t: float) -> int | None:
    if not turns:
        return None
    best, dist = None, math.inf
    for ts, te, spk in turns:
        if ts <= t <= te:
            return spk
        d = min(abs(t - ts), abs(t - te))
        if d < dist:
            best, dist = spk, d
    return best


# --- turning model output into parts --------------------------------------------------------

_SENTENCE_END = re.compile(r"[.?!。？！]$")


def to_parts(r: dict, start: float, end: float, speaker: str | None) -> list[Part]:
    text = r["text"]
    if not text:
        return []
    if r["log_probs"] and r["timestamps"] and len(r["tokens"]) == len(r["log_probs"]):
        return _parts_from_tokens(r, start, end, speaker)
    # Whisper: sentence-level timestamps, no probabilities
    starts, texts = r["seg_starts"], [t.strip() for t in r["seg_texts"]]
    if not starts or len(starts) != len(texts):
        starts, texts = [0.0], [text]
    parts = []
    for i, (s, t) in enumerate(zip(starts, texts)):
        if not t:
            continue
        e = starts[i + 1] if i + 1 < len(starts) else end - start
        p = Part(int((start + s) * 1000), int((start + e) * 1000), speaker, t)
        p.flags = heuristic_flags(t, (e - s))
        if r.get("repeats_removed") and "repeated" not in p.flags:
            p.flags.insert(0, "repeated")
        parts.append(p)
    return parts


def _parts_from_tokens(r: dict, start: float, end: float, speaker: str | None) -> list[Part]:
    """Parakeet: one token per sub-word with a time and a log probability. Group into words,
    words into sentences; a word's probability is its least certain token's."""
    words: list[dict] = []
    for tok, ts, lp in zip(r["tokens"], r["timestamps"], r["log_probs"]):
        p = math.exp(min(lp, 0.0))
        new_word = tok.startswith((" ", "▁")) or not words
        piece = tok.replace("▁", " ")
        if new_word:
            words.append({"text": piece.strip(), "t": ts, "p": p})
        else:
            # punctuation and sub-word pieces join the previous word
            words[-1]["text"] += piece
            if piece.strip() and piece.strip()[0].isalnum():
                words[-1]["p"] = min(words[-1]["p"], p)
    words = [w for w in words if w["text"]]
    parts: list[Part] = []
    cur: list[dict] = []

    def close(next_t: float | None):
        if not cur:
            return
        s = cur[0]["t"]
        e = next_t if next_t is not None else end - start
        text, spans = "", []
        for w in cur:
            if text:
                text += " "
            if w["p"] < LOW_WORD_PROB and any(ch.isalnum() for ch in w["text"]):
                spans.append((len(text), len(text) + len(w["text"])))
            text += w["text"]
        conf = sum(w["p"] for w in cur) / len(cur)
        p = Part(int((start + s) * 1000), int((start + e) * 1000), speaker, text, round(conf, 3), spans)
        p.flags = heuristic_flags(text, e - s)
        if conf < LOW_PART_CONFIDENCE:
            p.flags.insert(0, "low_confidence")
        parts.append(p)
        cur.clear()

    for i, w in enumerate(words):
        cur.append(w)
        if _SENTENCE_END.search(w["text"]) and len(cur) >= 3:
            close(words[i + 1]["t"] if i + 1 < len(words) else None)
    close(None)
    return parts


def _word_key(w: str) -> str:
    return "".join(ch for ch in w.lower() if ch.isalnum())


def drop_repeats(text: str, min_words: int = 3) -> tuple[str, bool]:
    """Remove a run of words that Whisper repeats back to back ("did anyone push back did anyone
    push back did anyone"), a known failure of greedy decoding that ends only at the token limit.
    Keeps the first copy, drops the copies after it and a cut-off copy at the very end; when the
    loop starts over words said earlier in the piece, drops the first copy too.
    Repeats shorter than min_words are left alone, since people do say "no, no, no"."""
    words = text.split()
    keys = [_word_key(w) for w in words]
    changed = False
    i = 0
    while i < len(words):
        for k in range(min(len(words) - i, len(words)) // 2, min_words - 1, -1):
            unit = keys[i:i + k]
            if not all(unit) or keys[i + k:i + 2 * k] != unit:
                continue
            j = i + k
            while keys[j:j + k] == unit:
                j += k
            tail = keys[j:]
            if tail and len(tail) < k and unit[:len(tail)] == tail:
                j = len(words)  # the loop was cut off by the token limit mid-copy
            # A loop that starts over a sentence already said ("Did anyone push back on storing
            # audio? Did anyone push back on your company? Did anyone push back on your company?")
            # is invented from the first copy on; otherwise the first copy is what was said.
            restart = any(keys[p:p + min_words] == unit[:min_words] for p in range(i))
            keep = i if restart else i + k
            del words[keep:j]
            del keys[keep:j]
            changed = True
            break
        i += 1
    return " ".join(words), changed


def heuristic_flags(text: str, seconds: float) -> list[str]:
    """Signs that a stretch of text may not match what was said, for models without scores.

    - repeated: the same words over and over (a known Whisper failure on silence or music)
    - too_few_words: far fewer words than the time allows (words may be missing)
    - too_many_words: more words than anyone can say in that time (words may be invented)"""
    flags = []
    words = len(text.split())
    raw = text.encode()
    if len(raw) > 60 and len(raw) / max(len(zlib.compress(raw)), 1) > 2.4:
        flags.append("repeated")
    if seconds >= 4 and words / seconds < 0.6:
        flags.append("too_few_words")
    if seconds > 0.5 and words / seconds > 6.0 and words > 6:
        flags.append("too_many_words")
    return flags
