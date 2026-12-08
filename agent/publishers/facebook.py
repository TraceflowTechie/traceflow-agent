"""Facebook Page video post via the Graph API."""
from __future__ import annotations

import os

import requests


def publish(script: dict, files: dict, cfg: dict, caption_fn) -> dict:
    ver = cfg["platforms"]["facebook"]["graph_version"]
    page = os.environ["FB_PAGE_ID"]
    token = os.environ["FB_PAGE_ACCESS_TOKEN"]
    with open(files["horizontal"], "rb") as fh, open(files["thumbnail"], "rb") as th:
        r = requests.post(
            f"https://graph-video.facebook.com/{ver}/{page}/videos",
            data={"access_token": token, "title": script["title"][:250],
                  "description": caption_fn(script, 5000), "published": "true"},
            files={"source": ("video.mp4", fh, "video/mp4"), "thumb": ("thumb.jpg", th, "image/jpeg")},
            timeout=1800,
        )
    if r.status_code >= 400:
        raise RuntimeError(f"Facebook upload failed: {r.status_code} {r.text}")
    vid = r.json()["id"]
    return {"id": vid, "url": f"https://www.facebook.com/{page}/videos/{vid}"}
