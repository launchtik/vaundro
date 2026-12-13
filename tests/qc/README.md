# Transcription quality test set

`tests/test_transcription_quality.py` transcribes these clips with the real speech models and fails
the build if the transcripts get worse than the limits written at the top of that file. Each clip has
a `.json` with the words that were actually said (`text`) and, for interviews, who said what when (`turns`).

| Clips | What | Source and licence |
|---|---|---|
| `interview-onboarding`, `interview-pricing`, `interview-clinic` | Two-person research interviews, 40-45 s each, two different voices each | Written for Vaundro and spoken by the Kokoro v1.0 text-to-speech model (Apache-2.0) through sherpa-onnx. Script: `tools/make_interviews.py` with `tools/dialogues.json`. Free to use. |
| `librispeech-0`, `librispeech-1`, `librispeech-8k` | Read speech by real people (the last at 8 kHz) | LibriSpeech test-clean, CC BY 4.0, Panayotov et al. 2015 (copies from the sherpa-onnx test files) |

The test also makes a **noisy** copy (pink noise and 50 Hz hum, 10 dB below the voices) and a
**phone-call** copy (8 kHz, 300-3400 Hz, 8-bit mu-law) of each interview, so 12 recordings in all.

Limits of this set: the interviews are synthetic voices, cleaner and more even than real calls, and
everything is English. A real recording (with consent) and a Korean clip would make it stronger.
