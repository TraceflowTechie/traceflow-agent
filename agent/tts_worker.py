"""Voices ONE scene with Microsoft Edge TTS in its own process.

The parent (agent/tts.py) kills this process if it runs longer than tts.edge_timeout_s, so a stalled
network call (even one stuck in DNS lookup) can never hang the daily run.

  python -m agent.tts_worker <text_file> <out_mp3> <voice> <word_timings 0|1> <rate>
Writes <out_mp3> and <out_mp3>.json (word timings).
"""
import asyncio
import json
import os
import sys
import time


def main():
    text_file, out_mp3, voice, word_timings, rate = sys.argv[1:6]
    if os.environ.get("TTS_WORKER_TEST_HANG"):  # used by tests to simulate a stalled connection
        time.sleep(3600)
    import edge_tts

    text = open(text_file, encoding="utf-8").read()
    bounds = []

    async def run():
        if word_timings == "1":
            com = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
        else:
            com = edge_tts.Communicate(text, voice)
        with open(out_mp3, "wb") as fh:
            async for ch in com.stream():
                if ch["type"] == "audio":
                    fh.write(ch["data"])
                elif ch["type"] == "WordBoundary":
                    s = ch["offset"] / 1e7
                    bounds.append({"w": ch["text"], "s": round(s, 3), "e": round(s + ch["duration"] / 1e7, 3)})

    asyncio.run(run())
    if os.path.getsize(out_mp3) == 0:
        raise SystemExit("no audio received")
    with open(out_mp3 + ".json", "w", encoding="utf-8") as fh:
        json.dump(bounds, fh)


if __name__ == "__main__":
    main()
