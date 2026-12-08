"""AI reviewer: Claude watches sampled frames + reads the script like a senior editor and engineer."""
from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path

from PIL import Image

REVIEW_TOOL = {
    "name": "submit_review",
    "description": "Submit the quality review.",
    "input_schema": {
        "type": "object",
        "properties": {
            "scores": {
                "type": "object",
                "properties": {k: {"type": "integer", "minimum": 0, "maximum": 100} for k in
                               ["technical_accuracy", "hook", "clarity", "visual_design", "readability", "engagement"]},
                "required": ["technical_accuracy", "hook", "clarity", "visual_design", "readability", "engagement"],
            },
            "overall": {"type": "integer", "minimum": 0, "maximum": 100},
            "issues": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "severity": {"type": "string", "enum": ["critical", "major", "minor"]},
                        "area": {"type": "string"},
                        "scene": {"type": "integer"},
                        "detail": {"type": "string"},
                        "fix": {"type": "string"},
                    },
                    "required": ["severity", "area", "detail", "fix"],
                },
            },
            "summary": {"type": "string"},
        },
        "required": ["scores", "overall", "issues", "summary"],
    },
}

PROMPT = """You are the final quality gate for a daily 5-minute tech tutorial channel (Kafka, Confluent,
Kubernetes, Flink) that posts to YouTube, Instagram Reels, Facebook and LinkedIn.

You get: the thumbnail, one still per scene of the 16:9 video, several stills of the 9:16 Reel, and the full
script JSON (narration = what the voice says). Review like a principal engineer AND a social-video editor:

1. technical_accuracy — any wrong, outdated or dangerous technical claim or code is CRITICAL
   (e.g. ZooKeeper required for new clusters, wrong CLI flags, invalid YAML, broken Java).
2. hook — would the first 3 seconds stop a scroll?
3. clarity — logical flow, one idea per scene, jargon explained.
4. visual_design — attractive, consistent, on-brand, not cluttered.
5. readability — text big enough on a phone, contrast, nothing cut off or overlapping, nothing hidden
   behind Instagram's UI (top ~250px, bottom ~480px of the 1080x1920 frame).
6. engagement — energy, concrete examples, CTA.

Note on the stills: they are captured WITHOUT the burned-in captions. In the real 9:16 Reel, large
word-by-word captions occupy roughly y=1280-1400, and the bottom ~480px is deliberately kept clear for
Instagram's caption/buttons overlay, so empty space there is intended. In 16:9, captions sit at the bottom
(~y=910-1000). Judge layout with that in mind.

Be strict but fair; a publishable, good episode scores 80+. Give concrete fixes. Return the review as JSON matching the schema."""


def _img_block(path: Path, max_side: int) -> dict:
    im = Image.open(path).convert("RGB")
    im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=80)
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.b64encode(buf.getvalue()).decode()}}


def review(ep: Path, model: str) -> dict:
    import anthropic

    script = json.loads((ep / "script.json").read_text())
    content: list = [{"type": "text", "text": "THUMBNAIL:"}, _img_block(ep / "thumbnail.jpg", 1280)]
    h = sorted(ep.glob("still_h_*.jpg"))
    v = sorted(ep.glob("still_v_*.jpg"))
    for i, p in enumerate(h):
        content += [{"type": "text", "text": f"16:9 scene {i+1}:"}, _img_block(p, 1280)]
    for i, p in enumerate(v[:: max(1, len(v) // 4)][:4]):
        content += [{"type": "text", "text": f"9:16 Reel frame ({p.stem}):"}, _img_block(p, 960)]
    content.append({"type": "text", "text": "SCRIPT JSON:\n" + json.dumps(script, indent=1)})
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    from agent.llm import structured
    result, _ = structured(client, model=model, max_tokens=16000, system=PROMPT, schema=REVIEW_TOOL["input_schema"],
                           messages=[{"role": "user", "content": content}])
    return result
