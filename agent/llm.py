"""Structured JSON calls to Claude via the Messages API's structured outputs (output_config.format).

Works on every current model (forced tool_choice is not supported on some models).
"""
from __future__ import annotations

import copy
import json

_UNSUPPORTED = ("minItems", "maxItems", "minimum", "maximum", "minLength", "maxLength")


def strict_schema(schema: dict) -> dict:
    """additionalProperties:false on every object; move unsupported constraints into descriptions."""
    s = copy.deepcopy(schema)

    def walk(node):
        if not isinstance(node, dict):
            return
        notes = [f"{k}={node.pop(k)}" for k in _UNSUPPORTED if k in node]
        if notes:
            node["description"] = (node.get("description", "") + f" ({', '.join(notes)})").strip()
        if node.get("type") == "object":
            node["additionalProperties"] = False
            for v in node.get("properties", {}).values():
                walk(v)
        if node.get("type") == "array":
            walk(node.get("items"))
    walk(s)
    return s


def structured(client, *, model: str, max_tokens: int, system: str, schema: dict, messages: list) -> tuple[dict, str]:
    """Returns (parsed_json, raw_text). Raises RuntimeError with a clear reason on refusal/truncation.
    If the model's thinking uses up the budget, retries once with double max_tokens (capped at 64k)."""
    for attempt in range(2):
        # Streaming is required by the SDK for large max_tokens (requests that may take > 10 minutes),
        # and works for small ones too, so always stream and collect the final message.
        with client.messages.stream(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=messages,
            extra_body={"output_config": {"format": {"type": "json_schema", "schema": strict_schema(schema)}}},
        ) as stream:
            resp = stream.get_final_message()
        if resp.stop_reason != "max_tokens" or attempt == 1 or max_tokens >= 64000:
            break
        print(f"  (Claude needed more than {max_tokens} tokens; retrying with {min(max_tokens * 2, 64000)})")
        max_tokens = min(max_tokens * 2, 64000)
    if resp.stop_reason == "max_tokens":
        kinds = [b.type for b in resp.content]
        used = getattr(resp.usage, "output_tokens", "?")
        raise RuntimeError(f"Claude's answer was cut off at max_tokens={max_tokens} (output tokens {used}, "
                           f"blocks {kinds}); raise llm.max_tokens in config.yaml")
    if resp.stop_reason == "refusal":
        raise RuntimeError("Claude declined this request (stop_reason=refusal)")
    text = "".join(b.text for b in resp.content if b.type == "text")
    return json.loads(text), text
