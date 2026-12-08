"""QA agent CLI.

  python -m qa_agent check out/2026-12-04_kafka_ep01            # full QA, writes qa_report.html/json
  python -m qa_agent check out/... --no-ai --platforms instagram
  python -m qa_agent standards                                   # print the standards in force
Exit code: 0 = PASS, 2 = FAIL.
"""
import os as _os
import subprocess as _sp
import sys as _sys

# Windows defaults to a legacy text encoding; re-launch in UTF-8 mode so files and logs work everywhere.
if _os.name == "nt" and not _sys.flags.utf8_mode and __name__ == "__main__":
    _sys.exit(_sp.call([_sys.executable, "-X", "utf8", "-m", __spec__.name, *_sys.argv[1:]]))

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

from .runner import load_standards, run_qa

ROOT = Path(__file__).resolve().parent.parent


def main():
    load_dotenv(ROOT / ".env")
    p = argparse.ArgumentParser(prog="qa_agent")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("episode_dir")
    c.add_argument("--no-ai", action="store_true")
    c.add_argument("--platforms")
    sub.add_parser("standards")
    a = p.parse_args()
    if a.cmd == "standards":
        import yaml
        print(yaml.safe_dump(load_standards(), sort_keys=False, width=110))
        return
    import yaml
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text()).get("qa", {})
    r = run_qa(Path(a.episode_dir), a.platforms.split(",") if a.platforms else None, ai=not a.no_ai,
               ai_model=cfg.get("ai_model", "claude-sonnet-5-5"), min_ai_score=cfg.get("min_ai_score", 75))
    print(f"\nQA {r['verdict']}  score {r['score']}/100  {r['counts']}")
    for p_, ok in r["platform_ready"].items():
        print(f"  {'✓' if ok else '✗'} {p_}")
    for i in r["checks"]:
        if i["status"] in ("FAIL", "WARN"):
            print(f"  [{i['status']}] {i['id']}: {i['message']} — got {i['value']}, expected {i['expected']}")
    print(f"\nReport: {Path(a.episode_dir) / 'qa_report.html'}")
    sys.exit(0 if r["verdict"] == "PASS" else 2)


if __name__ == "__main__":
    main()
