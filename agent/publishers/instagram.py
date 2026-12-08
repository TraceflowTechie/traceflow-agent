"""Instagram Reels via the Instagram Graph API resumable-upload flow.

1. POST /{ig-user-id}/media?media_type=REELS&upload_type=resumable  -> container id + upload uri
2. POST the bytes to rupload.facebook.com
3. Poll the container until status_code == FINISHED
4. POST /{ig-user-id}/media_publish?creation_id=...
API limits for Reels: 3 s - 15 min, <= 300 MB, 9:16 recommended.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import requests


def publish(script: dict, files: dict, cfg: dict, caption_fn) -> dict:
    pc = cfg["platforms"]["instagram"]
    ver = pc["graph_version"]
    ig = os.environ["IG_USER_ID"]
    token = os.environ["IG_ACCESS_TOKEN"]
    video: Path = files["vertical"]
    g = f"https://graph.facebook.com/{ver}"

    r = requests.post(f"{g}/{ig}/media", data={
        "media_type": "REELS", "upload_type": "resumable",
        "caption": caption_fn(script, 2200, max_tags=5),
        "share_to_feed": str(pc.get("share_to_feed", True)).lower(),
        "thumb_offset": "1000", "access_token": token,
    }, timeout=60)
    if r.status_code >= 400:
        raise RuntimeError(f"IG container failed: {r.text}")
    container = r.json()["id"]
    upload_uri = r.json().get("uri") or f"https://rupload.facebook.com/ig-api-upload/{ver}/{container}"

    size = video.stat().st_size
    with open(video, "rb") as fh:
        up = requests.post(upload_uri, headers={
            "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(size),
        }, data=fh, timeout=1800)
    if up.status_code >= 400:
        raise RuntimeError(f"IG upload failed: {up.text}")

    for _ in range(60):  # up to ~10 min processing
        s = requests.get(f"{g}/{container}", params={"fields": "status_code,status", "access_token": token}, timeout=30).json()
        code = s.get("status_code")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"IG processing failed: {s}")
        time.sleep(10)
    else:
        raise TimeoutError("IG processing timed out")

    p = requests.post(f"{g}/{ig}/media_publish", data={"creation_id": container, "access_token": token}, timeout=60)
    if p.status_code >= 400:
        raise RuntimeError(f"IG publish failed: {p.text}")
    media_id = p.json()["id"]
    link = requests.get(f"{g}/{media_id}", params={"fields": "permalink", "access_token": token}, timeout=30).json()
    return {"id": media_id, "url": link.get("permalink")}
