"""One-time helper: opens a browser, you sign in to the YouTube channel, it prints a refresh token.

Either pass the downloaded client JSON:
  python scripts/get_youtube_token.py client_secret_xxxx.json
or, with no file, it uses YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET from .env (or asks you for them):
  python scripts/get_youtube_token.py
"""
import os
import sys
from getpass import getpass
from pathlib import Path

from dotenv import load_dotenv
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube"]

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

if len(sys.argv) > 1:
    flow = InstalledAppFlow.from_client_secrets_file(sys.argv[1], SCOPES)
else:
    cid = os.environ.get("YOUTUBE_CLIENT_ID") or input("Client ID: ").strip()
    secret = os.environ.get("YOUTUBE_CLIENT_SECRET") or getpass("Client secret (hidden): ").strip()
    flow = InstalledAppFlow.from_client_config({"installed": {
        "client_id": cid, "client_secret": secret,
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": ["http://localhost"],
    }}, SCOPES)

creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
print("\nAdd these to .env (and later to GitHub Secrets):\n")
print("YOUTUBE_CLIENT_ID=", creds.client_id, sep="")
print("YOUTUBE_CLIENT_SECRET=", creds.client_secret, sep="")
print("YOUTUBE_REFRESH_TOKEN=", creds.refresh_token, sep="")
