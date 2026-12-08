"""Text-to-speech with word-level timings (used for animated captions + bullet reveals).

Engines (configure tts.engine + tts.fallback in config.yaml):
  edge        Microsoft Edge neural voices, free, needs internet; exact word timings
  kokoro      Kokoro-82M open-source neural voice, runs locally/offline, free
  openai      OpenAI TTS (OPENAI_API_KEY)
  elevenlabs  ElevenLabs (ELEVENLABS_API_KEY)
  silent      placeholder for layout tests only — QA will reject it

synthesize() tries the configured engine, then each fallback, so a video never ships silent.
Every result is a 48 kHz mono WAV plus a list of {"w", "s", "e"} word timings in seconds.
"""
from __future__ import annotations

import asyncio
import os
import re
import subprocess
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
KOKORO_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
_kokoro = None


def _to_wav(src: Path, dst: Path) -> None:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-ac", "1", "-ar", "48000",
                    "-af", "silenceremove=start_periods=1:start_threshold=-50dB,areverse,"
                           "silenceremove=start_periods=1:start_threshold=-50dB,areverse",
                    str(dst)], check=True)


def duration(path: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", str(path)], capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


def estimate_timings(text: str, total: float) -> list[dict]:
    """Spread words across the clip, weighted by length and punctuation pauses."""
    words = text.split()
    weights = []
    for w in words:
        wt = 0.6 + len(re.sub(r"\W", "", w)) * 0.11
        if w[-1:] in ",;:":
            wt += 0.35
        elif w[-1:] in ".!?":
            wt += 0.6
        weights.append(wt)
    scale = total / max(sum(weights), 1e-6)
    t, out = 0.0, []
    for w, wt in zip(words, weights):
        d = wt * scale
        out.append({"w": w, "s": round(t, 3), "e": round(t + d * 0.85, 3)})
        t += d
    return out


# ---------------------------------------------------------------- engines
def _edge(text: str, out: Path, cfg: dict):
    """Tries the configured voice, then standard fallback voices (multilingual voices fail more often)."""
    voices = [cfg["tts"]["edge_voice"], *cfg["tts"].get("edge_fallback_voices",
                                                         ["en-US-AndrewNeural", "en-US-GuyNeural"])]
    errors = []
    for voice in dict.fromkeys(voices):
        # 1) exact word timings  2) plain request with default settings (timings estimated afterwards)
        for word_timings in (True, False):
            try:
                return _edge_once(text, out, cfg, voice, word_timings)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{voice} ({'word timings' if word_timings else 'plain'}): {e}")
    raise RuntimeError(" | ".join(errors))


def _edge_once(text: str, out: Path, cfg: dict, voice: str, word_timings: bool = True):
    """Runs one Edge request in a child process that is KILLED after edge_timeout_s, so it can never hang."""
    import json
    import sys

    timeout = cfg["tts"].get("edge_timeout_s", 60)
    mp3 = out.with_suffix(".mp3")
    txt = out.with_suffix(".txt")
    txt.write_text(text, encoding="utf-8")
    try:
        r = subprocess.run([sys.executable, "-X", "utf8", "-m", "agent.tts_worker", str(txt), str(mp3), voice,
                            "1" if word_timings else "0", cfg["tts"].get("edge_rate", "+5%")],
                           cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"voice service did not answer within {timeout} s (request stopped)") from None
    finally:
        txt.unlink(missing_ok=True)
    if r.returncode != 0 or not mp3.exists():
        msg = (r.stderr or r.stdout or "unknown error").strip().splitlines()
        raise RuntimeError(msg[-1] if msg else "unknown error")
    bounds = json.loads(Path(str(mp3) + ".json").read_text(encoding="utf-8"))
    Path(str(mp3) + ".json").unlink(missing_ok=True)
    # keep leading silence so edge offsets stay aligned
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(mp3), "-ac", "1", "-ar", "48000", str(out)],
                   check=True, timeout=120)
    mp3.unlink(missing_ok=True)
    return bounds or None


def _kokoro_model():
    global _kokoro
    if _kokoro is None:
        try:
            from kokoro_onnx import Kokoro
        except ImportError as e:
            raise RuntimeError("Kokoro backup voice not installed (python -m pip install -r requirements-kokoro.txt; "
                               "needs Python <= 3.13)") from e
        mdir = ROOT / "models"
        mdir.mkdir(exist_ok=True)
        for name in ("kokoro-v1.0.int8.onnx", "voices-v1.0.bin"):
            p = mdir / name
            if not p.exists():
                print(f"  downloading {name} …")
                with requests.get(f"{KOKORO_URL}/{name}", stream=True, timeout=600) as r:
                    r.raise_for_status()
                    with open(p, "wb") as fh:
                        for chunk in r.iter_content(1 << 20):
                            fh.write(chunk)
        _kokoro = Kokoro(str(mdir / "kokoro-v1.0.int8.onnx"), str(mdir / "voices-v1.0.bin"))
    return _kokoro


def _kokoro_tts(text: str, out: Path, cfg: dict):
    import soundfile as sf
    samples, sr = _kokoro_model().create(text, voice=cfg["tts"].get("kokoro_voice", "am_michael"),
                                         speed=cfg["tts"].get("kokoro_speed", 1.05), lang="en-us")
    raw = out.with_suffix(".raw.wav")
    sf.write(raw, samples, sr)
    _to_wav(raw, out)
    raw.unlink(missing_ok=True)
    return None


def _openai(text: str, out: Path, cfg: dict):
    r = requests.post("https://api.openai.com/v1/audio/speech",
                      headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
                      json={"model": cfg["tts"]["openai_model"], "voice": cfg["tts"]["openai_voice"],
                            "input": text, "response_format": "wav"}, timeout=300)
    r.raise_for_status()
    raw = out.with_suffix(".raw.wav")
    raw.write_bytes(r.content)
    _to_wav(raw, out)
    raw.unlink(missing_ok=True)
    return None


def _elevenlabs(text: str, out: Path, cfg: dict):
    vid = cfg["tts"]["elevenlabs_voice_id"]
    r = requests.post(f"https://api.elevenlabs.io/v1/text-to-speech/{vid}",
                      headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"]},
                      json={"text": text, "model_id": "eleven_multilingual_v2"}, timeout=300)
    r.raise_for_status()
    raw = out.with_suffix(".mp3")
    raw.write_bytes(r.content)
    _to_wav(raw, out)
    raw.unlink(missing_ok=True)
    return None


def _silent(text: str, out: Path, cfg: dict):
    seconds = max(2.0, len(text.split()) / cfg["words_per_minute"] * 60)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono",
                    "-t", f"{seconds:.2f}", str(out)], check=True)
    return None


ENGINES = {"edge": _edge, "kokoro": _kokoro_tts, "openai": _openai, "elevenlabs": _elevenlabs, "silent": _silent}


def speakable(text: str) -> str:
    """Small fixes so tech terms are pronounced well."""
    subs = {r"\bk8s\b": "Kubernetes", r"\bkubectl\b": "kube control", r"\bYAML\b": "yammel",
            r"\bSQL\b": "sequel", r"\bJVM\b": "J V M", r"\bAPI\b": "A P I", r"\bCLI\b": "C L I",
            r"\bksqlDB\b": "K sequel D B", r"\bISR\b": "I S R", r"\bKRaft\b": "K raft"}
    for pat, rep in subs.items():
        text = re.sub(pat, rep, text)
    return text


def synthesize(text: str, out: Path, cfg: dict, engine: str | None = None) -> tuple[Path, list[dict], str]:
    """Returns (wav_path, word_timings, engine_used). Word timings use the ORIGINAL words (for captions)."""
    import hashlib
    import json
    import shutil
    chain = [engine] if engine else [cfg["tts"]["engine"], *cfg["tts"].get("fallback", [])]
    key = hashlib.sha1(json.dumps([chain, cfg["tts"], text], sort_keys=True).encode()).hexdigest()[:16]
    cache = ROOT / ".cache" / "tts"
    cache.mkdir(parents=True, exist_ok=True)
    if (cache / f"{key}.wav").exists() and (cache / f"{key}.json").exists():
        meta = json.loads((cache / f"{key}.json").read_text())
        shutil.copy(cache / f"{key}.wav", out)
        return out, meta["timings"], meta["engine"]
    errors = []
    for eng in dict.fromkeys(chain):
        for attempt in range(1 if eng == "edge" else 2):
            try:
                bounds = ENGINES[eng](speakable(text), out, cfg)
                total = duration(out)
                if bounds and len(bounds) == len(text.split()):
                    for b, w in zip(bounds, text.split()):
                        b["w"] = w
                    timings = bounds
                else:
                    timings = estimate_timings(text, total)
                shutil.copy(out, cache / f"{key}.wav")
                (cache / f"{key}.json").write_text(json.dumps({"timings": timings, "engine": eng}))
                return out, timings, eng
            except Exception as e:  # noqa: BLE001
                errors.append(f"{eng}: {e}")
    raise RuntimeError("All TTS engines failed:\n" + "\n".join(errors))
