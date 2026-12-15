"""YouTube Data API v3: upload the episode, add chapters, file it in a per-subject playlist,
and upload a Shorts teaser that links back to the full video."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from ..curriculum import SUBJECT_TITLES


def _client():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = Credentials(
        None,
        refresh_token=os.environ["YOUTUBE_REFRESH_TOKEN"],
        client_id=os.environ["YOUTUBE_CLIENT_ID"],
        client_secret=os.environ["YOUTUBE_CLIENT_SECRET"],
        token_uri="https://oauth2.googleapis.com/token",
        scopes=["https://www.googleapis.com/auth/youtube.upload",
                "https://www.googleapis.com/auth/youtube"],
    )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("*", "")).strip()


def _ts(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


def chapters(script: dict, ep_dir: Path | None) -> str:
    """YouTube chapter rules: first at 0:00, at least 3 chapters, each at least 10 s long."""
    tl_path = Path(ep_dir) / "timeline.json" if ep_dir else None
    if not tl_path or not tl_path.exists():
        return ""
    starts = [s["start"] for s in json.loads(tl_path.read_text(encoding="utf-8"))["scenes"]]
    total = json.loads(tl_path.read_text(encoding="utf-8"))["total"]
    items = []
    for i, (sc, st) in enumerate(zip(script["scenes"], starts)):
        label = "Intro" if i == 0 else ("Recap" if sc["kind"] == "summary" else _clean(sc["heading"]))
        if items and st - items[-1][0] < 10:
            continue                       # too close to the previous chapter: merge into it
        items.append((0.0 if i == 0 else st, label[:60]))
    if items and total - items[-1][0] < 10:  # last chapter too short
        items.pop()
    if len(items) < 3:
        return ""
    return "Chapters:\n" + "\n".join(f"{_ts(t)} {label}" for t, label in items)


def _upload(yt, path: Path, body: dict) -> str:
    from googleapiclient.http import MediaFileUpload
    media = MediaFileUpload(str(path), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    return resp["id"]


def _playlist_id(yt, title: str, description: str, privacy: str) -> str:
    page = None
    while True:
        r = yt.playlists().list(part="snippet", mine=True, maxResults=50, pageToken=page).execute()
        for it in r.get("items", []):
            if it["snippet"]["title"].strip().lower() == title.strip().lower():
                return it["id"]
        page = r.get("nextPageToken")
        if not page:
            break
    r = yt.playlists().insert(part="snippet,status", body={
        "snippet": {"title": title[:150], "description": description[:5000], "defaultLanguage": "en"},
        "status": {"privacyStatus": privacy},
    }).execute()
    print(f"  [youtube] created playlist: {title}")
    return r["id"]


def _status(pc: dict) -> dict:
    return {"privacyStatus": pc["privacy"], "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": pc.get("contains_synthetic_media", True)}


def publish(script: dict, files: dict, cfg: dict, caption_fn) -> dict:
    from googleapiclient.http import MediaFileUpload

    pc = cfg["platforms"]["youtube"]
    yt = _client()

    # ---- 1. main episode, with chapters right after the intro paragraph (where viewers look)
    desc = caption_fn(script, 5000, max_tags=15)
    chap = chapters(script, files.get("dir")) if pc.get("chapters", True) else ""
    if chap:
        parts = desc.split("\n\n", 2)
        desc = "\n\n".join(parts[:2] + [chap] + parts[2:])[:5000]
    vid = _upload(yt, files["horizontal"], {
        "snippet": {"title": script["title"][:100], "description": desc, "tags": script["tags"][:20],
                    "categoryId": pc["category_id"], "defaultLanguage": "en"},
        "status": _status(pc),
    })
    url = f"https://www.youtube.com/watch?v={vid}"
    result = {"id": vid, "url": url, "chapters": bool(chap)}
    try:  # custom thumbnails need a phone-verified channel
        yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(files["thumbnail"]))).execute()
    except Exception as e:  # noqa: BLE001
        print(f"  [youtube] thumbnail skipped: {e}")

    # ---- 2. per-subject playlist (extras must never fail the main upload)
    if pc.get("playlists", True):
        try:
            subj = SUBJECT_TITLES.get(script["subject"], script["subject"])
            title = pc.get("playlist_title", "{subject} in 5 Minutes").format(subject=subj)
            pid = _playlist_id(yt, title, f"Daily 5-minute {subj} tutorials, in order. New episodes every day.",
                               pc["privacy"])
            yt.playlistItems().insert(part="snippet", body={"snippet": {
                "playlistId": pid, "resourceId": {"kind": "youtube#video", "videoId": vid}}}).execute()
            result["playlist"] = f"https://www.youtube.com/playlist?list={pid}"
            print(f"  [youtube] added to playlist: {title}")
        except Exception as e:  # noqa: BLE001
            print(f"  [youtube] playlist step skipped: {e}")

    # ---- 3. Shorts teaser that sends viewers to the full episode
    short = files.get("short")
    if pc.get("shorts", True) and short and Path(short).exists():
        try:
            hook = _clean(script["scenes"][0].get("heading") or script.get("hook") or script["title"])
            tags = " ".join("#" + re.sub(r"\W", "", h) for h in script["hashtags"][:3])
            sid = _upload(yt, Path(short), {
                "snippet": {
                    "title": f"{hook} #Shorts"[:100],
                    "description": (f"Full 5-minute tutorial: {url}\n\n{_clean(script['title'])}\n\n"
                                    f"New tutorials every day on Kafka, Confluent, Kubernetes & Flink.\n\n"
                                    f"#Shorts {tags}")[:5000],
                    "tags": script["tags"][:15],
                    "categoryId": pc["category_id"], "defaultLanguage": "en"},
                "status": _status(pc),
            })
            result["short_url"] = f"https://www.youtube.com/shorts/{sid}"
            print(f"  [youtube] ✓ Short {result['short_url']}")
        except Exception as e:  # noqa: BLE001
            print(f"  [youtube] Short skipped: {e}")
    return result
