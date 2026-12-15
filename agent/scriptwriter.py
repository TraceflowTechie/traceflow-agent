"""Writes a ~5 minute tutorial script as structured scenes using Claude."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .curriculum import SUBJECT_TITLES

SCRIPT_TOOL = {
    "name": "submit_episode",
    "description": "Submit the finished tutorial episode.",
    "input_schema": {
        "type": "object",
        "properties": {
            "topic": {"type": "string", "description": "Short topic name for this episode"},
            "format": {"type": "string", "enum": ["comparison", "problem", "concept", "howto"],
                       "description": "comparison = X vs Y / which to use; problem = an error or symptom and its fix; howto = a task done end to end; concept = how something works. Prefer comparison or problem when the topic allows."},
            "title": {"type": "string", "description": "YouTube title, <= 65 chars. Must be a QUESTION, a DECISION or a concrete BENEFIT that matches what people search, e.g. 'Kafka vs RabbitMQ: Which Should You Use?', 'Kafka Consumer Lag Keeps Growing? Here's Why', 'Why Is My Pod Stuck in Pending?', 'Kubernetes Ingress in 5 Minutes: Route Traffic Like a Pro'. NEVER the pattern 'X Explained: A, B & C' (a topic followed by a list of sub-topics). No episode numbers, no channel name."},
            "hook": {"type": "string", "description": "Thumbnail text: 2-4 words, <= 24 chars, readable on a phone, different from the title, e.g. 'Which one wins?', 'Lag keeps growing', 'Stuck in Pending?'. Wrap the punch word in *asterisks*."},
            "versus": {"type": "array", "items": {"type": "string"}, "description": "format=comparison: exactly the 2 things compared, each <= 14 chars, e.g. ['Kafka', 'RabbitMQ']. Empty [] otherwise."},
            "problem_label": {"type": "string", "description": "format=problem: the symptom in <= 3 words, e.g. 'CrashLoopBackOff', 'Lag growing'. Empty otherwise."},
            "fix_label": {"type": "string", "description": "format=problem: the fix in <= 3 words, e.g. 'Fixed in 2 steps', 'Add partitions'. Empty otherwise."},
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
        "required": ["topic", "format", "title", "hook", "versus", "problem_label", "fix_label",
                     "description", "hashtags", "tags", "scenes"],
    },
}

SYSTEM = """You are a senior data-streaming and cloud-native engineer who makes crisp, accurate,
beginner-friendly 5-minute video tutorials. Your scripts are technically correct, current
(no deprecated advice such as requiring ZooKeeper for new Kafka clusters), practical, and
use concrete examples. You never pad. Narration is natural spoken English for a text-to-speech
voice: no markdown, no emojis, no URLs read aloud, write numbers as words where it helps speech."""


def _prompt(subject: str, topic: str | None, episode_no: int, history: list[str],
            target_words: int, channel: str, ideas: list[str] | None = None) -> str:
    subj = SUBJECT_TITLES.get(subject, subject)
    if ideas:
        idea_list = "\n".join(f"- {i}" for i in ideas[:40])
        topic_line = f"""Pick TODAY'S TOPIC from what people actually search on YouTube right now:
{idea_list}

Choose the search phrase that (1) is not already covered below, (2) can be answered well in 5 minutes,
and (3) best fits a COMPARISON ("X vs Y: which should you use?") or a PROBLEM ("why is X happening and
how do I fix it?"); otherwise a practical how-to. On this channel, comparison and problem titles get
10-100x more clicks than generic "X Explained" titles. If none of these fit, use this syllabus topic:
"{topic or 'the most useful next intermediate topic'}". Put the chosen topic in the "topic" field."""
    else:
        topic_line = (f"Today's topic: \"{topic}\". Frame it as a decision, a problem or a concrete benefit "
                      f"rather than a generic explainer." if topic else
                      "Choose the most useful NEXT intermediate/advanced topic that has not been covered yet, "
                      "framed as a comparison, a problem or a practical how-to.")
    hist = "\n".join(f"- {h}" for h in history[-30:]) or "- (none yet)"
    return f"""Write episode {episode_no} of the "{subj}" tutorial series for the channel "{channel}".
{topic_line}

Already covered in this series (do not repeat, but you may briefly reference):
{hist}

Requirements:
- Total narration across all scenes: {target_words - 40} to {target_words + 40} words (this is a 5 minute video). Count carefully.
- The FIRST scene's narration is the hook: <= 25 words. Open with a surprising fact or a sharp question
  that the episode answers. No filler such as "By the end of this video", "Hi" or "Welcome".
- The title scene's heading is the ON-SCREEN hook: the same question or claim the narration opens with,
  <= 40 chars, e.g. "Who decides where your *container* runs?" (not just the topic name).
- Keep energy high: short sentences, active voice, one idea per scene, concrete numbers and examples.
- VISUALS: include at least 2 "diagram" scenes for anything spatial (architecture, data flow, partitions
  across brokers, consumer groups, pods/nodes, operators, watermarks...). A diagram has 2-7 nodes and
  arrows that flow left-to-right; the narration should walk through the boxes in order and name them.
  Use bullets only for lists of facts. Never put more than 4 bullets on a slide.
- Slide text and narration must agree exactly (same numbers, same example values, same terms).
  The narration describes what is on screen now; never say "next slide" or "on the next screen".
- Sample command output must match what the real tool prints for the current stable version.
- Shell commands with output: language "console", every command line starts with "$ " so commands and
  output are visually distinct. Pure scripts/config: bash, yaml, java, sql, etc.
- Diagrams, code and narration must use the same example names and counts (e.g. the same number of nodes).
- Diagram arrows must be technically accurate: who calls, writes to or watches whom
  (e.g. "kubelet watches API server", not "API server pushes to kubelet").
- Diagrams flow left-to-right in at most 4 steps, at most 3 boxes per step, at most 6 boxes; arrows
  should mostly go to the next step. Arrow labels <= 14 chars.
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
            elif ids:
                from .render import _ranks
                rk = _ranks(sc["nodes"], sc.get("edges") or [])
                levels = max(rk.values()) + 1
                widest = max(sum(1 for v in rk.values() if v == r) for r in range(levels))
                if len(ids) > 6 or levels > 4 or widest > 3:
                    problems.append(f"Scene {i}: diagram is too big to read on a phone ({len(ids)} boxes, "
                                    f"{levels} steps deep, {widest} side by side). Use at most 6 boxes, "
                                    f"4 steps left-to-right and 3 boxes per step; split it into two scenes if needed.")
                long_labels = [e["label"] for e in sc.get("edges") or [] if len(e.get("label") or "") > 14]
                if long_labels:
                    problems.append(f"Scene {i}: arrow labels must be <= 14 characters: {long_labels[:3]}.")
        if k in ("bullets", "summary") and not (2 <= len(sc.get("bullets") or []) <= 4):
            problems.append(f"Scene {i} is kind={k} and needs 2-4 bullets.")
    if sum(1 for sc in scenes if sc.get("kind") == "code" and (sc.get("code") or "").strip()) < 2:
        problems.append("The episode needs at least 2 code scenes with real code.")
    if sum(1 for sc in scenes if sc.get("kind") == "diagram") < 1:
        problems.append("The episode needs at least 1 diagram scene.")
    title = script.get("title", "")
    if len(title) > 70:
        problems.append(f"Title is {len(title)} chars; keep it <= 65.")
    if re.search(r"explained\s*[:\-–]\s*[^?]*(,|&|\band\b)", title, re.I):
        problems.append("Title uses the 'X Explained: A, B & C' pattern, which gets almost no clicks on this "
                        "channel. Rewrite it as a question, a decision or a concrete benefit.")
    hook_words = len(script.get("hook", "").replace("*", "").split())
    if not 1 <= hook_words <= 5:
        problems.append("The hook (thumbnail text) must be 2-4 words.")
    fmt = script.get("format")
    if fmt == "comparison" and len([v for v in script.get("versus", []) if v.strip()]) != 2:
        problems.append("format=comparison needs exactly 2 items in 'versus' (e.g. ['Kafka', 'RabbitMQ']).")
    if fmt == "problem" and not (script.get("problem_label", "").strip() and script.get("fix_label", "").strip()):
        problems.append("format=problem needs a short problem_label and fix_label (<= 3 words each).")
    if len(script.get("hashtags", [])) > 5 or "#" in script.get("description", ""):
        problems.append("Use at most 5 hashtags, only in the hashtags field (none in the description).")
    wc = word_count(script)
    if abs(wc - target_words) > target_words * 0.15:
        problems.append(f"Narration is {wc} words; it must be about {target_words}.")
    return problems


def word_count(script: dict) -> int:
    return sum(len(s["narration"].split()) for s in script["scenes"])


def write_script(cfg: dict, subject: str, topic: str | None, episode_no: int,
                 history: list[str], feedback: str | None = None, ideas: list[str] | None = None) -> dict:
    import anthropic

    target_words = int(cfg["target_minutes"] * cfg["words_per_minute"])
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    messages = [{"role": "user", "content": _prompt(subject, topic, episode_no, history,
                                                    target_words, cfg["channel_name"], ideas)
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
