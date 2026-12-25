"""Turns recordings into text with Whisper, on this PC only: no audio leaves it.

Started by web/server.py with the Python of %LOCALAPPDATA%\\C6472-whisper (made by
tools/setup_whisper.ps1). Reads one WAV path per line; answers each with one line
of JSON: {"text": ..., "words": [[start, end, word], ...], "hiss": ...} or {"error": ...}.

  <that python> tools/transcribe.py <model folder> [words.json, see tools/training.py]
"""
import json, os, sys

os.environ["HF_HUB_OFFLINE"] = "1"
import numpy as np
from faster_whisper import WhisperModel
import wave


def load(path):
    with wave.open(path, "rb") as w:
        rate = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    n = int(len(x) * 16000 / rate)                      # Whisper wants 16 kS/s
    return np.interp(np.arange(n) * rate / 16000, np.arange(len(x)), x).astype(np.float32)


def hiss(x):
    """How much a recording is like noise: 0 for a tone, 0.56 for noise; speech 0 to 0.5, by its strength."""
    at = range(0, len(x) - 640, 320)
    if len(at) < 4:
        return 0.0
    s = np.abs(np.fft.rfft(np.stack([x[i:i + 640] * np.hanning(640) for i in at]), axis=1))[:, 8:129] ** 2 + 1e-9
    e = s.sum(1)
    s = s[e > np.percentile(e, 90) * 0.03]
    return round(float(np.median(np.exp(np.log(s).mean(1)) / s.mean(1))), 2)


# Tells Whisper what to expect, with callsigns that nobody has. On short calls it then
# hears Golf Kilo Bravo, not "Tukov Kila Bravo"; long recordings lost whole sentences.
HINT = "Amateur radio in Ireland. This is Echo India 0, Uniform Victor Whiskey, calling Golf Mike 9, X-ray Yankee Zulu, listening through."
SHORT = 6                                               # s


def transcribe(model, path, told=None):
    """told: names Whisper would not know."""
    x = load(path)
    r = recognise(model, x, HINT if len(x) < SHORT * 16000 else None, told)
    if any(w in r["text"] for w in ("India 0", "Victor Whiskey", "Mike 9", "Yankee Zulu")):     # the hint, not the recording
        r = recognise(model, x, None, told)
    return dict(r, hiss=hiss(x))


def recognise(model, x, hint, told=None):
    # Its speech detector (vad_filter) rejects most real FM voice, so it stays off;
    # recordings only hold speech anyway. temperature=0: no slow second tries.
    parts, _ = model.transcribe(x, language="en", initial_prompt=hint, hotwords=told or None, beam_size=2, word_timestamps=True, vad_filter=False,
                                condition_on_previous_text=False, temperature=0)
    words = []
    for s in parts:
        # Whisper invents words for noise; it is then unsure or repeats itself.
        if (s.no_speech_prob > 0.6 and s.avg_logprob < -0.7) or s.avg_logprob < -1.3 or s.compression_ratio > 2.4:
            continue
        words += [[round(float(w.start), 2), round(float(w.end), 2), w.word.strip()] for w in s.words or []]
    return {"text": " ".join(w[2] for w in words), "words": words}


def main():
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    model = WhisperModel(sys.argv[1], device="cpu", compute_type="int8", cpu_threads=1)
    told = None
    if len(sys.argv) > 2 and os.path.exists(sys.argv[2]):
        with open(sys.argv[2], encoding="utf-8") as f:
            told = json.load(f)
    print(json.dumps({"ready": True}), flush=True)
    for line in sys.stdin:
        try:
            r = transcribe(model, line.strip(), told)
        except Exception as e:
            r = {"error": "%s: %s" % (type(e).__name__, e)}
        print(json.dumps(r, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
