# Twitch Analyze 🎮

Twitch Analyze is a realtime Twitch chat analytics app. It ingests live chat, stores events for historical queries, and displays channel activity in a React dashboard.
![dashboard](assets/home.png)
## What It Does ✨

- 📡 Reads Twitch chat through IRC or EventSub.
- 🧱 Streams messages through Kafka.
- ⚡ Stores analytics data in ClickHouse.
- 📊 Shows live and historical chat metrics in a React UI.
- 🤖 Can generate chat summaries and stream transcripts when OpenAI features are enabled.
- 🎬 Finds the moments chat went wild in past broadcasts (VOD analysis).
- ✂️ Saves the last 5, 10 or 15 minutes of a live stream as an MP4, or the last ~30 seconds with **Clip now** (Clips).
- 📡 Checks whether a streamer is live on Twitch, Kick and YouTube at once and plays the live streams (Streams).
- 🔎 Reads text from a region of a live stream's video and looks up the channels or player names it finds (OCR).
- ⚙️ Changes most settings and feature flags from the dashboard without a restart (Settings).
- 🌗 Light and dark themes (toggle in the top bar; follows the system setting until you pick one).
- 🚀 Includes Docker Compose, local Kubernetes manifests, and Terraform notes for deployment practice.

## Stack 🛠️

- Backend: FastAPI, Pydantic, async Python
- Frontend: React, TypeScript, Vite
- Streaming: Kafka
- Storage: ClickHouse
- Monitoring: Prometheus and Grafana
- Deployment practice: Docker Compose, Kubernetes, Terraform on GCP

## Quick Start 🚦

```bash
cp .env.example .env
docker compose up --build
```

Then open:

- Dashboard: http://localhost:5173
- API docs: http://localhost:8000/docs
- Kafka Console: http://localhost:8080
- Grafana: http://localhost:3000

Set `TWITCH_CHANNELS` in `.env` to start ingesting live chat. The default IRC mode can read public chat without Twitch credentials.

## VOD Analysis 🎬

Open the **VODs** tab and paste a Twitch VOD URL or video id. The backend downloads the VOD's chat replay from Twitch and sends it through the same Kafka topic and ClickHouse consumer as live chat, stored with `source='vod'` so live dashboard numbers stay untouched. Then it finds chat-activity peaks. The view shows the embedded Twitch player, an activity bar with the peaks marked (click one to jump to it), and a peak list. **Label peaks with AI** adds short titles when `OPENAI_API_KEY` is set. Without a key you still get keyword labels like `LUL · xdd · 9.8 msg/s`.

The Twitch player embed only loads on `localhost` or an HTTPS domain. Open the dashboard at `http://localhost:5173`, not `127.0.0.1` or a LAN IP. Chat replay comes from Twitch's undocumented web GQL API. If Twitch changes it, update `TWITCH_GQL_CLIENT_ID` / `TWITCH_GQL_COMMENTS_QUERY_HASH` in `.env`.

![VOD analysis](docs/screenshots/vod-view-dark-1440.png)

## Clips ✂️

Open the **Clips** tab, enter a channel that is live right now (name or `twitch.tv/<channel>` URL), pick 5, 10 or 15 minutes and press **Save clip**. The backend looks up the VOD Twitch is recording for that stream, resolves its HLS playlist with streamlink, keeps only the segments covering the requested tail, and has ffmpeg copy them into an MP4 without re-encoding. The clip then shows up in the list with a **Download** button. Clips are plain files under `CLIP_OUTPUT_DIR` (a Docker volume in Compose) and are listed again after a restart until you delete them.

This only works while the channel is live and has "Store past broadcasts" enabled, and it needs `ffmpeg` on the backend host (the Docker image includes it; streamlink is a Python dependency). The platform selector exists so other platforms can be added later; only Twitch is wired up today.

**Clip now** skips the VOD and saves what the live playlist lists at that moment, about 30 seconds on Twitch. It also works for channels that have past broadcasts turned off.

## Streams 📡

Open the **Streams** tab and enter an account name. The backend checks Twitch, Kick and YouTube at the same time, without any API keys: Twitch through the same web GQL API as chat replay, Kick through its public channel JSON, and YouTube by reading the channel's `/live` page. Each platform gets a card: live channels embed the player (muted), offline ones show the channel avatar and a link, and unknown names say so. If the streamer uses a different handle somewhere, press **Edit** on that card to set it for that platform only. The status refreshes every minute while the tab is open. Kick sits behind Cloudflare and may refuse server-side requests from some hosts; that shows as "Kick could not be checked" with a Retry button rather than breaking the other two.

## OCR 🔎

Open the **OCR** tab. It has two modes, both for live Twitch channels:

- **Watches** read one region of the video every few seconds. Grab a frame, drag a rectangle over the text, test the read and start the watch. Text is saved only when it is read confidently, stays the same for two samples and differs from the last saved text. With `OPENAI_API_KEY` set, an agent then checks whether the channels named in the text are live on Twitch, Kick or YouTube. Without a key the text is still saved.
- **Feed capture** reads a region every second for a set number of minutes and logs every sample. It is meant for scrolling text such as a kill feed. Names that show up more than once are looked up on the streaming platforms, and the capture can clip accounts it finds live in the same game.

Text is read locally with RapidOCR. Watches and captures need `ffmpeg` on the backend host, and the `ocr-worker` process stores readings in ClickHouse.

## Settings ⚙️

The gear in the top bar opens the Settings page. Server settings saved there go to a JSON overrides file that takes precedence over `.env`, and most apply without a restart. Kafka and ClickHouse connection settings and `API_AUTH_TOKEN` can only be set in `.env`. If `API_AUTH_TOKEN` is set, enter it on the Settings page once so the dashboard can call the protected endpoints.

## Useful Commands 🧪

```bash
cd backend && PYTHONPATH=. pytest
cd frontend && npm run build
docker compose config --quiet
```

Script-based startup is also available:

```bash
.venv/bin/python scripts/start.py all
```

## Project Map 🗺️

- `backend/app/api/routes`: the HTTP API, one module per feature
- `backend/app/ingestion`: Twitch IRC/EventSub clients, VOD chat replay, HLS and streamlink/ffmpeg helpers, live-status lookups
- `backend/app/services`: feature logic (summaries, VOD analysis, clips, stream status, OCR)
- `backend/app/storage`: Kafka producers, the ClickHouse repository, the realtime hub
- `backend/app/workers`: standalone Kafka consumers and the audio capture worker
- `backend/tests`: backend regression tests
- `frontend/src`: React app shell, one folder per view under `features/`, shared components, hooks, API client, and types
- `sql`: ClickHouse schema
- `monitoring`: Prometheus and Grafana configuration
- `k8s/local`: local Kubernetes practice manifests
- `infra/gcp/terraform`: GCP Terraform experiment
- `docs`: architecture, deployment, troubleshooting, and feature notes

## Docs 📚

- [Architecture notes](docs/architecture-notes.md)
- [Project flow](docs/project-flow.md)
- [AWS deployment](docs/aws-deployment.md)
- [GCP Terraform deployment](docs/gcp-terraform-deployment.md)
- [GCP Terraform walkthrough](docs/gcp-terraform-walkthrough.md)
- [Kubernetes roadmap](docs/kubernetes-roadmap.md) and [local manifests](k8s/local/README.md)
- [LLM summary flow](docs/llm-summary-flow.md)
- [Change log](docs/change-log.md)
- [Troubleshooting log](docs/troubleshooting-log.md)
