# TechTube Agent

An AI agent that publishes a **5-minute tutorial video every day** on **Apache Kafka, Confluent Kafka, Kubernetes and Apache Flink**, posting it to **YouTube, Instagram (Reels), Facebook (Page) and LinkedIn**.

```
 ┌───────────┐   ┌──────────────┐   ┌──────────┐   ┌──────────────┐   ┌──────────────────────────┐
 │ Curriculum│──▶│ Claude writes│──▶│ TTS voice│──▶│ Slides+ffmpeg│──▶│ YouTube · IG · FB · LI   │
 │ (rotation)│   │ 5-min script │   │ per scene│   │ 16:9 + 9:16  │   │ uploads + state.json     │
 └───────────┘   └──────────────┘   └──────────┘   └──────────────┘   └──────────────────────────┘
```

**Two agents**
- **Creator agent** (`agent/`) – plans, writes, voices, renders and publishes.
- **QA agent** (`qa_agent/`) – an independent tester that checks every episode against current platform standards (`qa_agent/standards.yaml`) and **blocks publishing** if anything fails. On failure it hands its findings back to the creator, which rewrites and rebuilds once.

**Daily flow**
1. **Plan** – subjects rotate daily (Kafka → Confluent → Kubernetes → Flink). Each subject walks a built-in syllabus (`agent/curriculum.py`, ~64 lessons). When a syllabus runs out, Claude picks the next advanced topic, avoiding repeats.
2. **Write** – Claude writes a structured script: 7–14 scenes (title, concept bullets, ≥2 code/YAML/CLI examples, pitfalls, recap), ~725 narrated words ≈ 5 min, plus title, description, hashtags and tags. If it misses the length target, it is asked to revise automatically.
3. **Voice** – each scene is narrated with word-level timings. Default: free Microsoft Edge neural voice; automatic fallback to **Kokoro**, a free open-source neural voice that runs locally. A video can never ship silent.
4. **Render** – per-subject neon gradient themes (Kafka orange/purple, Confluent cyan/blue, Kubernetes mint/blue, Flink pink/magenta), Poppins + JetBrains Mono, highlighted key terms, bullets that slide in exactly when the narrator says them, code that types in line by line, scene fades, an animated progress bar and **TikTok-style word-by-word captions**. Audio is normalised to −14 LUFS / −1.5 dBTP. Outputs: `video_16x9.mp4` 1080p30 (YouTube/LinkedIn/Facebook), `video_9x16.mp4` 1080×1920 with a native vertical layout inside Instagram's safe zone, and a bold `thumbnail.jpg`.
4b. **QA agent** – see below; a failing episode is never posted.
5. **Publish** – uploads to every enabled platform. A failure on one platform never blocks the others; failed ones can be retried with `retry`.
6. **Remember** – `state.json` records what was posted so lessons are never repeated.

---

## 1. Quick start (no keys needed)

```bash
pip install -r requirements.txt          # also needs ffmpeg installed
python -m agent.main run --offline --dry-run
# → out/<date>_kafka_ep01/video_16x9.mp4, video_9x16.mp4, thumbnail.jpg
```

Then with a Claude key, still without posting:

```bash
cp .env.example .env    # fill in ANTHROPIC_API_KEY
python -m agent.main run --dry-run
```

## 2. Platform credentials

Put all of these in `.env` (local) or **GitHub → Settings → Secrets → Actions** (scheduled).

| Platform | What you need | How |
|---|---|---|
| **Claude** | `ANTHROPIC_API_KEY` | console.anthropic.com |
| **YouTube** | `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN` | Google Cloud Console → enable *YouTube Data API v3* → OAuth client (Desktop app) → download JSON → `python scripts/get_youtube_token.py client_secret.json` and sign in with the channel account. Publish the OAuth consent screen to **Production** or the refresh token expires after 7 days. |
| **Facebook** | `FB_PAGE_ID`, `FB_PAGE_ACCESS_TOKEN` | Meta developer app → permissions `pages_manage_posts`, `pages_read_engagement`, `publish_video` → exchange for a **long-lived user token**, then `GET /me/accounts` gives a Page token that doesn't expire. |
| **Instagram** | `IG_USER_ID`, `IG_ACCESS_TOKEN` | Instagram **Business/Creator** account linked to the FB Page. Permissions `instagram_basic`, `instagram_content_publish`. `GET /{page-id}?fields=instagram_business_account` gives the IG user ID. Uses Instagram API with Facebook Login (needed for resumable upload). |
| **LinkedIn** | `LINKEDIN_ACCESS_TOKEN`, `LINKEDIN_OWNER_URN` | LinkedIn developer app → products *Share on LinkedIn* (personal, scope `w_member_social`) or *Community Management API* (company page, scope `w_organization_social`). Owner is `urn:li:person:…` or `urn:li:organization:…`. |

Turn any platform off in `config.yaml` (`enabled: false`).

## 3. Schedule it daily

**GitHub Actions (recommended, free):** push this folder to a **private** repo, add the secrets, done. `.github/workflows/daily.yml` runs **once a day at 18:47 IST** (plus a 21:17 IST catch-up that only posts if GitHub dropped the run) (change the two `cron` lines; GitHub cron is UTC), `posts_per_day` in `config.yaml` caps how many episodes go out per day, commits `state.json` back, and keeps the videos as build artifacts for 14 days. Use *Actions → Daily tutorial → Run workflow* to trigger it manually or force a subject / dry run.

**Your own server (cron):**
```cron
31 3 * * *  cd /opt/techtube-agent && /usr/bin/python3 -m agent.main run >> agent.log 2>&1
```

**Docker:** `docker build -t techtube . && docker run --env-file .env -v $PWD/state.json:/app/state.json -v $PWD/out:/app/out techtube`

## Traffic features (YouTube)

Every episode is published for discovery, not just uploaded (settings in `config.yaml → platforms.youtube`):

- **Search-first titles, descriptions and tags.** Claude writes titles that start with the phrase people search ("Kafka Partitions Explained: …") and descriptions whose first sentence shows in search results.
- **Chapters.** `0:00 Intro · 0:42 Why partitions? …` are generated from the real scene timings (YouTube rules: start at 0:00, ≥3 chapters, ≥10 s each) so chapters can show in YouTube and in Google "key moments".
- **Playlists.** Each episode is added to "<Subject> in 5 Minutes | Traceflow" (created automatically), so viewers binge the series and YouTube suggests the next episode.
- **Shorts teaser.** A ≤60 s vertical cut (hook + first idea + a spoken "watch the full tutorial" end card) is uploaded as a Short that links to the full episode. Shorts reach people who don't follow the channel yet. QA checks it too.

Playlist or Short problems never fail the main upload; they are logged and skipped.

## 4. The QA agent

```bash
python -m qa_agent check out/2026-12-04_kafka_ep01     # → qa_report.html + qa_report.json, exit 2 on FAIL
python -m qa_agent check out/... --no-ai               # skip the Claude review
python -m qa_agent standards                           # print the standards in force
```

About 100 checks per episode, each with the measured value and the rule it was compared to:

| Area | What is tested |
|---|---|
| **Technical** (per platform) | MP4 + Fast Start (moov first), H.264 High, yuv420p, progressive, resolution/aspect, fps 24–60, BT.709, bitrate caps, file-size and duration limits (YouTube, Instagram Reels 3 s–15 min/300 MB/25 Mbps, LinkedIn 3 s–30 min, Facebook) |
| **Audio** | voice present (not silent), −14 ±1.5 LUFS, true peak ≤ −1 dBTP, no dead air > 2.5 s, AAC 48 kHz, Instagram audio ≤ 128 kbps |
| **Visual** | no black frames, warns if nothing moves for 20 s |
| **Layout** | every text box inside the Instagram Reels safe zone (top 250 / bottom 480 / right 90 px) and YouTube title-safe area; captions never cover slide content |
| **Readability** | minimum text size for phones, WCAG 2.2 AA contrast measured on the real frames |
| **Captions** | ≥ 95 % of spoken words captioned, never two on screen, one line each |
| **Content** | ~5 min length, speaking pace, short non-greeting hook, ≥ 2 code examples, CTA, bullet/code width |
| **Metadata** | YouTube title ≤ 100, description ≤ 5000, tags ≤ 500 chars, thumbnail 1280×720 ≤ 2 MB, **Instagram ≤ 5 hashtags** (enforced since Dec 2025), caption ≤ 2200, LinkedIn ≤ 3000 |
| **AI editor** (Claude, vision) | watches the thumbnail and every scene, reads the script: technical accuracy, hook, clarity, design, readability, engagement; any *critical* issue (e.g. wrong code) or score < 75 fails |

Tune thresholds in `qa_agent/standards.yaml` (each rule lists its source) and the gate in `config.yaml → qa`.

## 5. Commands

```bash
python -m agent.main run                                  # daily run
python -m agent.main run --subject flink                  # force a subject (doesn't advance rotation)
python -m agent.main run --platforms youtube,linkedin     # only some platforms
python -m agent.main run --force                          # post again even if already posted today
python -m agent.main run --tts kokoro                     # force the local voice
python -m agent.main retry out/2026-12-04_kafka_ep01      # retry only the platforms that failed
```

## 6. Customise

- **Topics:** edit `SYLLABUS` in `agent/curriculum.py` (order = posting order).
- **Voice:** `tts.engine` / `tts.fallback` in `config.yaml` (`edge` · `kokoro` · `openai` · `elevenlabs`). List Edge voices: `edge-tts --list-voices`.
- **Look:** per-subject colours in `THEMES` (`agent/render.py`) or `video.theme_overrides`; add background music with `video.music_file` (auto-ducked under the voice — use a royalty-free track, e.g. from the YouTube Audio Library).
- **Tone/structure of scripts:** `SYSTEM` and `_prompt()` in `agent/scriptwriter.py`.

## 7. Things to know before going live

- **YouTube API:** since 2 Nov 2026, uploads from unverified API projects are no longer locked to private, so no audit is needed to post publicly. Uploads have their own quota bucket (100/day by default, 1 unit each), far more than one a day. Custom thumbnails need a phone-verified channel (youtube.com/verify). Keep the OAuth consent screen **In production**, or the refresh token expires after 7 days.
- **Instagram limits:** Reels via API are 3 s–15 min and ≤ 300 MB — a 5-min still-slide video is ~20–50 MB, well within. Note that reels over ~3 min are generally not recommended to non-followers, so you may want to also produce short 60–90 s teaser cuts later.
- **LinkedIn tokens** expire after ~60 days (refresh tokens are only granted to approved partners) — set a reminder to re-authorize.
- **Meta app review:** to post on behalf of a Page/IG account you own, Standard Access in development mode works; you need App Review only if others will use the app.
- **Quality control:** the script is AI-generated. For the first couple of weeks run with `--dry-run` (or set `privacy: unlisted` on YouTube) and watch a few episodes before going fully automatic. YouTube's `containsSyntheticMedia` flag is set to `true` by default because the voice is synthetic.
- **Cost:** Claude ≈ a few cents per episode; Edge TTS is free; GitHub Actions minutes are free for this workload on private repos (~5–8 min/run).
