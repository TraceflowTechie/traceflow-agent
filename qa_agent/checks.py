"""Deterministic checks: file/codec specs, audio loudness & silence, visual defects,
layout safe zones, text size & contrast, captions, script and metadata."""
from __future__ import annotations

import json
import re
import struct
import subprocess
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageFont

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Check:
    id: str
    category: str
    status: str            # PASS | WARN | FAIL | SKIP
    message: str
    value: object = None
    expected: object = None
    target: str = "all"    # youtube / instagram / ... / all

    def dict(self):
        return asdict(self)


class Collector:
    def __init__(self):
        self.items: list[Check] = []

    def add(self, id, category, ok, message, value=None, expected=None, target="all", warn_only=False):
        status = "PASS" if ok else ("WARN" if warn_only else "FAIL")
        self.items.append(Check(id, category, status, message, value, expected, target))

    def skip(self, id, category, message, target="all"):
        self.items.append(Check(id, category, "SKIP", message, target=target))


# ------------------------------------------------------------------ probing
def probe(path: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def top_level_atoms(path: Path) -> list[str]:
    atoms = []
    with open(path, "rb") as fh:
        while True:
            hdr = fh.read(8)
            if len(hdr) < 8:
                break
            size, typ = struct.unpack(">I4s", hdr)
            atoms.append(typ.decode("latin1"))
            if size == 1:
                size = struct.unpack(">Q", fh.read(8))[0]
                fh.seek(size - 16, 1)
            elif size == 0:
                break
            else:
                fh.seek(size - 8, 1)
    return atoms


def analyse_av(path: Path, std: dict) -> dict:
    g = std["global"]
    vf = (f"scale=320:-2,blackdetect=d={g['black_frames']['max_s']}:pix_th=0.10,"
          f"freezedetect=n=0.003:d={g['static_video']['max_s']}")
    af = (f"silencedetect=n={g['dead_air']['threshold_db']}dB:d={g['dead_air']['max_s']},"
          "volumedetect,ebur128=peak=true:framelog=quiet")
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vf", vf, "-af", af, "-f", "null", "-"],
                       capture_output=True, text=True)
    err = r.stderr

    def last(pat, cast=float):
        m = re.findall(pat, err)
        return cast(m[-1]) if m else None
    summary = err[err.rfind("Summary:"):] if "Summary:" in err else ""
    return {
        "lufs": float(re.search(r"I:\s+(-?[\d.]+) LUFS", summary).group(1)) if summary else None,
        "true_peak": float(re.search(r"Peak:\s+(-?[\d.inf]+) dBFS", summary).group(1)) if "Peak:" in summary else None,
        "mean_volume": last(r"mean_volume: (-?[\d.]+) dB"),
        "silences": [float(x) for x in re.findall(r"silence_duration: ([\d.]+)", err)],
        "black": [float(x) for x in re.findall(r"black_duration:([\d.]+)", err)],
        "freezes": [float(x) for x in re.findall(r"freeze_duration: ([\d.]+)", err)],
    }


# ------------------------------------------------------------------ technical
def check_file(c: Collector, ep: Path, name: str, spec: dict, std: dict, cache: dict):
    f = ep / spec["file"]
    if not f.exists():
        c.add(f"{name}.file", "technical", False, f"{spec['file']} missing", target=name)
        return
    if spec["file"] not in cache:
        cache[spec["file"]] = {"probe": probe(f), "atoms": top_level_atoms(f), "av": analyse_av(f, std)}
    info = cache[spec["file"]]
    p, atoms, av = info["probe"], info["atoms"], info["av"]
    v = next((s for s in p["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in p["streams"] if s["codec_type"] == "audio"), None)
    size_b = int(p["format"]["size"])
    dur = float(p["format"]["duration"])
    g = std["global"]
    T = name

    c.add(f"{T}.container", "technical", p["format"]["format_name"].startswith("mov,mp4"), "MP4 container",
          p["format"]["format_name"], "mp4", T)
    if g["faststart"]["required"]:
        ok = "moov" in atoms and ("mdat" not in atoms or atoms.index("moov") < atoms.index("mdat"))
        c.add(f"{T}.faststart", "technical", ok, "moov atom before mdat (Fast Start)", atoms[:4], "moov first", T)
    if not v:
        c.add(f"{T}.video_stream", "technical", False, "no video stream", target=T)
        return
    c.add(f"{T}.codec", "technical", v["codec_name"] in spec.get("video_codec", ["h264", "hevc"]), "video codec",
          v["codec_name"], spec.get("video_codec", ["h264", "hevc"]), T)
    if "profile" in spec:
        c.add(f"{T}.profile", "technical", v.get("profile") in spec["profile"], "H.264 profile",
              v.get("profile"), spec["profile"], T)
    if "pix_fmt" in spec:
        c.add(f"{T}.pix_fmt", "technical", v.get("pix_fmt") == spec["pix_fmt"], "4:2:0 chroma",
              v.get("pix_fmt"), spec["pix_fmt"], T)
    if spec.get("progressive"):
        c.add(f"{T}.scan", "technical", v.get("field_order", "progressive") == "progressive", "progressive scan",
              v.get("field_order", "progressive"), "progressive", T)
    W, H = v["width"], v["height"]
    if "resolution" in spec:
        c.add(f"{T}.resolution", "technical", [W, H] == spec["resolution"], "resolution", [W, H], spec["resolution"], T)
    if "max_width" in spec:
        c.add(f"{T}.max_width", "technical", W <= spec["max_width"], "max width", W, spec["max_width"], T)
    if "aspect" in spec:
        c.add(f"{T}.aspect", "technical", abs(W / H - spec["aspect"]) < 0.01, "aspect ratio 9:16",
              round(W / H, 4), spec["aspect"], T)
    if "aspect_range" in spec:
        lo, hi = spec["aspect_range"]
        c.add(f"{T}.aspect", "technical", lo <= W / H <= hi, "aspect ratio range", round(W / H, 3), spec["aspect_range"], T)
    fps = float(Fraction(v["r_frame_rate"]))
    c.add(f"{T}.fps_std", "technical", round(fps) in g["fps_allowed"], "standard frame rate", fps, g["fps_allowed"], T)
    if "fps_range" in spec:
        lo, hi = spec["fps_range"]
        c.add(f"{T}.fps", "technical", lo <= fps <= hi, "frame rate in platform range", fps, spec["fps_range"], T)
    c.add(f"{T}.color", "technical", v.get("color_space") == g["color_space"], "BT.709 colour tagging",
          v.get("color_space"), g["color_space"], T, warn_only=True)
    vbr = int(v.get("bit_rate", 0)) // 1000
    if "video_bitrate_max_kbps" in spec:
        c.add(f"{T}.vbitrate", "technical", vbr <= spec["video_bitrate_max_kbps"], "video bitrate under cap",
              f"{vbr} kbps", f"<= {spec['video_bitrate_max_kbps']} kbps", T)
    if "max_file_mb" in spec:
        c.add(f"{T}.filesize", "technical", size_b / 1e6 <= spec["max_file_mb"], "file size", f"{size_b/1e6:.1f} MB",
              f"<= {spec['max_file_mb']} MB", T)
    if "file_size_bytes" in spec:
        lo, hi = spec["file_size_bytes"]
        c.add(f"{T}.filesize", "technical", lo <= size_b <= hi, "file size", f"{size_b/1e6:.1f} MB",
              f"{lo/1e3:.0f} KB – {hi/1e6:.0f} MB", T)
    for key in ("duration_s", "max_duration_s"):
        if key in spec:
            lo, hi = (spec[key] if isinstance(spec[key], list) else [0, spec[key]])
            c.add(f"{T}.duration_limit", "technical", lo <= dur <= hi, "platform duration limit", round(dur, 1),
                  [lo, hi], T)
    if "reach_recommendation_max_s" in spec:
        c.add(f"{T}.reach", "engagement", dur <= spec["reach_recommendation_max_s"],
              "Reels over 3 min are not recommended to non-followers (consider a short teaser cut)",
              round(dur, 1), f"<= {spec['reach_recommendation_max_s']} s", T, warn_only=True)
    # audio stream
    if not a:
        c.add(f"{T}.audio_stream", "audio", False, "no audio stream", target=T)
        return
    if "audio_codec" in spec:
        c.add(f"{T}.acodec", "audio", a["codec_name"] == spec["audio_codec"], "audio codec", a["codec_name"],
              spec["audio_codec"], T)
    sr = int(a.get("sample_rate", 0))
    if "audio_sample_rate" in spec:
        c.add(f"{T}.asr", "audio", sr in spec["audio_sample_rate"], "sample rate", sr, spec["audio_sample_rate"], T)
    if "audio_sample_rate_max" in spec:
        c.add(f"{T}.asr", "audio", sr <= spec["audio_sample_rate_max"], "sample rate max", sr,
              spec["audio_sample_rate_max"], T)
    ch = int(a.get("channels", 0))
    if "audio_channels" in spec:
        c.add(f"{T}.ach", "audio", ch in spec["audio_channels"], "channels", ch, spec["audio_channels"], T)
    if "audio_channels_max" in spec:
        c.add(f"{T}.ach", "audio", ch <= spec["audio_channels_max"], "channels max", ch, spec["audio_channels_max"], T)
    abr = int(a.get("bit_rate", 0)) // 1000
    if "audio_bitrate_min_kbps" in spec:
        c.add(f"{T}.abr", "audio", abr >= spec["audio_bitrate_min_kbps"] - 4, "audio bitrate", f"{abr} kbps",
              f">= {spec['audio_bitrate_min_kbps']} kbps", T)
    if "audio_bitrate_max_kbps" in spec:
        c.add(f"{T}.abr", "audio", abr <= spec["audio_bitrate_max_kbps"] + 4, "audio bitrate", f"{abr} kbps",
              f"<= {spec['audio_bitrate_max_kbps']} kbps", T)

    # A/V quality (shared per file)
    lu = g["loudness_lufs"]
    if av["lufs"] is not None:
        c.add(f"{T}.loudness", "audio", abs(av["lufs"] - lu["target"]) <= lu["tolerance"], "integrated loudness",
              f"{av['lufs']} LUFS", f"{lu['target']} ±{lu['tolerance']} LUFS", T)
    if av["true_peak"] is not None:
        c.add(f"{T}.truepeak", "audio", av["true_peak"] <= g["true_peak_dbtp"]["max"], "true peak",
              f"{av['true_peak']} dBTP", f"<= {g['true_peak_dbtp']['max']} dBTP", T)
    mv = av["mean_volume"]
    c.add(f"{T}.speech", "audio", mv is not None and mv >= g["speech_present"]["min_mean_volume_db"],
          "voice-over present (not silent)", f"{mv} dB", f">= {g['speech_present']['min_mean_volume_db']} dB", T)
    c.add(f"{T}.dead_air", "audio", not av["silences"], f"no dead air > {g['dead_air']['max_s']} s",
          av["silences"][:5], "none", T)
    c.add(f"{T}.black", "visual", not av["black"], "no black frames", av["black"][:5], "none", T)
    c.add(f"{T}.static", "visual", not av["freezes"], f"screen changes at least every {g['static_video']['max_s']} s",
          av["freezes"][:5], "none", T, warn_only=True)


# ------------------------------------------------------------------ layout / readability
def luminance(rgb_):
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = rgb_
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a, b):
    la, lb = sorted([luminance(a), luminance(b)], reverse=True)
    return (la + 0.05) / (lb + 0.05)


def hex2rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def check_layout(c: Collector, ep: Path, std: dict):
    lp = ep / "layout.json"
    if not lp.exists():
        c.skip("layout", "layout", "layout.json missing — cannot verify safe zones")
        return
    layout = json.loads(lp.read_text())
    g = std["global"]
    for fmt, L in layout.items():
        W, H = L["size"]
        target = "instagram" if fmt == "v" else "youtube"
        if fmt == "v":
            sz = std["outputs"]["instagram"]["safe_zone"]
            safe = [sz["left"], sz["top"], W - sz["right"], H - sz["bottom"]]
            label = "Instagram Reels safe zone"
        else:
            m = std["outputs"]["youtube"]["title_safe_margin_pct"] / 100
            safe = [W * m, H * m, W * (1 - m), H * (1 - m)]
            label = "title-safe area (5%)"
        out_of_zone, small, low_contrast, overlaps, dim_code = [], [], [], [], []
        cap = L["caption"]["box"]
        for si, sc in enumerate(L["scenes"]):
            still = ep / f"still_{fmt}_{si:02d}.jpg"
            img = Image.open(still).convert("RGB") if still.exists() else None
            for e in sc["elements"]:
                if e["role"] == "deco":
                    continue
                if "min_token_contrast" in e and e["min_token_contrast"] < g["code_token_contrast_min"]:
                    dim_code.append(f"scene {si+1}: {e['min_token_contrast']}:1")
                x0, y0, x1, y1 = e["box"]
                # boxes include ~12px transparent padding/shadow; shrink before testing
                ix0, iy0, ix1, iy1 = x0 + 10, y0 + 6, x1 - 10, y1 - 10
                if ix0 < safe[0] or iy0 < safe[1] or ix1 > safe[2] or iy1 > safe[3]:
                    out_of_zone.append(f"scene {si+1} {e['role']} {[int(v) for v in e['box']]}")
                if not (iy1 <= cap[1] or iy0 >= cap[3]) and not (ix1 <= cap[0] or ix0 >= cap[2]):
                    overlaps.append(f"scene {si+1} {e['role']}")
                lim = g["text_px_min"][("code_" if e["role"] in ("code", "code_card") else "") + fmt]
                if e["px"] and e["px"] < lim:
                    small.append(f"scene {si+1} {e['role']} {e['px']}px")
                if img is not None and e["role"] not in ("code_card",):
                    crop = img.crop((max(0, x0), max(0, y0), min(W, x1), min(H, y1))).resize((40, 12))
                    px = sorted(crop.getdata(), key=lambda p: sum(p))
                    fg = hex2rgb(e["fg"])
                    # background = median of the pixels least like the text colour
                    far = sorted(px, key=lambda p: -sum((a - b) ** 2 for a, b in zip(p, fg)))[: len(px) // 2]
                    bgc = tuple(sorted(ch)[len(ch) // 2] for ch in zip(*far))
                    cr = contrast(fg, bgc)
                    need = g["contrast_min"]["large"] if (e["px"] or 0) >= g["contrast_min"]["large_px"] else g["contrast_min"]["normal"]
                    if cr < need:
                        low_contrast.append(f"scene {si+1} {e['role']} {cr:.1f}:1")
        c.add(f"{fmt}.safe_zone", "layout", not out_of_zone, f"all text inside {label}", out_of_zone[:6],
              [int(v) for v in safe], target)
        c.add(f"{fmt}.caption_box_safe", "layout",
              cap[0] >= safe[0] - 1 and cap[1] >= safe[1] and cap[2] <= safe[2] + 1 and cap[3] <= safe[3] + 1,
              f"captions inside {label}", cap, [int(v) for v in safe], target)
        c.add(f"{fmt}.caption_overlap", "layout", not overlaps, "captions never cover slide content", overlaps[:6],
              "no overlap", target)
        c.add(f"{fmt}.text_size", "readability", not small, "text large enough for phones", small[:6],
              f">= {g['text_px_min'][fmt]} px", target)
        c.add(f"{fmt}.code_contrast", "readability", not dim_code, "every code colour readable (incl. comments)",
              dim_code[:6], f">= {g['code_token_contrast_min']}:1", target)
        c.add(f"{fmt}.contrast", "readability", not low_contrast, "text contrast (WCAG 2.2 AA)", low_contrast[:6],
              f">= {g['contrast_min']['normal']}:1 (large {g['contrast_min']['large']}:1)", target)


def check_captions(c: Collector, ep: Path, std: dict):
    tl_p = ep / "timeline.json"
    if not tl_p.exists():
        c.skip("captions", "captions", "timeline.json missing")
        return
    tl = json.loads(tl_p.read_text())
    words = tl["words"]
    fontp = ROOT / "assets" / "fonts" / "Poppins-ExtraBold.ttf"
    layout = json.loads((ep / "layout.json").read_text()) if (ep / "layout.json").exists() else {}
    for fmt in ("h", "v"):
        ass = ep / f"captions_{fmt}.ass"
        if not ass.exists():
            c.add(f"{fmt}.captions", "captions", False, "burned-in captions missing", target="all")
            continue
        events = []
        for line in ass.read_text(encoding="utf-8").splitlines():
            if line.startswith("Dialogue: 1,"):
                parts = line.split(",", 9)
                s, e = parts[1], parts[2]
                tsec = lambda x: int(x.split(":")[0]) * 3600 + int(x.split(":")[1]) * 60 + float(x.split(":")[2])
                fs = re.search(r"\\fs(\d+)", parts[9])
                events.append((tsec(s), tsec(e), re.sub(r"\{[^}]*\}", "", parts[9]), int(fs.group(1)) if fs else None))
        covered = sum(1 for w in words if any(s - 0.05 <= w["s"] < e for s, e, _, _ in events))
        ratio = covered / max(1, len(words))
        c.add(f"{fmt}.caption_coverage", "captions", ratio >= std["global"]["captions_cover_speech"],
              "spoken words captioned", f"{ratio:.0%}", f">= {std['global']['captions_cover_speech']:.0%}")
        overl = sum(1 for a, b in zip(events, events[1:]) if b[0] < a[1] - 0.011)
        c.add(f"{fmt}.caption_overlap_time", "captions", overl == 0, "no two captions on screen at once", overl, 0)
        if layout.get(fmt) and fontp.exists():
            W = layout[fmt]["size"][0]
            px = layout[fmt]["caption"]["font_px"]
            f = ImageFont.truetype(str(fontp), int(px * 1.08))
            max_w = W - 2 * layout[fmt]["caption"]["box"][0]
            too_wide = sorted({t for _, _, t, fs in events
                               if f.getlength(t) * ((fs / px) if fs else 1) > max_w}, key=len)[-3:]
            c.add(f"{fmt}.caption_one_line", "captions", not too_wide, "every caption fits on one line",
                  too_wide, f"<= {max_w}px wide", warn_only=True)


# ------------------------------------------------------------------ script / metadata
def check_script(c: Collector, ep: Path, std: dict, caption_fn):
    script = json.loads((ep / "script.json").read_text())
    tl = json.loads((ep / "timeline.json").read_text()) if (ep / "timeline.json").exists() else None
    g = std["global"]
    scenes = script["scenes"]
    total = tl["total"] if tl else None
    if total:
        lo, hi = g["duration_s"]["min"], g["duration_s"]["max"]
        c.add("duration", "content", lo <= total <= hi, "episode length (~5 min)", f"{total:.0f} s", f"{lo}–{hi} s")
        speech = sum(s["speech"] for s in tl["scenes"])
        wpm = sum(len(s["narration"].split()) for s in scenes) / (speech / 60)
        c.add("wpm", "content", g["speaking_rate_wpm"]["min"] <= wpm <= g["speaking_rate_wpm"]["max"],
              "speaking pace", f"{wpm:.0f} wpm", f"{g['speaking_rate_wpm']['min']}–{g['speaking_rate_wpm']['max']} wpm",
              warn_only=True)
        c.add("tts_engine", "audio", "silent" not in tl.get("tts_engines", []), "real voice used (not placeholder)",
              tl.get("tts_engines"), "edge/kokoro/openai/elevenlabs")
    hook = len(scenes[0]["narration"].split())
    c.add("hook", "content", scenes[0]["kind"] == "title" and hook <= g["hook"]["max_words"], "short opening hook",
          f"{hook} words", f"<= {g['hook']['max_words']} words")
    weak = re.match(r"^(hi|hello|hey|welcome)\b", scenes[0]["narration"].strip(), re.I)
    c.add("hook_opening", "content", not weak, "hook doesn't open with a greeting", scenes[0]["narration"][:40],
          "fact/question/payoff first", warn_only=True)
    code_n = sum(1 for s in scenes if s["kind"] == "code" and s.get("code"))
    c.add("code_scenes", "content", code_n >= g["min_code_scenes"], "hands-on code/config examples", code_n,
          f">= {g['min_code_scenes']}")
    dg = sum(1 for s in scenes if s["kind"] == "diagram" and s.get("nodes"))
    c.add("diagram_scenes", "content", dg >= g["min_diagram_scenes"]["min"], "visual diagrams (not only bullets)",
          dg, f">= {g['min_diagram_scenes']['min']}", warn_only=True)
    cta = any(re.search(r"\bfollow|subscribe\b", s["narration"], re.I) for s in scenes[-2:])
    c.add("cta", "content", cta or not g["cta_required"], "call to action at the end", cta, True)
    long_bullets = [b for s in scenes for b in (s.get("bullets") or []) if len(b.replace("*", "")) > 52]
    c.add("bullet_length", "readability", not long_bullets, "bullets are short", long_bullets[:3], "<= 48 chars",
          warn_only=True)
    wide = [f"scene {i+1}: {max(len(l) for l in s['code'].split(chr(10)))} cols"
            for i, s in enumerate(scenes) if s.get("code") and max(len(l) for l in s["code"].split("\n")) > 46]
    c.add("code_width", "readability", not wide, "code fits a phone screen", wide, "<= 46 columns", warn_only=True)
    # metadata per platform
    yt = std["outputs"]["youtube"]
    c.add("yt.title", "metadata", 0 < len(script["title"]) <= yt["title_max"], "YouTube title length",
          len(script["title"]), f"<= {yt['title_max']}", "youtube")
    desc = caption_fn(script, 5000, max_tags=15)
    c.add("yt.description", "metadata", len(desc) <= yt["description_max"], "YouTube description length",
          len(desc), f"<= {yt['description_max']}", "youtube")
    tag_chars = sum(len(t) + (2 if " " in t else 0) for t in script.get("tags", [])) + max(0, len(script.get("tags", [])) - 1)
    c.add("yt.tags", "metadata", tag_chars <= yt["tags_total_chars_max"], "YouTube tags total length",
          tag_chars, f"<= {yt['tags_total_chars_max']}", "youtube")
    ig = std["outputs"]["instagram"]
    igcap = caption_fn(script, ig["caption_max"], max_tags=ig["hashtags_max"])
    c.add("ig.caption", "metadata", len(igcap) <= ig["caption_max"], "Instagram caption length", len(igcap),
          f"<= {ig['caption_max']}", "instagram")
    tags_in = len(re.findall(r"#\w+", igcap))
    c.add("ig.hashtags", "metadata", tags_in <= ig["hashtags_max"], "Instagram hashtag cap", tags_in,
          f"<= {ig['hashtags_max']}", "instagram")
    li = std["outputs"]["linkedin"]
    licap = caption_fn(script, li["commentary_max"])
    c.add("li.commentary", "metadata", len(licap) <= li["commentary_max"], "LinkedIn commentary length",
          len(licap), f"<= {li['commentary_max']}", "linkedin")
    # thumbnail
    th = ep / "thumbnail.jpg"
    spec = yt["thumbnail"]
    if th.exists():
        im = Image.open(th)
        c.add("thumb.size", "metadata", list(im.size) == spec["size"], "thumbnail 1280x720", list(im.size),
              spec["size"], "youtube")
        c.add("thumb.bytes", "metadata", th.stat().st_size <= spec["max_mb"] * 1024 * 1024, "thumbnail under 2 MB",
              f"{th.stat().st_size/1e6:.2f} MB", f"<= {spec['max_mb']} MB", "youtube")
    else:
        c.add("thumb", "metadata", False, "thumbnail missing", target="youtube")
