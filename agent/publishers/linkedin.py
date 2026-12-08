"""LinkedIn video post: Videos API (initializeUpload -> PUT parts -> finalizeUpload) + Posts API."""
from __future__ import annotations

import os
import re
import time
import urllib.parse

import requests

API = "https://api.linkedin.com/rest"
_RESERVED = re.compile(r"([\\|{}@\[\]()<>#*_~])")


def _headers(cfg: dict, json_body: bool = True) -> dict:
    h = {
        "Authorization": f"Bearer {os.environ['LINKEDIN_ACCESS_TOKEN']}",
        "LinkedIn-Version": cfg["platforms"]["linkedin"]["api_version"],
        "X-Restli-Protocol-Version": "2.0.0",
    }
    if json_body:
        h["Content-Type"] = "application/json"
    return h


def _commentary(script: dict) -> str:
    """LinkedIn 'little text' format: escape reserved chars, render real hashtags."""
    body = f"{script['title']}\n\n{script['description']}\n\nNew tutorial every day: Kafka, Confluent, Kubernetes & Flink."
    body = _RESERVED.sub(r"\\\1", body)[:2700]
    tags = " ".join("{hashtag|\\#|%s}" % re.sub(r"\W", "", h) for h in script["hashtags"][:8])
    return f"{body}\n\n{tags}"


def publish(script: dict, files: dict, cfg: dict, caption_fn) -> dict:
    owner = os.environ["LINKEDIN_OWNER_URN"]
    video = files["horizontal"]
    size = video.stat().st_size

    init = requests.post(f"{API}/videos?action=initializeUpload", headers=_headers(cfg), json={
        "initializeUploadRequest": {"owner": owner, "fileSizeBytes": size,
                                    "uploadCaptions": False, "uploadThumbnail": True}
    }, timeout=60)
    if init.status_code >= 400:
        raise RuntimeError(f"LinkedIn init failed: {init.status_code} {init.text}")
    v = init.json()["value"]
    video_urn, token = v["video"], v.get("uploadToken", "")

    etags = []
    with open(video, "rb") as fh:
        for ins in v["uploadInstructions"]:
            fh.seek(ins["firstByte"])
            chunk = fh.read(ins["lastByte"] - ins["firstByte"] + 1)
            r = requests.put(ins["uploadUrl"], data=chunk,
                             headers={"Content-Type": "application/octet-stream"}, timeout=600)
            if r.status_code >= 400:
                raise RuntimeError(f"LinkedIn part upload failed: {r.status_code} {r.text}")
            etags.append(r.headers["ETag"])

    if v.get("thumbnailUploadUrl"):
        with open(files["thumbnail"], "rb") as th:
            requests.put(v["thumbnailUploadUrl"], data=th.read(),
                         headers={"Content-Type": "image/jpeg"}, timeout=120)

    fin = requests.post(f"{API}/videos?action=finalizeUpload", headers=_headers(cfg), json={
        "finalizeUploadRequest": {"video": video_urn, "uploadToken": token, "uploadedPartIds": etags}
    }, timeout=60)
    if fin.status_code >= 400:
        raise RuntimeError(f"LinkedIn finalize failed: {fin.status_code} {fin.text}")

    enc = urllib.parse.quote(video_urn, safe="")
    for _ in range(60):
        st = requests.get(f"{API}/videos/{enc}", headers=_headers(cfg, False), timeout=30).json()
        if st.get("status") == "AVAILABLE":
            break
        if st.get("status") == "PROCESSING_FAILED":
            raise RuntimeError(f"LinkedIn processing failed: {st}")
        time.sleep(10)

    post = requests.post(f"{API}/posts", headers=_headers(cfg), json={
        "author": owner,
        "commentary": _commentary(script),
        "visibility": "PUBLIC",
        "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [],
                         "thirdPartyDistributionChannels": []},
        "content": {"media": {"title": script["title"][:200], "id": video_urn}},
        "lifecycleState": "PUBLISHED",
        "isReshareDisabledByAuthor": False,
    }, timeout=60)
    if post.status_code >= 400:
        raise RuntimeError(f"LinkedIn post failed: {post.status_code} {post.text}")
    post_urn = post.headers.get("x-restli-id", "")
    return {"id": post_urn, "url": f"https://www.linkedin.com/feed/update/{post_urn}"}
