"""TechTube Agent — daily Kafka / Confluent / Kubernetes / Flink tutorials on autopilot.

Usage:
  python -m agent.main run                      # full daily run (script -> video -> publish)
  python -m agent.main run --dry-run            # build the video, don't publish
  python -m agent.main run --offline --dry-run  # no API keys needed: sample script + silent audio
  python -m agent.main run --subject flink --platforms youtube,linkedin
  python -m agent.main retry out/2026-12-04_kafka_ep02   # re-publish platforms that failed
"""
import os as _os
import subprocess as _sp
import sys as _sys

# Windows defaults to a legacy text encoding; re-launch in UTF-8 mode so files and logs work everywhere.
if _os.name == "nt" and not _sys.flags.utf8_mode and __name__ == "__main__":
    _sys.exit(_sp.call([_sys.executable, "-X", "utf8", "-m", __spec__.name, *_sys.argv[1:]]))


import argparse
import json
import re
import sys
import traceback
from datetime import date, datetime
from pathlib import Path

import yaml
from dotenv import load_dotenv

from .curriculum import Curriculum
from .publishers import PUBLISHERS, caption
from .render import build_video
from .scriptwriter import sample_script, word_count, write_script

ROOT = Path(__file__).resolve().parent.parent


def load_cfg() -> dict:
    return yaml.safe_load((ROOT / "config.yaml").read_text())


def publish_all(script: dict, files: dict, cfg: dict, platforms: list[str], ep_dir: Path) -> dict:
    results_path = ep_dir / "results.json"
    results = json.loads(results_path.read_text()) if results_path.exists() else {}
    for name in platforms:
        if results.get(name, {}).get("ok"):
            print(f"  [{name}] already published, skipping")
            continue
        print(f"  [{name}] uploading…")
        try:
            res = PUBLISHERS[name](script, files, cfg, caption)
            results[name] = {"ok": True, **res}
            print(f"  [{name}] ✓ {res.get('url')}")
        except Exception as e:  # noqa: BLE001 — one platform failing must not stop the others
            results[name] = {"ok": False, "error": str(e)[:2000]}
            print(f"  [{name}] ✗ {e}")
            traceback.print_exc()
        results_path.write_text(json.dumps(results, indent=2))
    return results


def enabled_platforms(cfg: dict, override: str | None) -> list[str]:
    if override:
        return [p.strip() for p in override.split(",") if p.strip()]
    return [p for p, c in cfg["platforms"].items() if c.get("enabled")]


def cmd_run(args) -> int:
    cfg = load_cfg()
    cur = Curriculum(ROOT / "state.json", cfg["subjects"])
    per_day = int(cfg.get("posts_per_day", 1))
    if cur.posts_today() >= per_day and not args.force and not args.dry_run:
        print(f"Already published {per_day} episode(s) today (posts_per_day={per_day}) — use --force to post another.")
        return 0

    subject, topic, ep_no = cur.next_topic(args.subject)
    print(f"▶ {subject} · episode {ep_no} · {topic or '(LLM will choose next topic)'}")

    if args.from_script:
        script = json.loads(Path(args.from_script).read_text(encoding="utf-8"))
        subject = script.get("subject", subject)
        topic = script.get("topic", topic)
        print(f"  reusing script from {args.from_script} (no new Claude call)")
    elif args.offline:
        script = sample_script(subject)
        topic = script["topic"]
    else:
        ideas = []
        done = {t.lower() for t in cur.history(subject)}
        queued = next((t for t in (cfg.get("topic_queue") or {}).get(subject) or [] if t.lower() not in done), None)
        if queued:
            topic = queued
            print(f"  topic from topic_queue: {queued}", flush=True)
        elif cfg.get("search_topics", True):
            from .topics import prefer_open_topics, topic_ideas
            ideas = topic_ideas(subject)
            if ideas and cfg.get("topic_competition_check", True):
                ideas = prefer_open_topics(ideas, cur.history(subject), int(cfg.get("topic_candidates", 8)))
            print(f"  topic ideas from YouTube search: {len(ideas)}"
                  + (f" (e.g. {', '.join(ideas[:3])})" if ideas else " (unavailable, using syllabus)"), flush=True)
        script = write_script(cfg, subject, topic, ep_no, cur.history(subject), ideas=ideas)
        if queued:
            script["topic"] = queued              # exact queue wording, so it is never picked twice
    topic = script.get("topic") or topic          # record what was actually covered
    # Recap-slide teaser: the subject rotation is predictable, the next topic within it is not.
    from .curriculum import SUBJECT_TITLES
    subs = cfg["subjects"]
    nxt = subs[(cur.state["next_subject_index"] + 1) % len(subs)] if args.subject is None else None
    script["next_up"] = f"{SUBJECT_TITLES.get(nxt, nxt)}, tomorrow" if nxt else ""
    print(f"  script: \"{script['title']}\" — {len(script['scenes'])} scenes, {word_count(script)} words")

    slug = re.sub(r"[^a-z0-9]+", "-", subject.lower())
    ep_dir = ROOT / "out" / f"{date.today().isoformat()}_{slug}_ep{ep_no:02d}"
    ep_dir.mkdir(parents=True, exist_ok=True)
    (ep_dir / "script.json").write_text(json.dumps(script, indent=2))

    files = build_video(script, cfg, ep_no, ep_dir, tts_engine=args.tts)
    print(f"  video: {files['seconds']/60:.1f} min → {ep_dir}")

    # ---- QA agent gate -------------------------------------------------------
    qa = cfg.get("qa", {})
    if qa.get("enabled", True) and not args.skip_qa:
        from qa_agent import run_qa
        for attempt in range(qa.get("max_regenerations", 1) + 1):
            print("  QA agent: checking the episode (about a minute)…", flush=True)
            report = run_qa(ep_dir, enabled_platforms(cfg, args.platforms), ai=qa.get("ai_review", True),
                            ai_model=qa.get("ai_model", "claude-sonnet-5-5"), min_ai_score=qa.get("min_ai_score", 75))
            print(f"  QA: {report['verdict']} (score {report['score']}) → {ep_dir / 'qa_report.html'}")
            if report["verdict"] != "PASS":
                # Spell out why in the log, so failures can be diagnosed from the run log alone
                # (the nightly monitor reads logs; the report files themselves are only in artifacts).
                for c in report["checks"]:
                    if c["status"] == "FAIL":
                        print(f"    FAIL {c['id']}: {c['message']} | got {str(c['value'])[:300]} | expected {c['expected']}")
                ai = report.get("ai_review") or {}
                if ai:
                    print(f"    AI review: overall {ai.get('overall')} | scores {ai.get('scores')}")
                    for i in ai.get("issues", []):
                        if i.get("severity") in ("critical", "major"):
                            print(f"    AI {i['severity']} [{i.get('area', '')}] scene {i.get('scene', '-')}: "
                                  f"{i['detail'][:400]} -> fix: {i['fix'][:300]}")
            if report["verdict"] == "PASS" or args.offline or attempt == qa.get("max_regenerations", 1):
                break
            print("  QA failed — rewriting the episode with the reviewer's feedback…")
            script = write_script(cfg, subject, topic, ep_no, cur.history(subject), feedback=report["feedback"],
                                  ideas=[script["topic"]])
            script["topic"] = topic               # a rewrite keeps the topic it was asked to cover
            (ep_dir / "script.json").write_text(json.dumps(script, indent=2))
            files = build_video(script, cfg, ep_no, ep_dir, tts_engine=args.tts)
        if report["verdict"] != "PASS" and qa.get("block_on_fail", True):
            if not args.dry_run:
                print(f"  ✗ QA FAILED — not publishing. See {ep_dir / 'qa_report.html'}")
                return 3
    (ep_dir / "meta.json").write_text(json.dumps({"subject": subject, "episode": ep_no, "topic": topic}))

    if args.dry_run:
        print("Dry run — nothing published.")
        return 0

    results = publish_all(script, files, cfg, enabled_platforms(cfg, args.platforms), ep_dir)
    ok_any = any(r.get("ok") for r in results.values())
    if ok_any:
        cur.record(subject, topic, {
            "date": date.today().isoformat(), "at": datetime.now().isoformat(timespec="seconds"),
            "subject": subject, "episode": ep_no, "topic": topic, "title": script["title"],
            "dir": str(ep_dir.relative_to(ROOT)), "published": True,
            "results": {k: v.get("url") if v.get("ok") else "FAILED" for k, v in results.items()},
        }, advance=args.subject is None)
    return 0 if all(r.get("ok") for r in results.values()) else 1


def cmd_retry(args) -> int:
    cfg = load_cfg()
    ep_dir = Path(args.episode_dir).resolve()
    script = json.loads((ep_dir / "script.json").read_text())
    files = {"horizontal": ep_dir / "video_16x9.mp4", "vertical": ep_dir / "video_9x16.mp4",
             "thumbnail": ep_dir / "thumbnail.jpg", "dir": ep_dir,
             "short": ep_dir / "video_short.mp4" if (ep_dir / "video_short.mp4").exists() else None}
    results = publish_all(script, files, cfg, enabled_platforms(cfg, args.platforms), ep_dir)
    return 0 if all(r.get("ok") for r in results.values()) else 1


def main() -> None:
    load_dotenv(ROOT / ".env")
    p = argparse.ArgumentParser(prog="techtube-agent")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--offline", action="store_true", help="sample script + silent audio (testing)")
    r.add_argument("--subject", choices=["kafka", "confluent", "kubernetes", "flink"])
    r.add_argument("--platforms", help="comma list, e.g. youtube,linkedin")
    r.add_argument("--force", action="store_true")
    r.add_argument("--from-script", help="reuse a saved script.json instead of asking Claude for a new one")
    r.add_argument("--skip-qa", action="store_true", help="publish without the QA gate (not recommended)")
    r.add_argument("--tts", choices=["edge", "kokoro", "openai", "elevenlabs", "silent"], help="override voice engine")
    r.set_defaults(fn=cmd_run)
    t = sub.add_parser("retry")
    t.add_argument("episode_dir")
    t.add_argument("--platforms")
    t.set_defaults(fn=cmd_retry)
    args = p.parse_args()
    sys.exit(args.fn(args))


if __name__ == "__main__":
    main()
