# Handoff: readability refactor and documentation refresh

Written 2026-12-27, updated 2026-12-28.

## State

The refactor below was merged to `main` on 2026-12-28 (PR #8). No route, response, Kafka payload, table, setting or stored file format changed.

The open issues this file used to list are fixed on the branch `fix/handoff-open-issues`; see "Open issues" below and the 2026-12-28 entry in `docs/change-log.md`.

The untracked `data/`, `logs/` and `notebooks/` folders at the repo root are not part of either change. Do not use `git add -A`.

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

## Open issues

The eleven issues listed here on 2026-12-27 were fixed on 2026-12-28:

| Issue | Fix |
| --- | --- |
| `AudioCaptureWorker` used asyncio subprocesses (fails under uvicorn on Windows) and leaked streamlink when ffmpeg failed to start | `CapturePipeline` uses blocking `subprocess` in threads and stops streamlink if ffmpeg cannot start |
| A malformed `tmi-sent-ts` or `emotes` IRC tag dropped the connection | The bad value is skipped; any other unparseable line is logged and skipped |
| A VOD over `VOD_MAX_COMMENTS` failed only after publishing up to a page past the limit | The limit is checked before each publish |
| Clips and OCR polling stopped after 5 failures with no way to restart | Retry button (`PollStalledNotice`) |
| Transcript, OCR and VOD DDL in two files | `tests/test_schema_sync.py` fails on any difference, including the k8s copy |
| `_write_json_atomic` duplicated | `app/core/files.py` `write_json_atomic` |
| `formatTime` threw on an invalid date | Returns `--:--` |
| `useLiveMessages` always called with `activeChannel` `''` | Argument removed |
| Unused `Button.tsx`, `Card.tsx` and CSS classes | `Card.tsx`, `.mono` and `.dim` deleted; `Button` is used by the Retry button |
| GCP low-cost override did not cap the newer services | Memory limits for `transcript-worker`, `ocr-worker` and `audio-capture` |
| `k8s/local` had no manifests for the transcript worker, OCR worker or audio capture | Three new manifests |

Still open:

- The k8s backend pod has no persistent volumes for clips, OCR data or saved settings.
- Not exercised live: a new VOD import, a clip, an OCR watch or capture, transcription against a real stream, and the new k8s manifests on a running cluster.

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

1. Review and merge `fix/handoff-open-issues`.
2. Try the paths that were not exercised live against the running stack, transcription first since its subprocess handling changed.
