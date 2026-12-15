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


if __name__ == "__main__":
    import sys
    for line in topic_ideas(sys.argv[1] if len(sys.argv) > 1 else "kafka"):
        print(line)
