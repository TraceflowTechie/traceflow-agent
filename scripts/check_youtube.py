"""Checks the YouTube credentials in .env and shows which channel the agent will upload to.

  python scripts/check_youtube.py
"""
import os
from pathlib import Path

from dotenv import load_dotenv
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
missing = [k for k in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN") if not os.environ.get(k)]
if missing:
    raise SystemExit(f"Missing in .env: {', '.join(missing)}")

creds = Credentials(None, refresh_token=os.environ["YOUTUBE_REFRESH_TOKEN"],
                    client_id=os.environ["YOUTUBE_CLIENT_ID"], client_secret=os.environ["YOUTUBE_CLIENT_SECRET"],
                    token_uri="https://oauth2.googleapis.com/token")
yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
items = yt.channels().list(part="snippet,statistics,status", mine=True).execute().get("items", [])
if not items:
    raise SystemExit("Signed in, but this Google account has no YouTube channel. Re-run get_youtube_token.py and pick the Traceflow channel.")
ch = items[0]
print("✓ YouTube credentials work")
print(f"  Channel : {ch['snippet']['title']}")
print(f"  URL     : https://www.youtube.com/channel/{ch['id']}")
print(f"  Videos  : {ch['statistics'].get('videoCount', 0)}")
print("\nIf this isn't the Traceflow channel, run scripts/get_youtube_token.py again and pick the right one.")
