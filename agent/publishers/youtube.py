"""YouTube Data API v3 upload (OAuth refresh token)."""
from __future__ import annotations

import os


def publish(script: dict, files: dict, cfg: dict, caption_fn) -> dict:
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    pc = cfg["platforms"]["youtube"]
    creds = Credentials(
        None,
        refresh_token=os.environ["YOUTUBE_REFRESH_TOKEN"],
        client_id=os.environ["YOUTUBE_CLIENT_ID"],
        client_secret=os.environ["YOUTUBE_CLIENT_SECRET"],
        token_uri="https://oauth2.googleapis.com/token",
        scopes=["https://www.googleapis.com/auth/youtube.upload",
                "https://www.googleapis.com/auth/youtube"],
    )
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    body = {
        "snippet": {
            "title": script["title"][:100],
            "description": caption_fn(script, 5000, max_tags=15),
            "tags": script["tags"][:20],
            "categoryId": pc["category_id"],
            "defaultLanguage": "en",
        },
        "status": {
            "privacyStatus": pc["privacy"],
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": pc.get("contains_synthetic_media", True),
        },
    }
    media = MediaFileUpload(str(files["horizontal"]), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    vid = resp["id"]
    try:  # custom thumbnails need a phone-verified channel
        yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(files["thumbnail"]))).execute()
    except Exception as e:  # noqa: BLE001
        print(f"  [youtube] thumbnail skipped: {e}")
    return {"id": vid, "url": f"https://www.youtube.com/watch?v={vid}"}
