"""Search-demand topic ideas: what people actually type into YouTube search.

Uses YouTube's public search-suggestion (autocomplete) endpoint. Seeds are phrased to surface the formats
that click best on this channel: comparisons ("kafka vs ..."), decisions ("when to use ..."),
problems/errors ("kafka consumer lag ...") and interview questions. If the endpoint is unreachable,
an empty list is returned and the agent falls back to the built-in syllabus.
"""
from __future__ import annotations

import json
import re

import requests

SEEDS = {
    "kafka": ["kafka vs", "kafka or", "when to use kafka", "kafka error", "kafka consumer lag",
              "kafka rebalancing", "kafka interview questions", "kafka exactly once", "kafka how to",
              "why kafka", "kafka partition"],
    "confluent": ["confluent cloud vs", "confluent vs", "confluent kafka", "schema registry",
                  "ksqldb vs", "confluent cloud cost", "confluent flink", "confluent connector"],
    "kubernetes": ["kubernetes vs", "kubectl", "kubernetes error", "crashloopbackoff",
                   "kubernetes interview questions", "kubernetes when to use", "helm vs",
                   "kubernetes service vs", "kubernetes how to", "pod pending"],
    "flink": ["flink vs", "apache flink vs", "flink checkpoint", "flink watermark",
              "flink interview questions", "flink sql", "flink backpressure", "when to use flink",
              "flink kafka"],
}
URL = "https://suggestqueries.google.com/complete/search"


def suggestions(query: str, timeout: float = 8.0) -> list[str]:
    r = requests.get(URL, params={"client": "firefox", "ds": "yt", "q": query, "hl": "en"}, timeout=timeout)
    r.raise_for_status()
    data = json.loads(r.text)
    return [s for s in data[1] if isinstance(s, str)]


def topic_ideas(subject: str, limit: int = 40) -> list[str]:
    """Deduplicated real search phrases for a subject (most specific first). [] if unavailable."""
    seen, out = set(), []
    for seed in SEEDS.get(subject, [subject]):
        try:
            for s in suggestions(seed):
                k = re.sub(r"\s+", " ", s.lower()).strip()
                if k in seen or k == seed or len(k.split()) < 2:
                    continue
                seen.add(k)
                out.append(k)
        except Exception:  # noqa: BLE001  - network/format issues: just use what we have
            continue
    # longer phrases are more specific (and usually closer to a decision or a problem)
    out.sort(key=lambda s: -len(s.split()))
    return out[:limit]


STOP = {"a", "an", "and", "are", "do", "for", "how", "in", "is", "of", "or", "the", "to", "use", "vs", "what",
        "when", "why", "with", "which", "apache"}
BIG_VIEWS = 5000


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP}


def crowding(idea: str, results: list[tuple[str, int]]) -> int:
    """How many of the top results are already popular AND share two thirds of the idea's key words."""
    need = _words(idea)
    enough = -(-2 * len(need) // 3)
    return sum(1 for title, views in results if views >= BIG_VIEWS and len(need & _words(title)) >= enough)


def _top_results(yt, query: str, n: int = 6) -> list[tuple[str, int]]:
    found = yt.search().list(part="id", q=query, type="video", maxResults=n, relevanceLanguage="en").execute()
    ids = [i["id"]["videoId"] for i in found.get("items", []) if i.get("id", {}).get("videoId")]
    if not ids:
        return []
    vids = yt.videos().list(part="snippet,statistics", id=",".join(ids)).execute()
    return [(v["snippet"]["title"], int(v.get("statistics", {}).get("viewCount", 0))) for v in vids.get("items", [])]


def prefer_open_topics(ideas: list[str], covered: list[str], candidates: int = 8, yt=None) -> list[str]:
    """Keeps the ideas with the least popular competition. Any API problem returns the list unchanged."""
    try:
        if yt is None:
            from .publishers.youtube import _client
            yt = _client()
        done = [_words(c) for c in covered]
        fresh = [i for i in ideas if _words(i) and not any(_words(i) <= d for d in done)][:candidates]
        scored = [(crowding(i, _top_results(yt, i)), n, i) for n, i in enumerate(fresh)]
        if not scored:
            return ideas
        for c, _, i in sorted(scored):
            print(f"    {c} popular rival(s): {i}", flush=True)
        least = min(s[0] for s in scored)
        return [i for c, _, i in sorted(scored) if c == least]
    except Exception as e:  # noqa: BLE001  - quota/network/auth: keep today's episode going
        print(f"  competition check skipped: {str(e)[:200]}", flush=True)
        return ideas


if __name__ == "__main__":
    import sys
    for line in topic_ideas(sys.argv[1] if len(sys.argv) > 1 else "kafka"):
        print(line)
