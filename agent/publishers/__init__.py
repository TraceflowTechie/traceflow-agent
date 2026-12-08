from . import facebook, instagram, linkedin, youtube

PUBLISHERS = {
    "youtube": youtube.publish,
    "facebook": facebook.publish,
    "instagram": instagram.publish,
    "linkedin": linkedin.publish,
}


def caption(script: dict, limit: int, max_tags: int = 10) -> str:
    tags = " ".join("#" + h.replace("#", "").replace(" ", "") for h in script["hashtags"][:max_tags])
    import re
    desc = re.sub(r"#(\w+)", r"\1", script["description"])
    body = f"{script['title']}\n\n{desc}\n\nNew tutorial every day: Kafka, Confluent, Kubernetes & Flink."
    text = f"{body}\n\n{tags}"
    if len(text) > limit:
        text = body[: limit - len(tags) - 5].rstrip() + "…\n\n" + tags
    return text
