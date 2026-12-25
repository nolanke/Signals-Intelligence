"""WAV file to MP3, mono, 48 kbit/s: <python of C6472-whisper> tools/mp3.py in.wav > out.mp3
Uses PyAV, which came with the speech to text (tools/setup_whisper.ps1)."""
import io, sys

import av


def mp3(path):
    out = io.BytesIO()
    with av.open(path) as a, av.open(out, "w", format="mp3") as b:
        s = b.add_stream("libmp3lame", rate=16000)          # MP3 has no 12.5 kHz
        s.codec_context.bit_rate, s.codec_context.layout = 48000, "mono"
        for frame in a.decode(audio=0):
            b.mux(s.encode(frame))
        b.mux(s.encode(None))
    return out.getvalue()


if __name__ == "__main__":
    sys.stdout.buffer.write(mp3(sys.argv[1]))
