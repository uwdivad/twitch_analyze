# Handoff: readability refactor and documentation refresh

Written 2026-12-27. Branch `feature/ocr-feed-capture-auto-clip`.

## State

Everything below is in the working tree and **not committed**. No route, response, Kafka payload, table, setting or stored file format changed.

Before committing:

- Do not use `git add -A`. `.claude/` is not gitignored, and the untracked `data/`, `logs/` and `notebooks/` folders at the repo root are not part of this work.
- New files that must be added: `backend/app/api/routes/` (the old `backend/app/api/routes.py` is deleted), `backend/app/services/ocr_capture_store.py`, `backend/app/services/vod_peaks.py`, `backend/app/storage/clickhouse_schema.py`, `frontend/src/features/live/`, `frontend/src/features/shared/`, `frontend/src/components/ViewErrorBoundary.tsx`, `frontend/src/hooks/useFeatureFlags.ts`, `frontend/src/hooks/useHashView.ts`, the new files under `frontend/src/features/{clips,ocr,settings,streams,vod}/`, and this file.

## What changed

Backend:

- `app/api/routes.py` (about 1,190 lines) is now the package `app/api/routes/`, one module per feature plus `deps.py`. `__init__.py` re-exports every route function and dependency. A module must not share a name with a route function (hence `clip_jobs.py`).
- `app/storage/clickhouse.py` is sectioned by feature; every statement goes through `_query`, `_insert` or `_command` under the one lock. Column tuples and runtime DDL are in `clickhouse_schema.py`.
- `ClickHouseConsumerWorker` subclasses `BatchConsumerWorker`, like the transcript and OCR consumers.
- `app/services/vod_peaks.py` holds the pure peak maths; `app/services/ocr_capture_store.py` holds the capture files (`CaptureStore`). The OCR capture loop and the audio capture worker are split into named steps.

Frontend:

- `App.tsx` is a thin shell (about 125 lines, was about 560). Live dashboard state is in `features/live/` (`useLiveDashboard`, `useTranscriptionJob`, `LiveView`).
- VODs, Clips, Streams, OCR and Settings are lazy chunks. Initial JavaScript went from 785 kB to about 576 kB.
- `features/shared/` holds the polling hook and the storage, error and date helpers. `api/client.ts` has one `apiFetch` that every call goes through.

Docs updated: `README.md`, `AGENTS.md`, `CLAUDE.md`, `.env.example` (`KICK_API_URL`, `YOUTUBE_BASE_URL`), `docs/architecture-notes.md`, `docs/project-flow.md`, `docs/llm-summary-flow.md`, both GCP docs, `k8s/local/README.md`, `docs/ui-ux-analysis.md` (marked historical). The full list is the 2026-12-27 entry in `docs/change-log.md`.

## Behavior differences

- Fixed: deleting a clip did not send `X-API-Key`, so it returned 401 when `API_AUTH_TOKEN` was set (`frontend/src/api/clips.ts`).
- Fixed: `backend/tests/test_audio_capture.py` compared a forward-slash path and failed on Windows.
- A crash or failed chunk load in a lazy view shows "This view could not be loaded" instead of blanking the app.
- The chat consumer's Kafka retry warning reads "retrying ClickHouse consumer start" (was "retrying consumer start"). Route log records come from `app.api.routes.<module>`.

## Verification

| Check | Result |
| --- | --- |
| `cd backend && PYTHONPATH=. pytest` | 490 passed (was 489 passed, 1 failed) |
| `cd frontend && npm run build` | clean, no chunk-size warning |
| `docker compose config --quiet` | exit 0 |
| Route table before and after the split | identical, 54 routes |
| Old and new `ClickHouseRepository` on the local database (565k chat rows) | 20 queries, identical results |
| Old and new `detect_peaks`, `build_peak_label`, `choose_bucket_seconds` on random inputs | identical |
| Backend on port 8001 with Vite on 5174 | all six views rendered with real data, no failed API calls |

Not exercised live: a new VOD import, a clip, an OCR watch or capture, and transcription. Those rest on the unit tests and a diff review.

On Windows the test command is `Set-Location backend; $env:PYTHONPATH='.'; ..\.venv\Scripts\python.exe -m pytest -q`.

## Open issues, not changed

- `AudioCaptureWorker` uses asyncio subprocesses, which uvicorn's Windows event loop does not support, so timed transcription from the API is expected to fail on Windows. If its ffmpeg fails to start, the streamlink process already started is not terminated.
- A malformed `tmi-sent-ts` or `emotes` IRC tag raises in `app/ingestion/irc.py` and drops the connection (it reconnects) instead of skipping one line.
- A VOD over `VOD_MAX_COMMENTS` fails only after up to one page past the limit has been published to Kafka.
- Clips and OCR polling stop after 5 consecutive failures until the view is reopened; there is no retry button.
- The transcript, OCR and VOD DDL exists in both `sql/init-clickhouse.sql` and `clickhouse_schema.py`.
- `_write_json_atomic` is duplicated in `runtime_settings.py` and `ocr_watch.py`.
- `frontend/src/utils/format.ts` `formatTime` throws on an invalid date.
- `useLiveMessages` is always called with `activeChannel` `''`.
- `components/ui/Button.tsx` and `Card.tsx` are unused, as are some CSS classes.
- The GCP low-cost compose override does not cap the newer worker services.
- `k8s/local` has no manifests for the transcript worker, OCR worker or audio capture.

## Architecture pages

Private pages on claude.ai, one per feature. The overview links to the rest.

- Overview: https://claude.ai/artifact/AL89RiNw4LpiaZ5thNgH2P
- Live chat pipeline: https://claude.ai/artifact/6HtaPpJvpTW3ssFwviHZJi
- Summaries and transcription: https://claude.ai/artifact/RAEs9hN5c3EzTwfrapaPfC
- VOD chat-peak analysis: https://claude.ai/artifact/QzwavhQLbu9LJwWRNjQTu2
- Clips: https://claude.ai/artifact/9pGekr3VBKY5i3m1QmMv7N
- Streams live status: https://claude.ai/artifact/BXUGj9GufVD7RhqKL9LPut
- Stream OCR watches: https://claude.ai/artifact/BqpgzzCdXmgLyrYx4VLLA7
- OCR feed capture: https://claude.ai/artifact/CXKNpz35jCczAUWDPV1mrw
- Settings and feature flags: https://claude.ai/artifact/UXArDuoZmP39wtshWJrUux

## Suggested next steps

1. Review the diff and commit it on this branch.
2. Try the four paths that were not exercised live (VOD import, clip, OCR watch or capture, transcription) against the running stack.
3. Pick from the open issues; the IRC tag parsing and the missing retry button are the smallest.
