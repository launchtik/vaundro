"""The speech models Vaundro can run, and where their files come from.

Files are downloaded once from the sherpa-onnx project's GitHub releases (Apache-2.0 code;
each model keeps its own licence, listed below) into TRANSCRIBE_MODEL_DIR, checked against a
SHA-256 pinned here, and reused after that. To run fully offline, copy that folder from
another machine (`vaundro transcribe download` fills it).
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tarfile
import tempfile
import urllib.request
from dataclasses import dataclass, field
from typing import Callable

log = logging.getLogger(__name__)

RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"


@dataclass(frozen=True)
class ModelSpec:
    name: str
    url: str
    sha256: str
    size_mb: int                       # download size
    files: dict[str, str] = field(default_factory=dict)  # role -> path inside the archive (or "" for a bare file)
    kind: str = "file"                 # file | whisper | transducer
    label: str = ""
    languages: str = ""
    licence: str = ""
    ram_mb: int = 0                    # rough peak memory while transcribing

    def make_recognizer(self, so, root: str, *, threads: int, language: str = ""):
        p = {k: os.path.join(root, os.path.basename(v)) for k, v in self.files.items()}
        if self.kind == "whisper":
            return so.OfflineRecognizer.from_whisper(
                encoder=p["encoder"], decoder=p["decoder"], tokens=p["tokens"], language=language,
                num_threads=threads, enable_segment_timestamps=True, tail_paddings=-1)
        if self.kind == "transducer":
            return so.OfflineRecognizer.from_transducer(
                encoder=p["encoder"], decoder=p["decoder"], joiner=p["joiner"], tokens=p["tokens"],
                num_threads=threads, model_type="nemo_transducer")
        raise ValueError(f"{self.name} is not a speech-to-text model")


MODELS: dict[str, ModelSpec] = {m.name: m for m in [
    ModelSpec(
        name="parakeet-v3", kind="transducer", size_mb=488, ram_mb=1500,
        url=f"{RELEASES}/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2",
        # The release file was rebuilt upstream on 14 Dec 2026 (same files, new archive). This is
        # the new archive's hash; the model was checked against the QC clips before pinning it.
        sha256="a2bc508667e1016024d4a335627c1f3d866a0b9e70a2279fed299b18e756e3d1",
        files={"encoder": "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/encoder.int8.onnx",
               "decoder": "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/decoder.int8.onnx",
               "joiner": "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/joiner.int8.onnx",
               "tokens": "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/tokens.txt"},
        label="Parakeet TDT 0.6B v3 (NVIDIA)",
        languages="English and 24 other European languages",
        licence="CC-BY-4.0"),
    ModelSpec(
        name="whisper-turbo", kind="whisper", size_mb=564, ram_mb=2200,
        url=f"{RELEASES}/asr-models/sherpa-onnx-whisper-turbo.tar.bz2",
        sha256="b11acbbcd660b44a8e0df33724feb5aaa709cf65668f2823d59f656312544f22",
        files={"encoder": "sherpa-onnx-whisper-turbo/turbo-encoder.int8.onnx",
               "decoder": "sherpa-onnx-whisper-turbo/turbo-decoder.int8.onnx",
               "tokens": "sherpa-onnx-whisper-turbo/turbo-tokens.txt"},
        label="Whisper large-v3-turbo (OpenAI)",
        languages="99 languages, including Korean, Japanese and Chinese",
        licence="MIT"),
    ModelSpec(
        name="whisper-small", kind="whisper", size_mb=639, ram_mb=1200,
        url=f"{RELEASES}/asr-models/sherpa-onnx-whisper-small.tar.bz2",
        sha256="486a46afbb7ba798507190ffe02fea2dd726049af212e774537efac6afb210a6",
        files={"encoder": "sherpa-onnx-whisper-small/small-encoder.int8.onnx",
               "decoder": "sherpa-onnx-whisper-small/small-decoder.int8.onnx",
               "tokens": "sherpa-onnx-whisper-small/small-tokens.txt"},
        label="Whisper small (OpenAI)",
        languages="99 languages (less accurate than turbo)",
        licence="MIT"),
    # helpers used by every model
    ModelSpec(
        name="silero-vad", size_mb=1,
        url=f"{RELEASES}/asr-models/silero_vad.onnx",
        sha256="9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6",
        files={"model": ""}, label="Silero VAD", licence="MIT"),
    ModelSpec(
        name="pyannote-seg-3.0", size_mb=7,
        url=f"{RELEASES}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
        sha256="24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488",
        files={"model": "sherpa-onnx-pyannote-segmentation-3-0/model.int8.onnx"},
        label="pyannote segmentation 3.0", licence="MIT"),
    ModelSpec(
        name="speaker-embedding", size_mb=40,
        url=f"{RELEASES}/speaker-recongition-models/nemo_en_titanet_small.onnx",
        sha256="ad4a1802485d8b34c722d2a9d04249662f2ece5d28a7a039063ca22f515a789e",
        files={"model": ""}, label="NVIDIA TitaNet small", licence="CC-BY-4.0"),
]}

SPEECH_MODELS = [m for m in MODELS.values() if m.kind != "file"]


class ModelUnavailable(RuntimeError):
    """A model's files couldn't be downloaded, or what was downloaded isn't the pinned file."""


def needed(model: str, diarize: bool) -> list[str]:
    """Every model a transcription with this speech model loads."""
    return [model, "silero-vad"] + (["pyannote-seg-3.0", "speaker-embedding"] if diarize else [])


def missing_mb(names: list[str], model_dir: str) -> int:
    """Download size, in MB, of the models in `names` that aren't on disk yet."""
    return sum(MODELS[n].size_mb for n in names if not is_downloaded(n, model_dir))


def model_root(name: str, model_dir: str) -> str:
    return os.path.join(model_dir, name)


def is_downloaded(name: str, model_dir: str) -> bool:
    spec = MODELS[name]
    root = model_root(name, model_dir)
    return all(os.path.exists(os.path.join(root, os.path.basename(p) or _bare_name(spec)))
               for p in spec.files.values())


def _bare_name(spec: ModelSpec) -> str:
    return spec.url.rsplit("/", 1)[-1]


def ensure_model(name: str, model_dir: str, *, on_progress: Callable[[float], None] | None = None) -> str:
    """Path of the model's folder (several files) or file (one file). Downloads it if missing."""
    spec = MODELS[name]
    root = model_root(name, model_dir)
    single = list(spec.files.values()) == [""]
    only = list(spec.files.values())
    target = os.path.join(root, os.path.basename(only[0]) or _bare_name(spec)) if len(only) == 1 else root
    if is_downloaded(name, model_dir):
        return target
    os.makedirs(model_dir, exist_ok=True)
    log.info("downloading %s (%d MB) from %s", name, spec.size_mb, spec.url)
    tmp_dir = tempfile.mkdtemp(prefix=f".{name}-", dir=model_dir)
    try:
        archive = os.path.join(tmp_dir, _bare_name(spec))
        try:
            _download(spec.url, archive, spec.sha256, on_progress)
        except ModelUnavailable:
            raise
        except OSError as e:  # no network, the release moved, the disk is full
            raise ModelUnavailable(f"{name}: couldn't download {spec.url}: {e}") from e
        staged = os.path.join(tmp_dir, "out")
        os.makedirs(staged)
        if single:
            shutil.move(archive, os.path.join(staged, _bare_name(spec)))
        else:
            wanted = set(spec.files.values())
            with tarfile.open(archive, "r:*") as tar:
                for member in tar:
                    if member.name.lstrip("./") in wanted and member.isfile():
                        member.name = os.path.basename(member.name)
                        tar.extract(member, staged, filter="data")
            missing = [p for p in wanted if not os.path.exists(os.path.join(staged, os.path.basename(p)))]
            if missing:
                raise ModelUnavailable(f"{name}: archive is missing {', '.join(missing)}")
        if os.path.exists(root):
            shutil.rmtree(root)
        os.replace(staged, root)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return target


def _download(url: str, dest: str, sha256: str, on_progress) -> None:
    h = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as r, open(dest, "wb") as f:  # noqa: S310 (fixed https URLs)
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            if on_progress and total:
                on_progress(done / total)
    if h.hexdigest() != sha256:
        raise ModelUnavailable(f"download of {url} does not match its pinned SHA-256 (got {h.hexdigest()}); "
                               "not using it")
