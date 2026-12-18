# Transcribing recordings on your own server

Vaundro can turn an uploaded audio or video recording into a transcript with timestamps and
speakers. Open speech models run on your server's CPU, so the recording is never sent to another
company. The recording is kept in the database only until its transcript is made (or the
transcription fails), then deleted. Only the transcript stays.

It is **off by default**. It needs the speech libraries (about 150 MB), the model files (about 1 GB,
downloaded once) and a few GB of memory while it works.

## Turning it on

### Docker Compose

```sh
echo "TRANSCRIBE=worker" >> .env
docker compose --profile transcribe up -d --build
```

The `worker` container takes uploaded recordings from the database one at a time; the web app
stays responsive while it works. The first recording downloads the models into the `models`
volume, which takes a few minutes. To download them in advance:

```sh
docker compose --profile transcribe run --rm worker vaundro transcribe download
```

### Without Docker

```sh
pip install ".[transcribe]"
TRANSCRIBE=worker vaundro transcribe worker      # next to the app, which also needs TRANSCRIBE=worker
```

For a small team on one machine, `TRANSCRIBE=app` runs the worker inside the web app instead of
in a second process. Transcription then shares the CPU with the web pages, which slow down while
a recording is being transcribed.

### Railway

If Vaundro runs from the ready-made image (the Railway template, or the steps in
[installation.md](installation.md#deploy-on-railway)), add the worker as
[installation.md](installation.md#add-transcription-on-railway) describes: the `-transcribe`
image has the speech libraries built in.

If your Railway service builds from the repository instead, add a second service from the same
repository, for the worker:

1. **Variables**: the same `DATABASE_URL` as the app, `TRANSCRIBE=worker`, and
   `RAILWAY_DOCKERFILE_PATH=Dockerfile`. Under **Build**, add the build argument `EXTRAS=transcribe`
   (Railway passes service variables as build arguments, so a variable `EXTRAS=transcribe` works too).
2. **Start command**: `vaundro transcribe worker`.
3. **Volume**: mount one at `/models`, so the models are downloaded once, not on every deploy.
4. On the app service, set `TRANSCRIBE=worker` too, so it shows the upload box.

## Settings

| Variable | Default | What it does |
|---|---|---|
| `TRANSCRIBE` | `off` | `off`, `worker` (a separate `vaundro transcribe worker` does the work) or `app` (the web app does it) |
| `TRANSCRIBE_MODEL` | `whisper-turbo` | Speech model, see below |
| `TRANSCRIBE_MODEL_DIR` | `/models` | Where model files are kept |
| `TRANSCRIBE_THREADS` | `2` | CPU threads for one transcription |
| `TRANSCRIBE_SPEAKERS` | `true` | Tell speakers apart ("Speaker 1", "Speaker 2") |
| `TRANSCRIBE_MAX_MINUTES` | `120` | Longest recording accepted |
| `TRANSCRIBE_MAX_UPLOAD_MB` | `500` (`100` when `HOSTED` is on) | Largest file accepted, in MB (1 MB = 1,000,000 bytes). A proxy in front of the app may have its own limit: Cloudflare refuses any request over 100 MiB (104,857,600 bytes), so keep this at 100 or less behind Cloudflare. Without such a proxy, set it higher |
| `TRANSCRIBE_IDLE_UNLOAD_MINUTES` | `5` | Free the model's memory after this many minutes with nothing to transcribe. `0` keeps it loaded |

## Speech models

| `TRANSCRIBE_MODEL` | Languages | Speed (4 CPU threads) | Words wrong on the test set | Unsure words marked | Download |
|---|---|---|---|---|---|
| `whisper-turbo` (default) | 99, including Korean, Japanese, Chinese | about 25 min per hour of audio | 1.0% | No (only patterns: repeats, too few or too many words) | 564 MB |
| `parakeet-v3` | English and 24 other European languages | about 9 min per hour | 1.6% | Yes, word by word | 487 MB |
| `whisper-small` | 99, less accurate, for servers with little memory | about 36 min per hour | not in the gate | No | 639 MB |

Speed is the time until the transcript is ready, including telling speakers apart, measured on a
4-core cloud machine. On a Railway server (December 2026, `whisper-turbo`) 2 threads were only about
10% slower than 4 (about 28 instead of 26 min per hour of audio) and used about 40% less CPU in total
(about 50 instead of 86 CPU minutes per hour of audio), so more threads mostly cost more on hosts that
bill CPU time. On a Railway worker with 4 GB of memory and 2 vCPUs, a 1-hour recording took about
28 minutes, peaked at about 2.75 GB with 2 threads, and cost about 4 US cents in CPU and memory. While a recording is being transcribed the worker uses about 2.5 to 2.8 GB of
memory with `whisper-turbo` and about 1.6 GB with `parakeet-v3` or `whisper-small`, plus about 4 MB
per minute of recording. After 5 minutes with nothing to do it frees the model and drops to about
150 MB, which matters on hosts that bill memory by the second (Railway, Render, Fly). The next
recording loads the model again: about 3 seconds when its files are still in the server's disk
cache, up to about a minute when they have to be read from a slow disk. Set
`TRANSCRIBE_IDLE_UNLOAD_MINUTES=0` to keep it loaded instead.

With Whisper, the upload form offers a language; leaving it on "Work it out" lets the model detect it.

## What you get

- One line per speaker turn, with the time it starts, in the same "Speaker: text" form as every
  other transcript, so highlights, tags, search and AI analysis work as they do for imports.
- Speakers are numbered in the order they first speak. The upload form takes the number of
  speakers if you know it, which helps on hard recordings. Rename them on the **Correct** page.
- Parts to check are marked on the transcript: words the model could hardly make out are underlined
  with dots (Parakeet), and stretches that look wrong are shaded (any model: the same words
  repeating, far fewer words than the length of speech, or more words than fit it).
- **Correct** (on any transcript page, for editors) lists every line, or only the ones to check.
  Saving a line marks it as checked. Highlights stay on the same words when lines change. If you replace
  a highlight's words with other words, it keeps its quote and loses its place in the transcript until the
  words come back.
- Progress shows on the project page while a recording waits or is transcribed. A recording that
  can't be transcribed (no sound track, too long, no speech found) shows why, and is deleted.
- Workspaces take turns in the queue: the next recording comes from the workspace with the fewest being
  transcribed, then the one whose turn was longest ago. One workspace uploading twenty recordings
  doesn't hold everyone else up; within a workspace, recordings go in the order they were uploaded.

The JSON API has the same queue: `POST /api/v1/projects/{id}/recordings` (multipart: `file`, and
optional `title`, `participant`, `interview_date`, `speakers`, `language`), then
`GET /api/v1/projects/{id}/recordings/{job_id}` until `status` is `done` (with `transcript_id`)
or `failed` (with `error`).

## How it works

`app/transcription/engine.py`, through [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) (ONNX
Runtime on the CPU; no PyTorch, no GPU):

1. The recording is decoded with ffmpeg (PyAV) to 16 kHz mono.
2. Silero VAD finds where people speak.
3. pyannote segmentation 3.0 finds where the speaker changes. Each stretch of speech gets a voice
   fingerprint (NVIDIA TitaNet small), and stretches that sound alike are grouped into speakers.
4. The speech model writes down each stretch, at most 28 seconds at a time.

## Quality check

`tests/test_transcription_quality.py` transcribes 12 recordings (3 two-person interviews, each
also as a noisy copy and a phone-call copy, plus 3 LibriSpeech readings; see `tests/qc/README.md`)
and fails if, for either offered model:

- more than 3% of all words are wrong, or more than 7% in any one recording, or
- less than 95% of any interview is put under the right speaker.

It runs in CI on every pull request and on `main` (`.github/workflows/tests.yml`), so a change
that makes transcripts worse fails the build. Measured in December 2026:

| | Words wrong, all clips | Worst clip | Right speaker |
|---|---|---|---|
| Whisper turbo | 1.0% | 1.9% (clinic interview) | 99-100% |
| Parakeet v3 | 1.6% | 2.8% (phone call) | 98-100% |

Results differ a little from one CPU to another. On GitHub's test machines Whisper sometimes
repeats a short question over and over, which it doesn't do on others; Vaundro removes such
repeats and marks the line as one to check.

The interviews in the test set are synthetic voices, which are cleaner and more even than real
calls, and all clips are English. Expect more mistakes on real recordings with crosstalk, accents,
names and jargon, which is why unsure parts are marked and every line can be corrected.

## Models and their licences

Model files are downloaded from the sherpa-onnx project's GitHub releases and checked against the
SHA-256 pinned in `app/transcription/models.py`. They can be copied into images or other servers:

| Model | Made by | Licence |
|---|---|---|
| Whisper large-v3-turbo, Whisper small | OpenAI | MIT |
| Parakeet TDT 0.6B v3 | NVIDIA | CC-BY-4.0 |
| TitaNet small (speaker fingerprints) | NVIDIA | CC-BY-4.0 |
| pyannote segmentation 3.0 | CNRS (pyannote.audio) | MIT |
| Silero VAD | Silero Team | MIT |

CC-BY-4.0 asks for attribution: keep this table (or the same names) wherever you ship the models.
pyannote's Hugging Face page asks visitors to share contact details before downloading, but the
model files themselves are MIT-licensed; Vaundro uses the copy in the sherpa-onnx releases, so no
Hugging Face account or token is needed.
