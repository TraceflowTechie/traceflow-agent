"""Runs all QA checks for an episode folder and writes qa_report.json + qa_report.html."""
from __future__ import annotations

import base64
import html
import json
import os
from datetime import datetime
from pathlib import Path

import yaml

from .checks import Collector, check_captions, check_file, check_layout, check_script

HERE = Path(__file__).resolve().parent


def load_standards() -> dict:
    return yaml.safe_load((HERE / "standards.yaml").read_text())


def run_qa(ep: Path, platforms: list[str] | None = None, ai: bool = True, ai_model: str = "claude-sonnet-5-5",
           min_ai_score: int = 75) -> dict:
    from agent.publishers import caption  # same caption builder the publishers use

    ep = Path(ep)
    std = load_standards()
    platforms = list(platforms or [p for p in std["outputs"] if p != "youtube_short"])
    if "youtube" in platforms and (ep / "video_short.mp4").exists():
        platforms.append("youtube_short")
    c = Collector()
    cache: dict = {}
    for name in platforms:
        check_file(c, ep, name, std["outputs"][name], std, cache)
    check_layout(c, ep, std)
    check_captions(c, ep, std)
    check_script(c, ep, std, caption)

    ai_result = None
    if ai and os.environ.get("ANTHROPIC_API_KEY"):
        from .ai_review import review
        try:
            ai_result = review(ep, ai_model)
            crit = [i for i in ai_result["issues"] if i["severity"] == "critical"]
            c.add("ai.score", "ai_review", ai_result["overall"] >= min_ai_score, "AI editor overall score",
                  ai_result["overall"], f">= {min_ai_score}")
            c.add("ai.critical", "ai_review", not crit, "no critical issues (accuracy/readability)",
                  [i["detail"] for i in crit][:5], "none")
        except Exception as e:  # noqa: BLE001
            c.add("ai.review", "ai_review", False, f"AI review failed to run: {e}", warn_only=True)
    else:
        c.skip("ai.review", "ai_review", "AI review skipped (no ANTHROPIC_API_KEY or disabled)")

    items = [i.dict() for i in c.items]
    fails = [i for i in items if i["status"] == "FAIL"]
    warns = [i for i in items if i["status"] == "WARN"]
    scored = [i for i in items if i["status"] in ("PASS", "FAIL", "WARN")]
    score = round(100 * sum(1 if i["status"] == "PASS" else 0.5 if i["status"] == "WARN" else 0 for i in scored)
                  / max(1, len(scored)))
    report = {
        "episode": ep.name, "checked_at": datetime.now().isoformat(timespec="seconds"),
        "standards_version": std["version"], "verdict": "FAIL" if fails else "PASS",
        "score": score, "counts": {s: sum(1 for i in items if i["status"] == s) for s in ("PASS", "WARN", "FAIL", "SKIP")},
        "platform_ready": {p: not any(i["status"] == "FAIL" and i["target"] in (p, "all") for i in items)
                           for p in platforms},
        "checks": items, "ai_review": ai_result,
        "feedback": feedback_text(fails, warns, ai_result),
    }
    (ep / "qa_report.json").write_text(json.dumps(report, indent=2, default=str))
    (ep / "qa_report.html").write_text(render_html(ep, report))
    return report


def feedback_text(fails, warns, ai) -> str:
    lines = [f"- [FAIL] {f['id']}: {f['message']} (got {f['value']}, expected {f['expected']})" for f in fails]
    lines += [f"- [WARN] {w['id']}: {w['message']} (got {w['value']})" for w in warns]
    if ai:
        lines += [f"- [AI {i['severity']}] {i.get('area','')}: {i['detail']} -> {i['fix']}" for i in ai["issues"]
                  if i["severity"] in ("critical", "major")]
    return "\n".join(lines)


def _img64(p: Path, w: int) -> str:
    from PIL import Image
    import io
    im = Image.open(p).convert("RGB")
    im.thumbnail((w, w * 2))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=75)
    return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()


def render_html(ep: Path, r: dict) -> str:
    color = {"PASS": "#16a34a", "WARN": "#d97706", "FAIL": "#dc2626", "SKIP": "#64748b"}
    rows = "".join(
        f"<tr><td><span class='b' style='background:{color[i['status']]}'>{i['status']}</span></td>"
        f"<td>{html.escape(i['category'])}</td><td>{html.escape(i['target'])}</td><td>{html.escape(i['message'])}</td>"
        f"<td><code>{html.escape(str(i['value']))[:160]}</code></td><td><code>{html.escape(str(i['expected']))[:120]}</code></td></tr>"
        for i in sorted(r["checks"], key=lambda x: ["FAIL", "WARN", "PASS", "SKIP"].index(x["status"])))
    plats = "".join(f"<span class='b' style='background:{'#16a34a' if ok else '#dc2626'}'>{p}: {'ready' if ok else 'blocked'}</span> "
                    for p, ok in r["platform_ready"].items())
    ai = r.get("ai_review")
    ai_html = "<p>AI review skipped.</p>"
    if ai:
        sc = " · ".join(f"{k.replace('_',' ')} <b>{v}</b>" for k, v in ai["scores"].items())
        iss = "".join(f"<li><b>{html.escape(i['severity'])}</b> {html.escape(i.get('area',''))}: {html.escape(i['detail'])}"
                      f" <i>→ {html.escape(i['fix'])}</i></li>" for i in ai["issues"])
        ai_html = f"<p>Overall <b>{ai['overall']}</b>/100 — {sc}</p><p>{html.escape(ai['summary'])}</p><ul>{iss}</ul>"
    stills_h = "".join(f"<img src='{_img64(p, 480)}'>" for p in sorted(ep.glob("still_h_*.jpg")))
    stills_v = "".join(f"<img class='v' src='{_img64(p, 200)}'>" for p in sorted(ep.glob("still_v_*.jpg")))
    thumb = f"<img src='{_img64(ep / 'thumbnail.jpg', 480)}'>" if (ep / "thumbnail.jpg").exists() else ""
    vcol = "#16a34a" if r["verdict"] == "PASS" else "#dc2626"
    return f"""<!DOCTYPE html><html><head><meta charset='utf-8'><title>QA – {html.escape(r['episode'])}</title>
<style>body{{font-family:system-ui,sans-serif;margin:32px;color:#0f172a;background:#f8fafc}}
h1{{margin:0}} .v{{height:360px}} img{{border-radius:8px;margin:4px;box-shadow:0 1px 4px #0003}}
table{{border-collapse:collapse;width:100%;background:#fff;font-size:14px}} td,th{{padding:6px 8px;border-bottom:1px solid #e2e8f0;text-align:left;vertical-align:top}}
.b{{color:#fff;border-radius:6px;padding:2px 8px;font-size:12px;font-weight:700;display:inline-block}}
.card{{background:#fff;border-radius:12px;padding:16px 20px;margin:16px 0;box-shadow:0 1px 3px #0001}}
code{{font-size:12px;color:#334155}}</style></head><body>
<h1>QA report · {html.escape(r['episode'])}</h1>
<div class='card'><span class='b' style='background:{vcol};font-size:20px'>{r['verdict']}</span>
&nbsp; score <b>{r['score']}</b>/100 · {r['counts']['PASS']} pass · {r['counts']['WARN']} warn · {r['counts']['FAIL']} fail · {r['counts']['SKIP']} skipped
· standards {html.escape(r['standards_version'])} · {r['checked_at']}<p>{plats}</p></div>
<div class='card'><h3>AI editor review</h3>{ai_html}</div>
<div class='card'><h3>Checks</h3><table><tr><th>Status</th><th>Area</th><th>Platform</th><th>Check</th><th>Measured</th><th>Standard</th></tr>{rows}</table></div>
<div class='card'><h3>Thumbnail</h3>{thumb}<h3>16:9 scenes</h3>{stills_h}<h3>9:16 Reel scenes</h3>{stills_v}</div>
</body></html>"""
