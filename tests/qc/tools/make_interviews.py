"""Generate interview-style two-speaker clips with Kokoro (sherpa-onnx) + references."""
import json, sys, numpy as np, soundfile as sf, sherpa_onnx as so
import os
# Kokoro multi-lang v1.0 from the sherpa-onnx releases (tts-models/kokoro-multi-lang-v1_0.tar.bz2).
# Usage: KOKORO_DIR=... python make_interviews.py dialogues.json OUT_DIR, then convert to 16 kHz mono FLAC.
M = os.environ.get("KOKORO_DIR", "kokoro-multi-lang-v1_0")
cfg = so.OfflineTtsConfig(model=so.OfflineTtsModelConfig(kokoro=so.OfflineTtsKokoroModelConfig(
    model=f"{M}/model.onnx", voices=f"{M}/voices.bin", tokens=f"{M}/tokens.txt",
    data_dir=f"{M}/espeak-ng-data", dict_dir=f"{M}/dict",
    lexicon=f"{M}/lexicon-us-en.txt"), num_threads=4))
tts = so.OfflineTts(cfg)
dialogues = json.load(open(sys.argv[1]))
out = sys.argv[2]
for d in dialogues:
    pieces, segs, t = [], [], 0.0
    sr = None
    for spk, text in d["turns"]:
        a = tts.generate(text, sid=d["voices"][spk], speed=1.0)
        sr = a.sample_rate
        x = np.array(a.samples, dtype=np.float32)
        gap = np.zeros(int(sr * 0.6), dtype=np.float32)
        segs.append({"speaker": spk, "start": round(t, 2), "end": round(t + len(x) / sr, 2), "text": text})
        pieces += [x, gap]; t += (len(x) + len(gap)) / sr
    audio = np.concatenate(pieces)
    sf.write(f"{out}/{d['id']}.wav", audio, sr)
    json.dump({"id": d["id"], "language": "en", "turns": segs,
               "text": " ".join(s["text"] for s in segs)}, open(f"{out}/{d['id']}.json", "w"), indent=1)
    print(d["id"], round(t, 1), "s", sr)
