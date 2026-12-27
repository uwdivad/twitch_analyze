# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Twitch Analyze is a realtime Twitch chat analytics stack used as a personal project for practicing large-scale streamed-data handling (Kafka + ClickHouse), not a typical CRUD app. Backend: FastAPI/Pydantic/async Python. Frontend: React + TypeScript + Vite. See `AGENTS.md` for repo-guideline conventions (module layout, naming, PR/commit style) — read it alongside this file.

## Commands

```bash
# Local stack (Docker)
cp .env.example .env
docker compose up --build
docker compose config --quiet        # validate compose syntax

# Script-based startup (no Docker for backend/frontend/worker)
.venv/bin/python scripts/start.py infra   # Kafka, ClickHouse, Kafka Console only
.venv/bin/python scripts/start.py all     # infra + backend + worker + ocr-worker + frontend

# Backend tests
cd backend && PYTHONPATH=. pytest
cd backend && PYTHONPATH=. pytest tests/test_summaries.py -k some_test  # single test

# Frontend
cd frontend && npm run dev      # Vite dev server
cd frontend && npm run build    # tsc typecheck + build (this is the frontend "test")
```

Local URLs: dashboard `http://localhost:5173`, API docs `http://localhost:8000/docs`, Kafka Console `http://localhost:8080`, Grafana `http://localhost:3000`.

`TWITCH_CHANNELS` in `.env` controls which channels are ingested; IRC mode (the default) can read public chat without Twitch credentials.

## Architecture

Core pipeline (required, not optional — do not design around bypassing Kafka):

```
Twitch IRC (default) or EventSub  ->  FastAPI ingest (backend/app/main.py lifespan)
  -> Kafka topic twitch.chat.messages (key: channel_id:session_id)
  -> ClickHouseConsumerWorker (backend/app/workers/clickhouse_consumer.py, separate process)
  -> ClickHouse chat_messages table
  -> FastAPI query API (backend/app/api/routes.py) -> React dashboard
```

In parallel, ingestion also broadcasts each message directly to `RealtimeHub` (backend/app/storage/realtime.py), which fans out over an `/api/messages/stream` SSE endpoint to the frontend's live feed — this path is independent of Kafka/ClickHouse so the live feed has lower latency, while ClickHouse remains the durable/historical source.

Key backend modules:
- `app/ingestion/irc.py`, `app/ingestion/twitch.py` — Twitch IRC and EventSub clients; normalize raw events into `ChatMessage` (`app/models/chat.py`) while preserving the raw payload in `raw_event`.
- `app/storage/kafka.py` — `KafkaJsonProducer` base + `KafkaChatProducer`; also reused for transcript segments.
- `app/storage/clickhouse.py` — `ClickHouseRepository`, the only ClickHouse access point. **All queries are serialized through a shared client** because `clickhouse-connect` sessions don't support concurrent queries — don't add a second concurrent ClickHouse client.
- `app/storage/realtime.py` — `RealtimeHub`, in-memory recent-message buffer + per-subscriber `asyncio.Queue` fanout consumed by the SSE endpoint.
- `app/workers/clickhouse_consumer.py`, `app/workers/transcript_consumer.py` — standalone Kafka consumer processes that batch-insert into ClickHouse and commit offsets only after a successful insert. Run as separate processes/containers, not inside the FastAPI app.
- `app/workers/audio_capture.py` — optional streamlink/ffmpeg audio capture + OpenAI transcription, feeds the transcript Kafka topic.
- `app/services/summaries.py` — `SummaryService.generate()`: builds a bounded context from `ClickHouseRepository.summary_context()` (counts, top chatters/emotes, sampled messages, spike windows — never the full raw history) and calls OpenAI to produce a Markdown chat summary, persisted to `chat_summaries`. See `docs/llm-summary-flow.md` for the full prompt/storage contract before touching this path.
- `app/ingestion/vod_replay.py` — Twitch VOD chat-replay fetcher over Twitch's undocumented web GQL API (`TwitchGqlClient`, `parse_vod_reference`, `normalize_comment`). Comments become `ChatMessage`s with `source='vod'`, `session_id='vod:<video_id>'` and `event_ts` = original air time. GQL URL, client id and persisted-query hash are settings (`TWITCH_GQL_*`).
- `app/services/vod_analysis.py` — `VodAnalysisService.run()`: fetch → publish to the normal Kafka chat topic → `flush()` → wait for the ClickHouse consumer to catch up → bucket activity → peak detection (rolling-median/MAD z-score, extents, heuristic keyword labels) → `vod_analyses`. `VodLabelService` optionally adds OpenAI peak titles. Jobs run as asyncio tasks in the API process (`app.state.vod_jobs`/`vod_tasks`).
- `/api/vods*` routes (`routes.py`): `POST /api/vods/analyze` (202; returns the stored completed analysis with no job unless `force`), `GET /api/vods`, `GET /api/vods/{id}`, `GET /api/vods/{id}/activity`, `GET /api/vods/{id}/export?format=json|csv` (attachment download built by `app/services/vod_export.py`), `POST /api/vods/{id}/label`.
- `app/services/clips.py` — `ClipService.run()`: save the last N minutes of a live channel's in-progress VOD as an MP4. Resolve the live VOD (`app/ingestion/live_vod.py`, `TwitchLiveVodSource` over the same GQL client: `user.stream` + newest `ARCHIVE` video matched by start time) → `streamlink --stream-url` for the VOD playlist → fetch/parse the HLS playlist (`app/ingestion/hls.py`), keep the tail segments, write a local VOD playlist → `ffmpeg -c copy` with `-progress` → `<job_id>.mp4` + `<job_id>.json` sidecar in `CLIP_OUTPUT_DIR`. Completed jobs are reloaded from sidecars at startup (`load_clip_jobs`). Jobs run as asyncio tasks in the API process (`app.state.clip_jobs`/`clip_tasks`); no Kafka/ClickHouse involvement (clips are files, not chat data). Jobs with `mode="live"` ("Clip now") skip the VOD: `_run_live` resolves the live playlist (`frame_grab.resolve_live_url`) and saves every segment it lists at that moment (about 30 s on Twitch). `LiveVodSource` is a protocol keyed by `platform` so other platforms can be added.
- `/api/clips*` routes: `POST /api/clips` (202, `{channel, platform, mode, duration_minutes}`), `GET /api/clips`, `GET /api/clips/{id}`, `GET /api/clips/{id}/download` (FileResponse), `DELETE /api/clips/{id}` (cancels a running job).
- `app/services/ocr_watch.py` — `OcrWatchManager` (`app.state.ocr`): stream OCR watches. Per watch, an asyncio task in the API process resolves the live HLS URL (`streamlink --stream-url`), grabs one cropped frame per interval with ffmpeg (`app/ingestion/frame_grab.py`), OCRs it locally (`app/services/ocr_engine.py`, RapidOCR behind the `OcrEngine` protocol, imported lazily) and debounces: text is emitted only when confident, identical for `ocr_stable_samples` samples and different from the last emitted text. Each `OcrReading` (`app/models/ocr.py`) is published **twice** with the same `reading_id` to Kafka topic `twitch.stream.ocr` (`agent_status='pending'`, then with the agent outcome and a newer `updated_at`). Watch definitions persist in `<OCR_DATA_DIR>/watches.json`; a per-watch in-memory buffer of recent readings serves the dashboard ahead of ClickHouse.
- `app/services/ocr_agent.py` — `LiveLookupAgent`: OpenAI Responses tool loop over two read-only tools (`check_live`, `search_channels`) backed by `app/ingestion/live_status.py` (`LiveStatusSource` per platform: Twitch GQL, Kick public channel JSON, YouTube `/live` page; sources never raise, they return `LiveStatus.error`). **Stored `live_checks` are the tool results, never the model's claims**, and the OCR text is untrusted: keep the agent's tools read-only and keep `clean_handle()` validation in front of every lookup.
- `app/services/ocr_capture.py` — `OcrCaptureManager` (`app.state.ocr_captures`): OCR feed captures, the app version of `notebooks/ocr_feed_capture.ipynb`. Per capture, an asyncio task keeps one ffmpeg connected (`app/ingestion/frame_stream.py`, concatenated PNGs on stdout, one per `interval_seconds`) for a set number of minutes and OCRs **every** frame (a watch saves only repeated text; a kill feed never repeats). Optional match gate: read only while a long digit run (the match ID) shows in a second region, checked every `gate.interval_seconds`. `app/services/ocr_names.py` holds the pure name logic (name pattern, similarity merging, `streamer_pairs`, `NameTracker`, `analyze`); thresholds there come from the notebook. A name read in `live_min_samples` samples is looked up once per platform through the same `LiveStatusSource`s as the agent (exact handle, then search). Samples are files (`<OCR_DATA_DIR>/captures/<id>.jsonl` + `<id>.json`, reloaded at startup); each lookup is also published once to `twitch.stream.ocr` as an `OcrReading` with `watch_id` = capture id. The whole-capture analysis runs in a thread and is cached per sample count. With `auto_clip`, a looked-up account that is live on Twitch in the scanned channel's category gets a live-buffer clip (`clips.start_live_clip`, injected as `clip=` in `main.py`); the outcome is kept on the account as `clip_job_id` / `clip_note`.
- `/api/ocr/captures*` routes: `POST /api/ocr/captures/preview`, `GET/POST /api/ocr/captures` (202), `GET /api/ocr/captures/{id}` (capture + newest log rows), `GET .../analysis`, `GET .../frame` (the last scanned frame as a JPEG data URL plus the text read in it; memory only, feeds the side-by-side live view in `CaptureLiveView.tsx`), `GET .../log` (text download), `POST .../stop`, `POST .../search`, `POST .../agent` (both run in the background; poll the capture), `DELETE /api/ocr/captures/{id}`.
- `app/workers/ocr_consumer.py` — writes OCR readings to `stream_ocr_readings` (`ReplacingMergeTree(updated_at)`; read with `LIMIT 1 BY reading_id`). It and `transcript_consumer.py` subclass `app/workers/batch_consumer.py` (`BatchConsumerWorker`: batch, insert, commit after a successful insert, stop fetching while an insert is failing).
- `/api/ocr*` routes: `POST /api/ocr/snapshot` (full-frame JPEG for the region picker), `POST /api/ocr/preview` (one OCR sample, nothing saved), `GET/POST /api/ocr/watches`, `PATCH/DELETE /api/ocr/watches/{id}`, `GET /api/ocr/readings` (ClickHouse merged with the recent buffer; buffer only when ClickHouse fails).
- `app/ingestion/media_tools.py` — shared blocking-subprocess helpers for streamlink/ffmpeg (`run_tool`, `resolve_stream_url`, `ToolFailure`; `ClipFailure` is the same class). Subprocesses run through `subprocess` in threads because uvicorn's Windows selector loop has no asyncio subprocess support.
- `app/services/stream_status.py` — `StreamStatusService.lookup(name, overrides, settings)`: keyless "is this streamer live?" checks run concurrently on Twitch (web GQL `user.stream` via `TwitchGqlClient.query`), Kick (`kick.com/api/v2/channels/<slug>`, Cloudflare-fronted) and YouTube (`youtube.com/@handle/live`: canonical `watch?v=` + `"isLiveNow":true` means live, canonical `/channel/UC…` means offline). Pure parsers (`twitch_status_from_gql`, `kick_status_from_json`, `parse_youtube_live_page`) are separate from the HTTP code for tests. One failing platform becomes that platform's `state="error"` entry, never a request failure. A short per-(platform, handle) TTL cache (`STREAM_STATUS_CACHE_SECONDS`) absorbs the dashboard's polling. One instance lives on `app.state.stream_status` (shared aiohttp session, closed at shutdown). Models in `app/models/streams.py`.
- `GET /api/streams/status?name=<name>&twitch=&kick=&youtube=` (`routes.py`): `StreamStatusResponse` with exactly three `PlatformStatus` entries (twitch, kick, youtube); per-platform query params override the handle. 400 only when the name is unusable everywhere; gated by `enable_stream_status`.
- `app/core/config.py` — single `Settings` (pydantic-settings) object via `get_settings()`, reads `.env` plus the dashboard-saved overrides file (`SETTINGS_OVERRIDES_FILE`, which takes precedence; `ENV_ONLY_SETTINGS` can't be overridden). `app/core/runtime_settings.py` is the Settings-page catalog: **every new `Settings` field needs a `SettingSpec` there unless it's in `ENV_ONLY_SETTINGS`** (a test enforces it; env-only settings never appear on the page), including its group and when it applies. Feature flags (`enable_*`) are enforced in routes with `require_feature(...)`. `app/ingestion/manager.py` `IngestionManager` owns the Twitch client so settings saves can restart ingestion.

**Live vs VOD rows:** `chat_messages.source` is `'live'` or `'vod'`. Every live dashboard query must keep filtering `source='live'` (`_message_filters(source="live")` in `clickhouse.py`) or VOD imports will inflate live analytics; VOD queries filter by `session_id` + `source='vod'`. `ensure_vod_schema()` migrates existing volumes (column, TTL on `received_at`, `vod_analyses`) and runs at startup in both the API and the consumer worker.

Dashboard endpoints fail soft by design: `/api/messages/recent` falls back to the in-memory `RealtimeHub` buffer if ClickHouse fails, and analytics endpoints return empty lists/zero counts on ClickHouse errors rather than raising. Preserve this pattern when adding endpoints.

ClickHouse schema (`sql/init-clickhouse.sql`): `chat_messages` is append-only, `ReplacingMergeTree`, partitioned by month, ordered by `(channel_id, session_id, event_ts, message_id)`. Other tables (`channels`, `stream_sessions`, `chat_interval_stats`, `chat_summaries`) follow the same append-heavy/analytical shape — see `docs/architecture-notes.md` for the full data-modeling rationale (why ClickHouse, why Kafka is mandatory, session-bucketing fallback rules).

Frontend (`frontend/src`): `App.tsx` is the dashboard root; `api/client.ts` wraps REST calls; `hooks/useLiveMessages.ts` consumes the SSE stream via `EventSource` and queues/flushes live messages at a user-selected display cadence (decoupled from render rate to survive high-volume chat); `components/` holds the dashboard panels (`LiveFeed`, `SummaryPanel`, `TranscriptionPanel`, charts, etc.); `types.ts` mirrors backend Pydantic models. `App.tsx` switches between the Live dashboard, the VODs, Clips, Streams and OCR views via a segmented control persisted in `location.hash` (`#live` / `#vods` / `#clips` / `#streams` / `#ocr`); the topbar gear opens `#settings` (`features/settings/`: server settings via `/api/settings`, plus per-browser preferences from `hooks/usePreferences.ts`).
- `features/streams/` — the Streams view (`StreamsView`, memoized): one account-name search (`StreamSearchForm`) and three `PlatformCard`s (Twitch, Kick, YouTube) that show live/offline/not-found/error state, embed the live player muted (`players/TwitchChannelPlayer` via the shared `utils/twitchEmbed.ts` loader, plain iframes for Kick `player.kick.com/<slug>` and YouTube `embed/<video_id>`), and let each platform use its own handle (`Edit` → override). `useStreamStatus` fetches `/api/streams/status`, re-polls every 60 s while the tab is visible, keys players on the stream identity so refreshes don't reload iframes, and keeps the open lookup in sessionStorage. API wrapper in `api/streams.ts`; `streams.css` imported by `StreamsView.tsx`.
- `features/clips/` — the Clips view (`ClipsView`, memoized): platform/channel/duration form (`ClipForm`), job list with progress, download link and delete/cancel; `useClipJobs` polls `/api/clips` while any job is active. API calls in `api/clips.ts`; `clips.css` imported by `ClipsView.tsx`.
- `features/ocr/` — the OCR view (`OcrView`, memoized, `#ocr`): `OcrWatchForm` (channel, "Grab frame", `RegionPicker` drag-to-draw rectangle reported as 0..1 fractions of the frame, "Test OCR", interval, hint), the watch list and the readings list with one chip per live check; `useOcrWatches` polls `/api/ocr/watches` and `/api/ocr/readings` while any watch is enabled. API calls in `api/ocr.ts`; `ocr.css` imported by `OcrView.tsx`. A segmented control in the view switches between "Watches" and "Feed capture": `OcrCaptureForm` (two rectangles on one frame: region and match number; options remembered in localStorage), `OcrCapturePanel` (capture list, lookups, analysis tables, log tail) and `useOcrCaptures` (polls `/api/ocr/captures` and the open capture while anything is running). `RegionPicker` also takes arrow keys (move) and Shift + arrows (resize).
- `features/vod/` — the VOD view (`VodView`, memoized because App re-renders on every live flush): Twitch player embed (`VodPlayer`, needs a `localhost`/HTTPS hostname as embed `parent`), SVG activity bar with peak markers and playhead (`VodActivityBar`), peak list, and `useVodAnalysis` (job polling, sessionStorage restore of the open VOD). API calls live in `api/vods.ts`; `vod.css` is imported by `VodView.tsx` so it loads after the global styles.
- `styles/` — `tokens.css` (design tokens for light/dark), `base.css`, `components.css` (shared primitives used by `components/ui/*`), `layout.css`; imported in that order in `main.tsx`. `hooks/useTheme.ts` owns the theme (system preference until the user toggles, then localStorage; sets `data-theme` on `<html>`), and `hooks/useThemeColors.ts` exposes token colors to charts.

## Docs worth reading before larger changes

- `docs/architecture-notes.md` — design rationale: why Kafka is required on the main path, why ClickHouse, data/session modeling rules, deployment direction.
- `docs/project-flow.md` — Mermaid diagrams of the end-to-end flow and ClickHouse data shape.
- `docs/llm-summary-flow.md` — exact request/response/storage contract for the summary feature.
- `docs/change-log.md` — record notable behavior changes here when you make them (per `AGENTS.md`).
