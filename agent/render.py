"""Video renderer — vibrant animated tutorial videos.

Outputs (per episode folder):
  video_16x9.mp4   1920x1080 30fps  -> YouTube, LinkedIn, Facebook
  video_9x16.mp4   1080x1920 30fps  -> Instagram Reels (native vertical layout, safe-zone aware)
  thumbnail.jpg    1280x720         -> YouTube / LinkedIn / Facebook
  layout.json      every text box per format (the QA agent checks safe zones + contrast with it)
  timeline.json    scene/word timings, TTS engine used

Look & feel:
  * per-subject neon gradient themes with glow blobs, Poppins + JetBrains Mono
  * elements slide/pop in, bullets appear exactly when the narrator says them,
    code types in line by line, scenes fade out
  * TikTok-style word-by-word highlighted captions (burned in via libass)
  * animated progress bar, loudness normalised to -14 LUFS / -1.5 dBTP
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from pygments.lexers import TextLexer, get_lexer_by_name
from pygments.styles import get_style_by_name

from .curriculum import SUBJECT_TITLES
from .tts import synthesize

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "assets" / "fonts"
ANIM = 0.42          # seconds per entry animation
FADE_OUT = 0.2       # seconds of scene fade-out
LEAD, TAIL = 0.3, 0.5

THEMES = {
    "kafka":      dict(bg1="#12082E", bg2="#3A0CA3", glow1="#F72585", glow2="#FF9E00", accent="#FF9E00", highlight="#FFD60A", text="#FFFFFF", muted="#CFC8FF", ink="#12082E"),
    "confluent":  dict(bg1="#03102E", bg2="#0050D8", glow1="#00E5FF", glow2="#7B2FF7", accent="#00E5FF", highlight="#FFD60A", text="#FFFFFF", muted="#BFD7FF", ink="#03102E"),
    "kubernetes": dict(bg1="#04103A", bg2="#2559D6", glow1="#4CC9F0", glow2="#80FFDB", accent="#80FFDB", highlight="#FFE14D", text="#FFFFFF", muted="#C6D8FF", ink="#04103A"),
    "flink":      dict(bg1="#1E0429", bg2="#9D1590", glow1="#FF4D6D", glow2="#F9C80E", accent="#FF8FE3", highlight="#F9F871", text="#FFFFFF", muted="#F3C9F0", ink="#1E0429"),
}

FORMATS = {
    # content box = where slide content may go; caption_y = baseline-ish bottom of caption block
    "h": dict(W=1920, H=1080, mx=110, header_y=58, heading_y=150, content_bottom=870,
              cap_size=66, cap_marginv=80, cap_chars=30, file="video_16x9.mp4", abr="192k"),
    "v": dict(W=1080, H=1920, mx=100, header_y=280, heading_y=370, content_bottom=1190,
              cap_size=84, cap_marginv=540, cap_chars=20, file="video_9x16.mp4", abr="128k"),
}


# ------------------------------------------------------------------ helpers
def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    files = {"xbold": "Poppins-ExtraBold.ttf", "bold": "Poppins-Bold.ttf", "semi": "Poppins-SemiBold.ttf",
             "med": "Poppins-Medium.ttf", "mono": "JetBrainsMono.ttf"}
    p = FONTS / files[name]
    f = ImageFont.truetype(str(p), size)
    if name == "mono":
        try:
            f.set_variation_by_name("SemiBold")
        except Exception:  # noqa: BLE001
            pass
    return f


def rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def ass_color(h: str, alpha: int = 0) -> str:
    r, g, b = rgb(h)
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


def ease_out(p: float) -> float:
    return 1 - (1 - p) ** 3


def ease_back(p: float) -> float:
    c1 = 1.70158
    c3 = c1 + 1
    return 1 + c3 * (p - 1) ** 3 + c1 * (p - 1) ** 2


def parse_rich(text: str) -> list[list[tuple[str, bool]]]:
    """'*Append-only*: new' -> [[('Append-only',True),(':',False)], [('new',False)]]"""
    words, hl = [], False
    for raw in (text or "").split():
        segs, buf = [], ""
        for ch in raw:
            if ch == "*":
                if buf:
                    segs.append((buf, hl))
                buf, hl = "", not hl
            else:
                buf += ch
        if buf:
            segs.append((buf, hl))
        if segs:
            words.append(segs)
    return words


def _wlen(fnt, word) -> float:
    return sum(fnt.getlength(t) for t, _ in word)


def wrap_rich(words, fnt, max_w):
    lines, cur, cur_w = [], [], 0.0
    space = fnt.getlength(" ")
    for w in words:
        ww = _wlen(fnt, w)
        if cur and cur_w + space + ww > max_w:
            lines.append(cur)
            cur, cur_w = [], 0.0
        cur.append(w)
        cur_w += (space if len(cur) > 1 else 0) + ww
    if cur:
        lines.append(cur)
    return lines


def text_layer(text: str, fnt, max_w: int, color: str, hl: str, align="left", line_h=1.18,
               shadow=True) -> Image.Image:
    lines = wrap_rich(parse_rich(text), fnt, max_w)
    space = fnt.getlength(" ")
    lh = int(fnt.size * line_h)
    widths = [sum(_wlen(fnt, w) for w in ln) + space * (len(ln) - 1) for ln in lines]
    W = int(max(widths or [1])) + 24
    H = lh * len(lines) + int(fnt.size * 0.35) + 16
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for i, ln in enumerate(lines):
        x = 12 + ((W - 24 - widths[i]) / 2 if align == "center" else 0)
        y = 8 + i * lh
        for word in ln:
            for seg, is_hl in word:
                d.text((x, y), seg, font=fnt, fill=rgb(hl if is_hl else color))
                x += fnt.getlength(seg)
            x += space
    if shadow:
        sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
        sh.putalpha(img.getchannel("A").point(lambda a: int(a * 0.55)))
        sh = sh.filter(ImageFilter.GaussianBlur(6))
        out = Image.new("RGBA", img.size, (0, 0, 0, 0))
        out.alpha_composite(sh, (0, 4))
        out.alpha_composite(img)
        return out
    return img


def rounded(size, radius, fill, outline=None, width=0) -> Image.Image:
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(img).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius, fill=fill,
                                          outline=outline, width=width)
    return img


def pill(text: str, fnt, bg: str, fg: str, padx=26, pady=10) -> Image.Image:
    w = int(fnt.getlength(text)) + padx * 2
    h = int(fnt.size * 1.25) + pady * 2
    img = rounded((w, h), h // 2, rgb(bg) + (255,))
    ImageDraw.Draw(img).text((padx, pady - fnt.size * 0.05), text, font=fnt, fill=rgb(fg))
    return img


# ------------------------------------------------------------------ background
_BG_CACHE: dict = {}


def background(theme: dict, W: int, H: int) -> Image.Image:
    key = (tuple(theme.items()), W, H)
    if key in _BG_CACHE:
        return _BG_CACHE[key]
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    t = (x / W * 0.55 + y / H * 0.45)
    c1, c2 = np.array(rgb(theme["bg1"]), np.float32), np.array(rgb(theme["bg2"]), np.float32)
    arr = c1[None, None] * (1 - t[..., None]) + c2[None, None] * t[..., None]
    img = Image.fromarray(arr.clip(0, 255).astype(np.uint8), "RGB").convert("RGBA")
    # glow blobs
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    R = int(max(W, H) * 0.32)
    gd.ellipse([W - R * 1.2, -R * 0.6, W + R * 0.8, R * 1.4], fill=rgb(theme["glow1"]) + (95,))
    gd.ellipse([-R * 0.9, H - R * 1.1, R * 1.1, H + R * 0.9], fill=rgb(theme["glow2"]) + (70,))
    glow = glow.resize((W // 4, H // 4)).filter(ImageFilter.GaussianBlur(R // 10)).resize((W, H), Image.BICUBIC)
    img.alpha_composite(glow)
    # dot grid
    dots = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dd = ImageDraw.Draw(dots)
    step = 46
    for yy in range(step // 2, H, step):
        for xx in range(step // 2, W, step):
            dd.ellipse([xx - 1.6, yy - 1.6, xx + 1.6, yy + 1.6], fill=(255, 255, 255, 22))
    img.alpha_composite(dots)
    # vignette for text contrast
    vig = np.clip(((x - W / 2) ** 2 / (W * 0.75) ** 2 + (y - H / 2) ** 2 / (H * 0.75) ** 2), 0, 1) * 90
    vimg = Image.fromarray(np.dstack([np.zeros_like(vig)] * 3 + [vig]).astype(np.uint8), "RGBA")
    img.alpha_composite(vimg)
    _BG_CACHE[key] = img
    return img


# ------------------------------------------------------------------ scene layout
@dataclass
class Element:
    img: Image.Image
    xy: tuple[int, int]
    t: float = 0.0
    anim: str = "up"          # up | left | pop | fade
    role: str = "text"
    fg: str = "#FFFFFF"
    min_px: int = 0           # smallest glyph size in px (for readability checks)
    meta: dict = field(default_factory=dict)

    @property
    def box(self):
        return [self.xy[0], self.xy[1], self.xy[0] + self.img.width, self.xy[1] + self.img.height]


@dataclass
class SceneLayout:
    elements: list[Element] = field(default_factory=list)


def _header(scene_els, fmt, theme, subject, ep_no, handle):
    F = FORMATS[fmt]
    chip = pill(SUBJECT_TITLES.get(subject, subject).upper(), font("xbold", 28 if fmt == "h" else 30),
                theme["accent"], theme["ink"])
    scene_els.append(Element(chip, (F["mx"], F["header_y"]), 0.0, "fade", "chip", theme["ink"], 28))
    label = f"EP {ep_no:02d}" + (f"  ·  {handle}" if handle else "")
    lf = font("bold", 30)
    lab = text_layer(label, lf, 900, theme["muted"], theme["highlight"], shadow=False)
    scene_els.append(Element(lab, (F["W"] - F["mx"] - lab.width + 12, F["header_y"] + 4), 0.0, "fade",
                             "label", theme["muted"], 30))


def _heading(els, text, fmt, theme, top, t=0.05):
    F = FORMATS[fmt]
    max_w = F["W"] - 2 * F["mx"]
    size = 78 if fmt == "h" else 70
    while size > 48:
        f = font("xbold", size)
        if len(wrap_rich(parse_rich(text), f, max_w)) <= (1 if fmt == "h" else 2):
            break
        size -= 4
    f = font("xbold", size)
    lay = text_layer(text, f, max_w, theme["text"], theme["highlight"])
    els.append(Element(lay, (F["mx"] - 12, top), t, "up", "heading", theme["text"], size))
    bar = rounded((150, 10), 5, rgb(theme["accent"]) + (255,))
    y = top + lay.height + 6
    els.append(Element(bar, (F["mx"], y), t + 0.12, "left", "deco", theme["accent"]))
    return y + 40


def _bullet_cards(bullets, fmt, theme, top, checks=False):
    F = FORMATS[fmt]
    max_w = F["W"] - 2 * F["mx"]
    avail = F["content_bottom"] - top
    for size in range(60 if fmt == "h" else 64, 30, -2):
        f = font("semi", size)
        num = int(size * 1.5)
        gap = int(size * 0.45)
        cards = []
        for i, b in enumerate(bullets):
            txt = text_layer(b, f, max_w - num - 80, theme["text"], theme["highlight"], shadow=False)
            h = max(txt.height + 28, num + 28)
            card = rounded((max_w, h), 26, (255, 255, 255, 26), outline=(255, 255, 255, 46), width=2)
            cd = ImageDraw.Draw(card)
            cy = h // 2
            cd.ellipse([22, cy - num // 2, 22 + num, cy + num // 2], fill=rgb(theme["accent"]))
            if checks:
                s = num * 0.28
                cx0 = 22 + num / 2
                cd.line([(cx0 - s, cy), (cx0 - s * 0.25, cy + s * 0.75), (cx0 + s, cy - s * 0.7)],
                        fill=rgb(theme["ink"]), width=max(4, num // 9), joint="curve")
            else:
                nf = font("xbold", int(num * 0.55))
                n = str(i + 1)
                cd.text((22 + (num - nf.getlength(n)) / 2, cy - nf.size * 0.62), n, font=nf, fill=rgb(theme["ink"]))
            card.alpha_composite(txt, (num + 52, (h - txt.height) // 2))
            cards.append(card)
        total = sum(c.height for c in cards) + gap * (len(cards) - 1)
        if total <= avail:
            return cards, gap, size
    return cards, gap, size


CODE_BG = (13, 17, 28)
# Dracula, with comments brightened: the stock comment colour (#6272A4) is ~3.6:1 on this background.
CODE_OVERRIDES = {"Comment": "#B4C0F0"}


def _lum(c):
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c[0]) + 0.7152 * ch(c[1]) + 0.0722 * ch(c[2])


def contrast_ratio(a, b) -> float:
    la, lb = sorted([_lum(a), _lum(b)], reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _tokenise(code: str, language: str | None):
    try:
        lexer = get_lexer_by_name(language or "text")
    except Exception:  # noqa: BLE001
        lexer = TextLexer()
    style = get_style_by_name("dracula")
    lines, cur = [], []
    for ttype, val in lexer.get_tokens(code):
        parts = str(ttype).split(".")
        col = next((CODE_OVERRIDES[p] for p in parts if p in CODE_OVERRIDES), None)
        if col is None:
            col = "#" + (style.style_for_token(ttype)["color"] or "F8F8F2")
        for j, part in enumerate(val.split("\n")):
            if j > 0:
                lines.append(cur)
                cur = []
            if part:
                cur.append((col, part))
    if cur:
        lines.append(cur)
    while lines and not lines[-1]:
        lines.pop()
    return lines


def _wrap_code(lines, max_cols: int):
    """Soft-wrap token lines at max_cols, breaking after a space or separator when possible.
    Continuation lines are indented 2 spaces."""
    out = []
    for ln in lines:
        chars = [(c, ch) for col_txt in ln for c, ch in [(col_txt[0], x) for x in col_txt[1]]]
        indent = 0
        while True:
            room = max_cols - indent
            if len(chars) <= room:
                piece, chars = chars, []
            else:
                cut = room
                for k in range(room, max(room - 16, 1), -1):
                    if chars[k - 1][1] in " /,=:.;|&-":
                        cut = k
                        break
                piece, chars = chars[:cut], chars[cut:]
            seg, cur_col, buf = ([("#6B7394", "  ")] if indent else []), None, ""
            for c, ch in piece:
                if c != cur_col and buf:
                    seg.append((cur_col, buf))
                    buf = ""
                cur_col, buf = c, buf + ch
            if buf:
                seg.append((cur_col, buf))
            out.append(seg)
            if not chars:
                break
            indent = 2
            while chars and chars[0][1] == " ":
                chars = chars[1:]
        if not ln:
            out[-1] = []
    return [(l, bool("".join(t for _, t in l).strip())) for l in out]


def _code_card(code: str, language: str | None, fmt: str, theme: dict, top: int):
    F = FORMATS[fmt]
    max_w = F["W"] - 2 * F["mx"]
    avail = F["content_bottom"] - top
    code = code.expandtabs(2).rstrip("\n")
    lines = _tokenise(code, language)
    bar_h, pad = 58, 30
    base = len(lines)
    best = None
    for size in range(44 if fmt == "h" else 40, 17, -1):
        f = font("mono", size)
        lh = int(size * 1.42)
        cols = int((max_w - 2 * pad) // f.getlength("M"))
        wrapped = _wrap_code(lines, cols)
        # allow a few wrapped lines (bigger text beats tiny text on a phone), but not a wall of wraps
        if bar_h + pad * 2 + lh * len(wrapped) <= avail and len(wrapped) <= base + 4:
            best = (size, f, lh, wrapped)
            break
    if best is None:
        size = 18
        f = font("mono", size)
        lh = int(size * 1.42)
        best = (size, f, lh, _wrap_code(lines, int((max_w - 2 * pad) // f.getlength("M"))))
    size, f, lh, wrapped = best
    H = bar_h + pad * 2 + lh * len(wrapped)
    card = rounded((max_w, H), 24, CODE_BG + (240,), outline=rgb(theme["accent"]) + (120,), width=2)
    cd = ImageDraw.Draw(card)
    for i, c in enumerate(("#FF5F57", "#FEBC2E", "#28C840")):
        cd.ellipse([26 + i * 30, 21, 44 + i * 30, 39], fill=rgb(c))
    names = {"bash": "terminal", "shell": "terminal", "console": "terminal", "yaml": "config.yaml",
             "java": "Main.java", "python": "app.py", "sql": "query.sql", "properties": "server.properties",
             "json": "config.json", "scala": "Job.scala", "go": "main.go"}
    lab = names.get((language or "").lower(), language or "code")
    lf = font("med", 24)
    cd.text(((max_w - lf.getlength(lab)) / 2, 14), lab, font=lf, fill=(200, 200, 215))
    line_imgs, used = [], set()
    for i, (ln, real) in enumerate(wrapped):
        w = int(sum(f.getlength(t) for _, t in ln)) + 4 or 4
        li = Image.new("RGBA", (max(w, 4), lh), (0, 0, 0, 0))
        ld = ImageDraw.Draw(li)
        x = 0
        for col, t in ln:
            ld.text((x, int(size * 0.12)), t, font=f, fill=rgb(col))
            x += f.getlength(t)
            if t.strip():
                used.add(col)
        line_imgs.append((li, (pad, bar_h + pad + i * lh), real))
    min_cr = min((contrast_ratio(rgb(c), CODE_BG) for c in used), default=21.0)
    return card, line_imgs, size, round(min_cr, 2)


# ------------------------------------------------------------------ diagrams
def _ranks(nodes, edges):
    ids = [n["id"] for n in nodes]
    rank = {i: 0 for i in ids}
    for _ in range(len(ids)):
        changed = False
        for e in edges:
            a, b = e.get("from"), e.get("to")
            if a in rank and b in rank and rank[b] < rank[a] + 1 and rank[a] + 1 < len(ids):
                rank[b] = rank[a] + 1
                changed = True
        if not changed:
            break
    return rank


def _arrow_layer(p0, p1, color, label, lf, width=5):
    """RGBA layer (cropped) with an arrow from p0 to p1 and an optional label pill. Returns (img, (x, y))."""
    pad = 60 + (int(lf.getlength(label)) // 2 if label else 0)
    x0, y0 = min(p0[0], p1[0]) - pad, min(p0[1], p1[1]) - pad
    x1, y1 = max(p0[0], p1[0]) + pad, max(p0[1], p1[1]) + pad
    img = Image.new("RGBA", (int(x1 - x0), int(y1 - y0)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    a = (p0[0] - x0, p0[1] - y0)
    b = (p1[0] - x0, p1[1] - y0)
    d.line([a, b], fill=rgb(color) + (235,), width=width)
    ang = math.atan2(b[1] - a[1], b[0] - a[0])
    L, Wd = 24, 13
    tip = b
    left = (tip[0] - L * math.cos(ang) + Wd * math.sin(ang), tip[1] - L * math.sin(ang) - Wd * math.cos(ang))
    right = (tip[0] - L * math.cos(ang) - Wd * math.sin(ang), tip[1] - L * math.sin(ang) + Wd * math.cos(ang))
    d.polygon([tip, left, right], fill=rgb(color) + (255,))
    if label:
        tw = lf.getlength(label)
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        d.rounded_rectangle([mx - tw / 2 - 14, my - lf.size * 0.75, mx + tw / 2 + 14, my + lf.size * 0.75],
                            lf.size // 2, fill=(10, 12, 24, 230), outline=rgb(color) + (200,), width=2)
        d.text((mx - tw / 2, my - lf.size * 0.62), label, font=lf, fill=(255, 255, 255))
    return img, (int(x0), int(y0))


def _diagram(sc, fmt, theme, top, words, dur, els):
    F = FORMATS[fmt]
    W = F["W"]
    nodes = [n for n in (sc.get("nodes") or []) if n.get("id") and n.get("label")][:8]
    edges = [e for e in (sc.get("edges") or []) if e.get("from") and e.get("to")][:10]
    if not nodes:
        return False
    rank = _ranks(nodes, edges)
    R = max(rank.values()) + 1
    cols = [[n for n in nodes if rank[n["id"]] == r] for r in range(R)]
    area_x0, area_x1 = F["mx"], W - F["mx"]
    area_y0, area_y1 = top + 10, F["content_bottom"]
    aw, ah = area_x1 - area_x0, area_y1 - area_y0
    horizontal = fmt == "h"
    if horizontal:     # ranks are columns, left -> right
        gap_r = 120
        bw = min(440, (aw - gap_r * (R - 1)) // R)
        per = max(len(c) for c in cols)
        bh = min(190, (ah - 34 * (per - 1)) // per)
    else:              # ranks are rows, top -> bottom
        per = max(len(c) for c in cols)
        bw = min(460, (aw - 26 * (per - 1)) // per)
        gap_r = 110
        bh = min(200, (ah - gap_r * (R - 1)) // R)
        if bh < 110:  # many rows: tighten the gaps first, then shrink boxes so it always fits
            gap_r = max(44, (ah - 110 * R) // max(1, R - 1))
            bh = min(200, (ah - gap_r * (R - 1)) // R)
    # place boxes
    pos = {}
    for r, col in enumerate(cols):
        n = len(col)
        for i, node in enumerate(col):
            if horizontal:
                total_w = R * bw + (R - 1) * gap_r
                x = area_x0 + (aw - total_w) // 2 + r * (bw + gap_r)
                total_h = n * bh + (n - 1) * 30
                y = area_y0 + (ah - total_h) // 2 + i * (bh + 30)
            else:
                total_w = n * bw + (n - 1) * 30
                x = area_x0 + (aw - total_w) // 2 + i * (bw + 30)
                total_h = R * bh + (R - 1) * gap_r
                y = area_y0 + max(0, (ah - total_h) // 2) + r * (bh + gap_r)
            pos[node["id"]] = (x, y)
    # node visuals
    times = reveal_times([n["label"] + " " + n.get("sub", "") for n in nodes], words, dur)
    # reveal in rank order (sources first) but keep narration sync where it is later
    order = sorted(range(len(nodes)), key=lambda i: (rank[nodes[i]["id"]], i))
    t_prev, node_t = 0.25, {}
    for i in order:
        t = max(times[i], t_prev + 0.35)
        node_t[nodes[i]["id"]] = min(t, LEAD + dur - 0.8)
        t_prev = node_t[nodes[i]["id"]]
    min_px = 99
    for i, node in enumerate(nodes):
        x, y = pos[node["id"]]
        box = rounded((bw, bh), 26, rgb(theme["accent"]) + (46,), outline=rgb(theme["accent"]) + (255,), width=4)
        bd = ImageDraw.Draw(box)
        sub = node.get("sub") or ""
        if bh < 100:  # short boxes (many rows): label only, so text never spills out of the box
            sub = ""
        for size in range(56 if horizontal else 50, 27, -2):
            lfnt = font("xbold", size)
            sfnt = font("semi", max(26, int(size * 0.64)))
            fits_h = lfnt.size * 1.2 + (sfnt.size * 1.25 if sub else 0) <= bh - 14
            if lfnt.getlength(node["label"]) <= bw - 36 and (not sub or sfnt.getlength(sub) <= bw - 30) and fits_h:
                break
        lh = lfnt.size * 1.2 + (sfnt.size * 1.25 if sub else 0)
        ty = (bh - lh) / 2
        bd.text(((bw - lfnt.getlength(node["label"])) / 2, ty - lfnt.size * 0.1), node["label"], font=lfnt,
                fill=rgb(theme["text"]))
        if sub:
            bd.text(((bw - sfnt.getlength(sub)) / 2, ty + lfnt.size * 1.2), sub, font=sfnt,
                    fill=rgb(theme["highlight"]))
        min_px = min(min_px, sfnt.size if sub else lfnt.size)
        els.append(Element(box, (x, y), node_t[node["id"]], "pop", "diagram_node", theme["text"],
                           sfnt.size if sub else lfnt.size))
    # edges
    ef = font("bold", 30)
    for e in edges:
        if e["from"] not in pos or e["to"] not in pos:
            continue
        (ax, ay), (bx, by) = pos[e["from"]], pos[e["to"]]
        if horizontal:
            p0 = (ax + bw + 6, ay + bh / 2)
            p1 = (bx - 8, by + bh / 2) if bx > ax else (bx + bw / 2, by - 8 if by > ay else by + bh + 8)
        else:
            p0 = (ax + bw / 2, ay + bh + 6)
            p1 = (bx + bw / 2, by - 8) if by > ay else (bx - 8 if bx > ax else bx + bw + 8, by + bh / 2)
        img, xy = _arrow_layer(p0, p1, theme["highlight"], (e.get("label") or "")[:18], ef)
        t = max(node_t[e["from"]], node_t[e["to"]]) + 0.15
        els.append(Element(img, xy, t, "fade", "diagram_edge", "#FFFFFF", ef.size if e.get("label") else 0))
    return True


def layout_scene(sc: dict, script: dict, fmt: str, theme: dict, ep_no: int, handle: str,
                 words: list[dict], dur: float) -> SceneLayout:
    F = FORMATS[fmt]
    W, H = F["W"], F["H"]
    L = SceneLayout()
    els = L.elements
    subject = script["subject"]
    kind = sc["kind"]

    if kind == "title":
        chip = pill(SUBJECT_TITLES.get(subject, subject).upper() + f"  ·  EP {ep_no:02d}",
                    font("xbold", 34 if fmt == "h" else 36), theme["accent"], theme["ink"], padx=34, pady=12)
        cy = 250 if fmt == "h" else 400
        els.append(Element(chip, ((W - chip.width) // 2, cy), 0.0, "pop", "chip", theme["ink"], 34))
        max_w = W - 2 * F["mx"] - (160 if fmt == "h" else 0)
        size = 112 if fmt == "h" else 100
        while size > 60:
            hf = font("xbold", size)
            if len(wrap_rich(parse_rich(sc["heading"]), hf, max_w)) <= 3:
                break
            size -= 6
        head = text_layer(sc["heading"], font("xbold", size), max_w, theme["text"], theme["highlight"], "center")
        hy = cy + chip.height + (50 if fmt == "h" else 90)
        els.append(Element(head, ((W - head.width) // 2, hy), 0.18, "pop", "title", theme["text"], size))
        sub = script.get("hook") or " · ".join(sc.get("bullets") or [])
        subl = text_layer(sub, font("bold", 50 if fmt == "h" else 52), max_w, theme["highlight"],
                          theme["accent"], "center")
        sy = hy + head.height + 26
        els.append(Element(subl, ((W - subl.width) // 2, sy), 0.5, "up", "subtitle", theme["highlight"], 50))
        return L

    _header(els, fmt, theme, subject, ep_no, handle)
    top = _heading(els, sc["heading"], fmt, theme, F["heading_y"])

    if kind == "code" and sc.get("code"):
        card, lines, size, min_cr = _code_card(sc["code"], sc.get("language"), fmt, theme, top)
        x0 = F["mx"]
        top += max(0, (F["content_bottom"] - top - card.height) // (2 if fmt == "v" else 3))
        els.append(Element(card, (x0, top), 0.25, "up", "code_card", "#F8F8F2", size,
                           {"min_token_contrast": min_cr}))
        real = [l for l in lines]
        n = max(1, sum(1 for _, _, nonblank in real if nonblank))
        start, end = 0.6, max(1.2, min(dur * 0.55, 0.6 + n * 0.55))
        k = 0
        for li, (dx, dy), nonblank in real:
            t = start + (end - start) * (k / max(1, n - 1)) if n > 1 else start
            els.append(Element(li, (x0 + dx, top + dy), t, "left", "code", "#F8F8F2", size))
            if nonblank:
                k += 1
        return L

    if kind == "diagram" and _diagram(sc, fmt, theme, top, words, dur, els):
        return L

    bullets = sc.get("bullets") or []
    if not bullets:  # safety net: never render an empty slide
        bullets = [x.strip() + "." for x in re.split(r"(?<=[.!?])\s+", sc.get("narration", "")) if x.strip()][:3]
        bullets = [b if len(b) <= 60 else b[:57].rsplit(" ", 1)[0] + "…" for b in bullets]
    checks = kind == "summary"
    if kind == "summary":
        reserve = 120
        F_cb = F["content_bottom"]
        FORMATS[fmt]["content_bottom"] = F_cb - reserve
        cards, gap, size = _bullet_cards(bullets, fmt, theme, top, checks=True)
        FORMATS[fmt]["content_bottom"] = F_cb
    else:
        cards, gap, size = _bullet_cards(bullets, fmt, theme, top)
    times = reveal_times(bullets, words, dur)
    y = top
    if cards:
        block = sum(c.height for c in cards) + gap * (len(cards) - 1) + (140 if kind == "summary" else 0)
        y = top + max(0, (F["content_bottom"] - top - block) // (2 if fmt == "v" else 3))
    for card, t in zip(cards, times):
        els.append(Element(card, (F["mx"], y), t, "left", "bullet", theme["text"], size))
        y += card.height + gap
    if kind == "summary":
        cta = pill("FOLLOW FOR A NEW TUTORIAL EVERY DAY", font("xbold", 30 if fmt == "h" else 28),
                   theme["highlight"], theme["ink"], padx=34, pady=16)
        cy = min(y + 20, F["content_bottom"] - cta.height)
        els.append(Element(cta, ((W - cta.width) // 2, cy), max(times[-1] + 0.8 if times else 1.0, dur * 0.6),
                           "pop", "cta", theme["ink"], 30))
    return L


STOP = set("this that with from your have will they them then than what when which into about also just "
           "like more most each every their there these those here only very much many make makes using used".split())


def reveal_times(bullets: list[str], words: list[dict], dur: float) -> list[float]:
    """Reveal each bullet when the narrator first mentions it (keyword match), else spread evenly."""
    n = len(bullets)
    if not n:
        return []
    norm = [re.sub(r"[^a-z0-9]", "", w["w"].lower()) for w in words]
    out, ptr, last = [], 0, 0.25
    for i, b in enumerate(bullets):
        keys = [re.sub(r"[^a-z0-9]", "", k.lower()) for k in re.sub(r"\*", "", b).split()]
        keys = [k[:5] for k in keys if len(k) >= 4 and k not in STOP]
        t = None
        for j in range(ptr, len(norm)):
            if any(norm[j].startswith(k) for k in keys):
                t, ptr = LEAD + words[j]["s"] - 0.2, j + 1
                break
        fallback = LEAD + dur * (i + 0.3) / (n + 0.4)
        if t is None or t < last + 0.5:
            t = max(fallback, last + 0.6)
        t = min(t, LEAD + dur - 0.6)
        out.append(max(0.3, t))
        last = out[-1]
    return out


# ------------------------------------------------------------------ frames
def compose(bg: Image.Image, els: list[Element], t: float, scene_end: float) -> Image.Image:
    frame = bg.copy()
    fo = min(1.0, max(0.0, (scene_end - t) / FADE_OUT))
    for e in els:
        if t < e.t:
            continue
        p = min(1.0, (t - e.t) / ANIM)
        img, (x, y) = e.img, e.xy
        alpha = ease_out(min(1.0, p * 1.6)) * fo
        if e.anim == "up":
            y += int(46 * (1 - ease_out(p)))
        elif e.anim == "left":
            x -= int(60 * (1 - ease_out(p)))
        elif e.anim == "pop" and p < 1:
            s = max(0.05, 0.75 + 0.25 * ease_back(p))
            nw, nh = max(1, int(img.width * s)), max(1, int(img.height * s))
            x += (img.width - nw) // 2
            y += (img.height - nh) // 2
            img = img.resize((nw, nh), Image.BILINEAR)
        if alpha < 0.999:
            img = img.copy()
            img.putalpha(img.getchannel("A").point(lambda a, k=alpha: int(a * k)))
        if alpha > 0.003:
            if x < 0 or y < 0:
                img = img.crop((max(0, -x), max(0, -y), img.width, img.height))
                x, y = max(0, x), max(0, y)
            frame.alpha_composite(img, (x, y))
    return frame


def animating(els, t, scene_end) -> bool:
    if scene_end - t < FADE_OUT:
        return True
    return any(e.t <= t < e.t + ANIM for e in els)


# ------------------------------------------------------------------ captions (ASS)
def chunk_words(words: list[dict], max_chars: int, fnt=None, max_px: float = 1e9) -> list[list[dict]]:
    chunks, cur = [], []
    for w in words:
        trial = " ".join(x["w"] for x in cur + [w])
        too_wide = fnt is not None and fnt.getlength(trial) > max_px
        if cur and (too_wide or len(trial) > max_chars or cur[-1]["w"][-1:] in ".!?" or
                    (cur[-1]["w"][-1:] in ",;:" and len(trial) > max_chars * 0.55)):
            chunks.append(cur)
            cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    return chunks


def ts(t: float) -> str:
    t = max(0.0, t)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def build_ass(fmt: str, theme: dict, words: list[dict], total: float, scene_spans) -> str:
    F = FORMATS[fmt]
    W, H = F["W"], F["H"]
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Poppins ExtraBold,{F['cap_size']},&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,0,0,0,0,100,100,0,0,1,{7 if fmt == 'v' else 6},3,2,{F['mx']},{F['mx']},{F['cap_marginv']},1
Style: Bar,Poppins ExtraBold,10,{ass_color(theme['accent'])},&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    total_ms = int(total * 1000)
    ev.append(f"Dialogue: 0,{ts(0)},{ts(total)},Bar,,0,0,0,,{{\\an7\\pos(0,0)\\fscx0\\t(0,{total_ms},\\fscx100)\\p1}}m 0 0 l {W} 0 {W} 12 0 12{{\\p0}}")
    hl = ass_color(theme["highlight"])
    cap_events = []
    cap_font = font("xbold", int(F["cap_size"] * 1.08))
    for chunk in chunk_words(words, F["cap_chars"], cap_font, W - 2 * F["mx"] - 40):
        for i, w in enumerate(chunk):
            start = w["s"]
            end = chunk[i + 1]["s"] if i + 1 < len(chunk) else min(w["e"] + 0.35, w["e"] + 1.0)
            # don't let a chunk bleed into the next scene's fade
            for s0, s1 in scene_spans:
                if s0 <= start < s1:
                    end = min(end, s1 - FADE_OUT)
            if end <= start:
                continue
            parts = []
            for j, x in enumerate(chunk):
                word = x["w"].replace("{", "(").replace("}", ")")
                if j == i:
                    parts.append(f"{{\\c{hl}\\fscx108\\fscy108}}{word}{{\\r}}")
                else:
                    parts.append(word)
            pop = "{\\fscx88\\fscy88\\t(0,90,\\fscx100\\fscy100)}" if i == 0 else ""
            chunk_w = cap_font.getlength(" ".join(x["w"] for x in chunk))
            if chunk_w > W - 2 * F["mx"] - 40:
                pop += "{\\fs%d}" % int(F["cap_size"] * (W - 2 * F["mx"] - 40) / chunk_w)
            cap_events.append([start, end, f"{pop}{' '.join(parts)}"])
    for k, e in enumerate(cap_events):
        if k + 1 < len(cap_events):
            e[1] = min(e[1], cap_events[k + 1][0])
        if e[1] - e[0] >= 0.02:
            ev.append(f"Dialogue: 1,{ts(e[0])},{ts(e[1])},Cap,,0,0,0,,{e[2]}")
    return head + "\n".join(ev) + "\n"


# ------------------------------------------------------------------ audio
def _decode(path: Path) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", "48000", "-"],
                       capture_output=True, check=True)
    return np.frombuffer(r.stdout, np.float32)


def master_audio(clips: list[tuple[float, Path]], total: float, out: Path, cfg: dict) -> Path:
    import soundfile as sf
    buf = np.zeros(int(total * 48000) + 48000, np.float32)
    for start, p in clips:
        a = _decode(p)
        i = int(start * 48000)
        buf[i:i + len(a)] += a[: len(buf) - i]
    raw = out.with_suffix(".raw.wav")
    sf.write(raw, buf[: int(total * 48000)], 48000)
    music = cfg["video"].get("music_file")
    src = raw
    if music and (ROOT / music).exists():
        mixed = out.with_suffix(".mix.wav")
        vol = cfg["video"].get("music_volume_db", -24)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(raw), "-stream_loop", "-1", "-i", str(ROOT / music),
                        "-filter_complex",
                        f"[1:a]aformat=sample_rates=48000:channel_layouts=mono,volume={vol}dB,"
                        f"afade=t=out:st={max(0, total - 2)}:d=2[m];"
                        "[m][0:a]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[d];"
                        "[0:a][d]amix=inputs=2:duration=first:normalize=0[o]",
                        "-map", "[o]", "-t", f"{total:.3f}", str(mixed)], check=True)
        src = mixed
    # two-pass EBU R128 loudness normalisation -> -14 LUFS, -1.5 dBTP (YouTube/IG/FB/LinkedIn friendly)
    target = cfg["video"].get("loudness_lufs", -14)
    m = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(src), "-af",
                        f"loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True)
    js = json.loads(m.stderr[m.stderr.rfind("{"): m.stderr.rfind("}") + 1])
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-af",
                    f"loudnorm=I={target}:TP=-1.5:LRA=11:measured_I={js['input_i']}:measured_TP={js['input_tp']}:"
                    f"measured_LRA={js['input_lra']}:measured_thresh={js['input_thresh']}:"
                    f"offset={js['target_offset']}:linear=true,aresample=48000",
                    "-ac", "2", str(out)], check=True)
    raw.unlink(missing_ok=True)
    return out


# ------------------------------------------------------------------ thumbnail
def render_thumbnail(script: dict, theme: dict, ep_no: int, out: Path) -> Path:
    """Bold, readable-at-phone-size thumbnail: subject chip, a 2-4 line hook, EP + 5 MIN badges."""
    W, H = 1280, 720
    img = background(theme, W, H).copy()
    # big soft accent ring on the right for depth
    ring = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    rd = ImageDraw.Draw(ring)
    rd.ellipse([W - 430, 120, W + 170, 720], outline=rgb(theme["accent"]) + (150,), width=40)
    rd.ellipse([W - 330, 220, W + 70, 620], fill=rgb(theme["glow1"]) + (70,))
    img.alpha_composite(ring.filter(ImageFilter.GaussianBlur(4)))
    subj = SUBJECT_TITLES.get(script["subject"], script["subject"]).upper()
    chip = pill(subj, font("xbold", 38), theme["accent"], theme["ink"], padx=30, pady=12)
    img.alpha_composite(chip, (60, 50))
    hook = script.get("hook") or script["title"]
    if "*" not in hook:  # highlight the longest word if none marked
        ws = hook.split()
        k = max(range(len(ws)), key=lambda i: len(ws[i]))
        ws[k] = f"*{ws[k]}*"
        hook = " ".join(ws)
    size = 132
    while size > 70:
        f = font("xbold", size)
        if len(wrap_rich(parse_rich(hook), f, 1080)) <= 3:
            break
        size -= 6
    txt = text_layer(hook, font("xbold", size), 1080, theme["text"], theme["highlight"], line_h=1.08)
    ty = 50 + chip.height + max(20, (H - 160 - chip.height - txt.height) // 2)
    img.alpha_composite(txt, (48, ty))
    ep = pill(f"EP {ep_no:02d}", font("xbold", 42), theme["highlight"], theme["ink"], padx=28, pady=12)
    img.alpha_composite(ep, (60, H - ep.height - 44))
    mins = pill("5 MIN", font("xbold", 42), "#FFFFFF", theme["ink"], padx=28, pady=12)
    img.alpha_composite(mins, (60 + ep.width + 18, H - mins.height - 44))
    img.convert("RGB").save(out, quality=90, optimize=True)
    return out


# ------------------------------------------------------------------ Shorts teaser
def render_short(out_dir: Path, scenes: list[dict], script: dict, theme: dict, cfg: dict) -> Path | None:
    """<=60 s vertical teaser: the Reel cut at a scene boundary (hook + first idea), then a 3 s end card
    pointing to the full tutorial. Uploaded as a YouTube Short that links to the full video."""
    src = out_dir / "video_9x16.mp4"
    max_len = float(cfg["platforms"]["youtube"].get("short_max_s", 55))
    ends = [s["end"] for s in scenes if s["end"] <= max_len]
    cut = ends[-1] if ends and ends[-1] >= 20 else min(max_len, scenes[-1]["end"])
    if cut < 10:
        return None
    # end card
    W, H = 1080, 1920
    card = background(theme, W, H).copy()
    d = ImageDraw.Draw(card)
    subj = SUBJECT_TITLES.get(script["subject"], script["subject"]).upper()
    chip = pill(subj, font("xbold", 40), theme["accent"], theme["ink"], padx=34, pady=14)
    card.alpha_composite(chip, ((W - chip.width) // 2, 420))
    big = text_layer("Watch the *full 5-min* tutorial", font("xbold", 92), W - 200, theme["text"],
                     theme["highlight"], "center")
    card.alpha_composite(big, ((W - big.width) // 2, 560))
    # play button (drawn, so no special glyph is needed)
    cx, cy, r = W // 2, 560 + big.height + 170, 120
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=rgb(theme["highlight"]))
    d.polygon([(cx - 38, cy - 60), (cx - 38, cy + 60), (cx + 66, cy)], fill=rgb(theme["ink"]))
    sub = text_layer("Link in the description", font("bold", 50), W - 200, theme["muted"], theme["highlight"], "center")
    card.alpha_composite(sub, ((W - sub.width) // 2, cy + r + 50))
    if cfg.get("channel_handle"):
        h = text_layer(cfg["channel_handle"], font("bold", 46), W - 200, theme["text"], theme["highlight"], "center")
        card.alpha_composite(h, ((W - h.width) // 2, cy + r + 130))
    end_png = out_dir / "short_end.png"
    card.convert("RGB").save(end_png)
    # spoken call to action over the end card (a silent end card is dead air -> swipe away)
    cta_wav, _, _ = synthesize("Watch the full five minute tutorial. The link is in the description.",
                               out_dir / "short_cta.wav", cfg)
    end_len = max(3.0, _decode(cta_wav).shape[0] / 48000 + 0.6)
    out = out_dir / "video_short.mp4"
    fc = (f"[0:v]fps=30,format=yuv420p,setsar=1[v0];"
          f"[1:v]fps=30,scale={W}:{H},format=yuv420p,setsar=1,fade=t=in:st=0:d=0.3[v1];"
          f"[0:a]aresample=48000,afade=t=out:st={max(0, cut - 0.4):.2f}:d=0.4[a0];"
          f"[2:a]aresample=48000,aformat=channel_layouts=stereo,adelay=150|150,apad,"
          f"atrim=0:{end_len:.3f},loudnorm=I={cfg['video'].get('loudness_lufs', -14)}:TP=-1.5[a1];"
          f"[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-t", f"{cut:.3f}", "-i", str(src),
                    "-loop", "1", "-framerate", "30", "-t", f"{end_len:.3f}", "-i", str(end_png),
                    "-i", str(cta_wav),
                    "-filter_complex", fc, "-map", "[v]", "-map", "[a]",
                    "-c:v", "libx264", "-profile:v", "high", "-preset", cfg["video"].get("preset", "veryfast"),
                    "-crf", "20", "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709",
                    "-color_trc", "bt709", "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                    "-movflags", "+faststart", str(out)], check=True)
    end_png.unlink(missing_ok=True)
    cta_wav.unlink(missing_ok=True)
    return out


# ------------------------------------------------------------------ main entry
def build_video(script: dict, cfg: dict, ep_no: int, out_dir: Path, tts_engine: str | None = None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    subject = script["subject"]
    theme = {**THEMES.get(subject, THEMES["kafka"]), **(cfg["video"].get("theme_overrides", {}).get(subject, {}))}
    fps = int(cfg["video"].get("fps", 30))
    handle = cfg["channel_handle"]

    # 1) voice every scene, build the timeline
    scenes, clips, all_words, t = [], [], [], 0.0
    engines = set()
    n_sc = len(script["scenes"])
    for i, sc in enumerate(script["scenes"]):
        print(f"  voice: scene {i + 1}/{n_sc}…", flush=True)
        wav, words, eng = synthesize(sc["narration"], out_dir / f"s{i:02d}.wav", cfg, tts_engine)
        engines.add(eng)
        dur = _decode(wav).shape[0] / 48000
        length = LEAD + dur + TAIL
        scenes.append({"i": i, "start": t, "end": t + length, "speech": dur, "words": words})
        clips.append((t + LEAD, wav))
        all_words += [{"w": w["w"], "s": round(t + LEAD + w["s"], 3), "e": round(t + LEAD + w["e"], 3)} for w in words]
        t += length
    total = t
    audio = master_audio(clips, total, out_dir / "master.wav", cfg)
    for _, p in clips:
        p.unlink(missing_ok=True)
    spans = [(s["start"], s["end"]) for s in scenes]

    layout_out, outputs = {}, {}
    for fmt, F in FORMATS.items():
        if fmt.startswith("_"):
            continue
        W, H = F["W"], F["H"]
        bg = background(theme, W, H)
        ass = out_dir / f"captions_{fmt}.ass"
        ass.write_text(build_ass(fmt, theme, all_words, total, spans), encoding="utf-8")
        layouts = [layout_scene(sc, script, fmt, theme, ep_no, handle, scenes[i]["words"], scenes[i]["speech"])
                   for i, sc in enumerate(script["scenes"])]
        layout_out[fmt] = {
            "size": [W, H],
            "caption": {"font_px": F["cap_size"], "margin_v": F["cap_marginv"], "max_chars": F["cap_chars"],
                        "box": [F["mx"], H - F["cap_marginv"] - int(F["cap_size"] * 1.4), W - F["mx"], H - F["cap_marginv"] + 10]},
            "scenes": [{"kind": sc["kind"], "start": scenes[i]["start"], "end": scenes[i]["end"],
                        "elements": [{"role": e.role, "box": e.box, "fg": e.fg, "px": e.min_px, "t": e.t, **e.meta}
                                     for e in layouts[i].elements]}
                       for i, sc in enumerate(script["scenes"])],
        }
        final = out_dir / F["file"]
        # relative, forward-slash path: a Windows "C:\\..." path would break ffmpeg's filter parser
        fonts_rel = os.path.relpath(FONTS, out_dir).replace("\\", "/")
        vf = (f"ass={ass.name}:fontsdir={fonts_rel},"
              "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p")
        cmd = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
               "-r", str(fps), "-i", "-", "-i", str(audio), "-vf", vf,
               "-c:v", "libx264", "-profile:v", "high", "-preset", cfg["video"].get("preset", "veryfast"),
               "-crf", str(cfg["video"].get("crf", 18)), "-maxrate", "12M", "-bufsize", "24M",
               "-g", str(fps * 2), "-keyint_min", str(fps * 2), "-sc_threshold", "0",
               "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
               "-c:a", "aac", "-b:a", F["abr"], "-ar", "48000", "-ac", "2",
               "-t", f"{total:.3f}", "-movflags", "+faststart", final.name]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, cwd=out_dir)
        n_frames = int(math.ceil(total * fps))
        si, cache_key, cache_bytes = 0, None, None
        label = "16:9" if fmt == "h" else "9:16"
        next_pct = 0
        for k in range(n_frames):
            pct = int(100 * k / n_frames)
            if pct >= next_pct:
                print(f"  rendering {label}: {pct}%", flush=True)
                next_pct += 10
            tt = k / fps
            while si < len(scenes) - 1 and tt >= scenes[si]["end"]:
                si += 1
            rel = tt - scenes[si]["start"]
            end_rel = scenes[si]["end"] - scenes[si]["start"]
            els = layouts[si].elements
            if animating(els, rel, end_rel):
                data = compose(bg, els, rel, end_rel).convert("RGB").tobytes()
                cache_key = None
            else:
                key = (si, sum(1 for e in els if e.t <= rel))
                if key != cache_key:
                    cache_bytes = compose(bg, els, rel, end_rel).convert("RGB").tobytes()
                    cache_key = key
                data = cache_bytes
            proc.stdin.write(data)
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError(f"ffmpeg failed for {final}")
        outputs[fmt] = final
        print(f"  rendering {label}: done", flush=True)
        # keep one still per scene for QA/AI review
        for i, sc in enumerate(script["scenes"]):
            end_rel = scenes[i]["end"] - scenes[i]["start"]
            compose(bg, layouts[i].elements, end_rel - FADE_OUT - 0.01, end_rel).convert("RGB").save(
                out_dir / f"still_{fmt}_{i:02d}.jpg", quality=88)

    thumb = render_thumbnail(script, theme, ep_no, out_dir / "thumbnail.jpg")
    (out_dir / "layout.json").write_text(json.dumps(layout_out, indent=1))
    (out_dir / "timeline.json").write_text(json.dumps({
        "total": total, "fps": fps, "tts_engines": sorted(engines),
        "scenes": [{k: v for k, v in s.items() if k != "words"} for s in scenes],
        "words": all_words}, indent=1))
    short = None
    if cfg["platforms"]["youtube"].get("shorts", True):
        print("  rendering Shorts teaser…", flush=True)
        short = render_short(out_dir, scenes, script, theme, cfg)
    return {"horizontal": outputs["h"], "vertical": outputs["v"], "thumbnail": thumb, "seconds": total,
            "tts_engines": sorted(engines), "short": short, "dir": out_dir}
