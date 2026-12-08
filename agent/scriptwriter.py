"""Writes a ~5 minute tutorial script as structured scenes using Claude."""
from __future__ import annotations

import json
import os
from pathlib import Path

from .curriculum import SUBJECT_TITLES

SCRIPT_TOOL = {
    "name": "submit_episode",
    "description": "Submit the finished tutorial episode.",
    "input_schema": {
        "type": "object",
        "properties": {
            "topic": {"type": "string", "description": "Short topic name for this episode"},
            "title": {"type": "string", "description": "YouTube title, <= 70 chars, written for SEARCH: start with the exact phrase a learner would type (e.g. 'Kafka Partitions Explained', 'Kubernetes Ingress Tutorial'), then a short benefit, e.g. 'Kafka Partitions Explained: Ordering, Keys & Offsets'. No clickbait, no episode numbers, no channel name."},
            "hook": {"type": "string", "description": "Thumbnail/title-card hook, 3-6 words, <= 34 chars. Concrete and curiosity-driven, a real-world payoff a beginner instantly gets (e.g. 'How Uber tracks *millions* of rides'), never abstract. Wrap the punch word in *asterisks*."},
            "description": {"type": "string", "description": "2-4 short paragraphs. The FIRST sentence repeats the main search phrase naturally and says what the viewer will be able to do (it shows in search results). Then what is covered, then who it is for. Plain text, no timestamps (chapters are added automatically), no hashtags."},
            "hashtags": {"type": "array", "items": {"type": "string"}, "description": "Exactly 5 targeted hashtags without the # sign (Instagram allows max 5)"},
            "tags": {"type": "array", "items": {"type": "string"}, "description": "10-15 YouTube search tags: the main phrase, close variants and related questions people search (e.g. 'kafka partitions', 'what is a kafka partition', 'kafka tutorial for beginners')."},
            "scenes": {
                "type": "array",
                "minItems": 7,
                "maxItems": 14,
                "items": {
                    "type": "object",
                    "properties": {
                        "kind": {"type": "string", "enum": ["title", "bullets", "diagram", "code", "summary"]},
                        "heading": {"type": "string", "description": "Slide heading, <= 42 chars. Wrap ONE key term in *asterisks* to highlight it."},
                        "bullets": {"type": "array", "items": {"type": "string"}, "description": "bullets/summary scenes: 2-4 bullets, each <= 48 chars, punchy fragments not sentences, key term in *asterisks*. Empty [] for other kinds."},
                        "code": {"type": "string", "description": "REQUIRED and non-empty for kind=code: the exact code / CLI / YAML / SQL / sample output shown on screen, 3-14 lines, <= 46 columns per line. Empty string for other kinds."},
                        "language": {"type": "string", "description": "kind=code: Pygments lexer name e.g. java, python, yaml, bash, sql, text. Empty string otherwise."},
                        "nodes": {"type": "array", "description": "REQUIRED for kind=diagram: 2-7 boxes. Empty [] for other kinds.",
                                  "items": {"type": "object", "properties": {
                                      "id": {"type": "string"},
                                      "label": {"type": "string", "description": "<= 14 chars, e.g. 'Producer', 'Broker 1'"},
                                      "sub": {"type": "string", "description": "detail <= 20 chars, e.g. 'offsets 0..41', or empty"}},
                                      "required": ["id", "label", "sub"]}},
                        "edges": {"type": "array", "description": "kind=diagram: arrows between node ids, flowing left-to-right. Empty [] for other kinds.",
                                  "items": {"type": "object", "properties": {
                                      "from": {"type": "string"}, "to": {"type": "string"},
                                      "label": {"type": "string", "description": "<= 14 chars, e.g. 'key=user42', or empty"}},
                                      "required": ["from", "to", "label"]}},
                        "narration": {"type": "string", "description": "What the narrator says while this slide is shown. Spoken English, no markdown, spell out symbols."},
                    },
                    "required": ["kind", "heading", "bullets", "code", "language", "nodes", "edges", "narration"],
                },
            },
        },
        "required": ["topic", "title", "hook", "description", "hashtags", "tags", "scenes"],
    },
}

SYSTEM = """You are a senior data-streaming and cloud-native engineer who makes crisp, accurate,
beginner-friendly 5-minute video tutorials. Your scripts are technically correct, current
(no deprecated advice such as requiring ZooKeeper for new Kafka clusters), practical, and
use concrete examples. You never pad. Narration is natural spoken English for a text-to-speech
voice: no markdown, no emojis, no URLs read aloud, write numbers as words where it helps speech."""


def _prompt(subject: str, topic: str | None, episode_no: int, history: list[str],
            target_words: int, channel: str) -> str:
    subj = SUBJECT_TITLES.get(subject, subject)
    topic_line = (f"Today's topic: \"{topic}\"." if topic else
                  "The core syllabus is finished. Choose the most useful NEXT intermediate/advanced "
                  "topic that has not been covered yet.")
    hist = "\n".join(f"- {h}" for h in history[-30:]) or "- (none yet)"
    return f"""Write episode {episode_no} of the "{subj}" tutorial series for the channel "{channel}".
{topic_line}

Already covered in this series (do not repeat, but you may briefly reference):
{hist}

Requirements:
- Total narration across all scenes: {target_words - 40} to {target_words + 40} words (this is a 5 minute video). Count carefully.
- The FIRST scene's narration is the hook: <= 25 words. Open with a surprising fact or a sharp question
  that the episode answers. No filler such as "By the end of this video", "Hi" or "Welcome".
- Keep energy high: short sentences, active voice, one idea per scene, concrete numbers and examples.
- VISUALS: include at least 2 "diagram" scenes for anything spatial (architecture, data flow, partitions
  across brokers, consumer groups, pods/nodes, operators, watermarks...). A diagram has 2-7 nodes and
  arrows that flow left-to-right; the narration should walk through the boxes in order and name them.
  Use bullets only for lists of facts. Never put more than 4 bullets on a slide.
- Slide text and narration must agree exactly (same numbers, same example values, same terms).
  The narration describes what is on screen now; never say "next slide" or "on the next screen".
- Sample command output must match what the real tool prints for the current stable version.
- Vary the scenes: at most 3 bullet scenes per episode; no two bullet scenes back to back.
- Hashtags go ONLY in the hashtags field, never inside the description.
- Code: every line must be readable and meaningful; put instructions to the viewer in the narration,
  not in code comments. Prefer realistic example values (e.g. key "user-42", value {{"amount": 900}}).
- Around the middle of the episode add ONE short engagement line in the narration (a question for the
  comments, e.g. "Comment which system you'd stream first").
- Pitfalls must be precise, not absolute (e.g. "extra consumers beyond the partition count sit idle",
  "retention is configurable, so set it deliberately").
- Always refer to the channel as "{channel}" (never another name).
- Every kind=code scene MUST have its code field filled with the exact text to show.
- Structure: 1 title scene with a hook -> concept and diagram scenes -> at least 2 code/config/CLI scenes with a realistic example -> a common-pitfalls scene -> 1 summary scene that teases the next episode and asks viewers to follow for daily tutorials.
- Slides are visual aids: short bullets, the narration carries the explanation.
- Code must be correct and runnable for current stable versions.
Return the episode as JSON matching the schema."""


def validate(script: dict, target_words: int) -> list[str]:
    """Cheap structural checks so a broken script never reaches voice/render/QA."""
    problems = []
    scenes = script.get("scenes", [])
    if not scenes or scenes[0].get("kind") != "title":
        problems.append("The first scene must be kind=title.")
    if not scenes or scenes[-1].get("kind") != "summary":
        problems.append("The last scene must be kind=summary.")
    for i, sc in enumerate(scenes, 1):
        k = sc.get("kind")
        if k == "code" and len((sc.get("code") or "").strip().splitlines()) < 2:
            problems.append(f"Scene {i} is kind=code but its code field is empty; put the exact code/output in it.")
        if k == "code":
            wide = [l for l in (sc.get("code") or "").splitlines() if len(l) > 46]
            if wide:
                problems.append(f"Scene {i}: {len(wide)} code line(s) exceed 46 columns; wrap them with line continuations.")
        if k == "diagram":
            ids = {n.get("id") for n in sc.get("nodes") or []}
            if len(ids) < 2:
                problems.append(f"Scene {i} is kind=diagram but has fewer than 2 nodes.")
            bad = [e for e in sc.get("edges") or [] if e.get("from") not in ids or e.get("to") not in ids]
            if bad:
                problems.append(f"Scene {i}: edges reference unknown node ids {bad[:2]}.")
        if k in ("bullets", "summary") and not (2 <= len(sc.get("bullets") or []) <= 4):
            problems.append(f"Scene {i} is kind={k} and needs 2-4 bullets.")
    if sum(1 for sc in scenes if sc.get("kind") == "code" and (sc.get("code") or "").strip()) < 2:
        problems.append("The episode needs at least 2 code scenes with real code.")
    if sum(1 for sc in scenes if sc.get("kind") == "diagram") < 1:
        problems.append("The episode needs at least 1 diagram scene.")
    if len(script.get("hashtags", [])) > 5 or "#" in script.get("description", ""):
        problems.append("Use at most 5 hashtags, only in the hashtags field (none in the description).")
    wc = word_count(script)
    if abs(wc - target_words) > target_words * 0.15:
        problems.append(f"Narration is {wc} words; it must be about {target_words}.")
    return problems


def word_count(script: dict) -> int:
    return sum(len(s["narration"].split()) for s in script["scenes"])


def write_script(cfg: dict, subject: str, topic: str | None, episode_no: int,
                 history: list[str], feedback: str | None = None) -> dict:
    import anthropic

    target_words = int(cfg["target_minutes"] * cfg["words_per_minute"])
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    messages = [{"role": "user", "content": _prompt(subject, topic, episode_no, history,
                                                    target_words, cfg["channel_name"])
                 + (f"\n\nA quality reviewer rejected the previous draft. Fix ALL of these issues:\n{feedback}"
                    if feedback else "")}]
    from .llm import structured

    script = None
    for attempt in range(3):
        script, raw = structured(client, model=cfg["llm"]["model"], max_tokens=cfg["llm"]["max_tokens"],
                                 system=SYSTEM, schema=SCRIPT_TOOL["input_schema"], messages=messages)
        problems = validate(script, target_words)
        if not problems:
            break
        print(f"  script check: {len(problems)} problem(s), asking Claude to fix them…", flush=True)
        for p_ in problems:
            print(f"    - {p_}", flush=True)
        messages += [
            {"role": "assistant", "content": raw},
            {"role": "user", "content": "Fix these problems and return the whole episode as JSON again:\n- "
                                        + "\n- ".join(problems)},
        ]
    else:
        raise RuntimeError("Claude's script still had problems after 3 attempts: " + "; ".join(problems))
    script["subject"] = subject
    return script


def sample_script(subject: str = "kafka") -> dict:
    """Full-length demo episode for --offline runs (no API key needed)."""
    return json.loads((Path(__file__).parent / "sample_episode.json").read_text()) | {"subject": "kafka"}


if __name__ == "__main__":
    print(json.dumps(sample_script(), indent=2))
