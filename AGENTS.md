# Repository Guidelines

## Project Structure & Module Organization

This repository is a Twitch chat analytics stack. Backend code lives in `backend/app`:

- `api/routes/`: the HTTP API, one module per feature plus `deps.py` for shared dependencies. `__init__.py` combines the routers and re-exports the route functions.
- `ingestion/`: clients for outside sources (Twitch IRC and EventSub, VOD chat replay, HLS playlists, streamlink/ffmpeg helpers, live-status lookups).
- `services/`: feature logic (summaries, VOD analysis, clips, stream status, OCR watches and captures).
- `storage/`: Kafka producers, the ClickHouse repository and its schema constants, and the in-memory realtime hub.
- `workers/`: standalone Kafka consumer processes and the audio capture worker.
- `models/`: Pydantic models shared by the layers above.
- `core/`: settings, the Settings-page catalog, logging and metrics.

Backend tests live in `backend/tests`.

Frontend code lives in `frontend/src`: the app shell in `App.tsx`, one folder per view under `features/` (`live`, `vod`, `clips`, `streams`, `ocr`, `settings`), reusable UI in `components`, API calls in `api`, hooks in `hooks`, design tokens and global styles in `styles`, and shared types/utilities in `types.ts` and `utils`.

Infrastructure and operations files are in `docker-compose.yml`, `monitoring/`, `k8s/local/`, `infra/`, `sql/`, and `scripts/`. Project notes and change history are in `docs/`. `CLAUDE.md` has the detailed module-by-module architecture.

## Build, Test, and Development Commands

- `docker compose up --build`: starts the full local stack.
- `.venv/bin/python scripts/start.py infra`: starts Kafka, ClickHouse, and Kafka Console.
- `.venv/bin/python scripts/start.py all`: starts infra, backend, the ClickHouse worker, the OCR worker, and frontend.
- `cd backend && PYTHONPATH=. pytest`: runs backend tests.
- `cd frontend && npm run dev`: starts Vite locally.
- `cd frontend && npm run build`: type-checks and builds the frontend.
- `docker compose config --quiet`: validates Compose syntax.

On Windows use `.venv\Scripts\python.exe` in place of `.venv/bin/python`, and run the backend tests from PowerShell with `cd backend; $env:PYTHONPATH='.'; ..\.venv\Scripts\python.exe -m pytest`.

Kafka Console is available at `http://localhost:8080`; the main topic is `twitch.chat.messages`.

## Coding Style & Naming Conventions

Use Python 3 type hints and async patterns consistently. Keep backend modules snake_case and classes PascalCase. Use Pydantic models for structured data instead of ad hoc dictionaries where practical.

Frontend uses TypeScript React. Components should be PascalCase, hooks should start with `use`, and utility functions should be camelCase. Keep props typed explicitly. There is no repository-wide formatter configured, so match surrounding style and avoid unrelated formatting churn.

## Testing Guidelines

Backend tests use `pytest`; name files `test_*.py` and keep tests near the behavior they cover. Add regression tests for parser, storage, worker, and route changes. Frontend currently relies on TypeScript build verification; run `npm run build` for frontend changes. GitHub Actions (`.github/workflows/ci.yml`) runs the backend tests, the frontend build and `docker compose config` on every pull request and push to `main`.

## Commit & Pull Request Guidelines

Existing commits use short imperative summaries, for example `Add local Kubernetes manifests` and `Improve infra startup resilience`. Follow that style.

Pull requests should include a concise description, verification commands run, linked issue if applicable, screenshots for UI changes, and notes for config or infrastructure changes.

## Security & Configuration Tips

Copy `.env.example` to `.env` for local setup. Do not commit real Twitch credentials, access tokens, generated secrets, or local data volumes. Every new setting needs an entry in `backend/app/core/runtime_settings.py` (or `ENV_ONLY_SETTINGS`) and in `.env.example`. Document notable behavior changes in `docs/change-log.md`.
