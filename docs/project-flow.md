# Project Flow Diagram

## End-to-End Architecture

```mermaid
flowchart LR
    twitch[Twitch IRC WebSocket<br/>or EventSub WebSocket]
    ingest[FastAPI Ingest Service]
    kafka[(Kafka<br/>twitch.chat.messages)]
    consumer[ClickHouse Consumer<br/>Batch Writer]
    clickhouse[(ClickHouse)]
    caddy[Caddy Reverse Proxy<br/>AWS/production Compose]
    api[FastAPI Query API]
    realtime[FastAPI Realtime SSE]
    react[React Dashboard]
    llm[OpenAI<br/>on-demand summaries]
    console[Redpanda Console]
    prometheus[Prometheus]
    grafana[Grafana]

    twitch -->|chat messages/events| ingest
    ingest -->|normalized message JSON<br/>key: channel_id:session_id| kafka
    ingest -->|live message/status events| realtime

    kafka -->|batched consume| consumer
    consumer -->|batched inserts| clickhouse
    console -.->|inspect topics/messages<br/>offsets + consumer groups| kafka

    api -.->|bounded chat context<br/>when the user asks| llm
    llm -.->|Markdown summary<br/>saved to chat_summaries| api

    clickhouse -->|historical queries| api
    caddy -->|/api + /health| api
    caddy -->|/api/messages/stream| realtime
    caddy -->|static app| react
    api -->|REST responses| react
    realtime -->|live messages + status events| react

    api -.->|/metrics| prometheus
    consumer -.->|/metrics| prometheus
    kafka -.->|exporter metrics| prometheus
    prometheus --> grafana
```

## Ingestion And Persistence Flow

```mermaid
sequenceDiagram
    participant Twitch as Twitch IRC/EventSub
    participant Ingest as FastAPI Ingest Service
    participant Kafka as Kafka Topic
    participant Consumer as ClickHouse Consumer
    participant CH as ClickHouse

    Twitch->>Ingest: IRC PRIVMSG or channel.chat.message event
    Ingest->>Ingest: normalize message
    Ingest->>Ingest: attach channel/session metadata
    Ingest->>Kafka: publish message
    Kafka-->>Consumer: consume in batches
    Consumer->>CH: batch insert chat_messages
    Consumer->>Kafka: commit offsets after successful insert
```

## Realtime Frontend Flow

```mermaid
sequenceDiagram
    participant Twitch as Twitch IRC/EventSub
    participant Ingest as FastAPI Ingest Service
    participant SSE as FastAPI SSE Stream
    participant UI as React Dashboard
    participant API as FastAPI Query API
    participant CH as ClickHouse

    UI->>SSE: open EventSource connection
    UI->>API: fetch current channel/session state
    API->>CH: query recent/historical data
    CH-->>API: analytics results
    API-->>UI: initial dashboard data

    Twitch->>Ingest: new chat message
    Ingest->>SSE: broadcast live message
    SSE-->>UI: queue live message
    UI->>UI: flush queued messages at selected display cadence
    UI->>API: periodically refresh analytics at selected display cadence
    API->>CH: query recent messages and aggregates
    API-->>UI: update feed, charts, and counters
```

## ClickHouse Data Shape

```mermaid
erDiagram
    CHANNELS ||--o{ STREAM_SESSIONS : has
    STREAM_SESSIONS ||--o{ CHAT_MESSAGES : contains
    STREAM_SESSIONS ||--o{ CHAT_INTERVAL_STATS : aggregates
    STREAM_SESSIONS ||--o{ CHAT_SUMMARIES : summarizes
    VOD_ANALYSES ||--o{ CHAT_MESSAGES : "reads session vod:video_id"

    CHANNELS {
        string channel_id
        string channel_login
        string channel_display_name
        datetime tracked_at
    }

    STREAM_SESSIONS {
        string session_id
        string channel_id
        date session_date
        datetime stream_started_at
        datetime stream_ended_at
    }

    CHAT_MESSAGES {
        string message_id
        string channel_id
        string session_id
        string chatter_user_id
        string chatter_login
        string message_text
        json message_fragments
        json badges
        json raw_event
        datetime event_ts
        datetime received_at
        string source "live | vod"
    }

    VOD_ANALYSES {
        string video_id
        string channel_id
        string channel_login
        string title
        datetime video_created_at
        int duration_seconds
        int bucket_seconds
        int message_count
        int unique_chatter_count
        string status
        json peaks
        string label_model
        datetime analyzed_at
        datetime updated_at
    }

    CHAT_INTERVAL_STATS {
        string channel_id
        string session_id
        datetime window_start
        string window_size
        int message_count
        int unique_chatter_count
        json top_chatters
        json top_emotes
        json top_terms
    }

    CHAT_SUMMARIES {
        string summary_id
        string channel_id
        string session_id
        datetime window_start
        string window_size
        string summary_text
        string model
        datetime created_at
    }
```

Current implementation writes `chat_messages`, `chat_summaries`, `vod_analyses`, `stream_transcript_segments` and `stream_ocr_readings` (the last two are not drawn above; their columns are in `backend/app/storage/clickhouse_schema.py`). `channels` and `stream_sessions` exist as empty tables and `chat_interval_stats` is not created yet; the three describe the intended model for later persistence and rollup work. `chat_messages.source` is `live` for ingested chat and `vod` for imported chat replay. Live dashboard queries filter `source='live'`. VOD rows use `session_id = vod:<video_id>` and keep the original air time in `event_ts`.

## VOD Analysis Flow

```mermaid
sequenceDiagram
    participant UI as VodView (React)
    participant API as FastAPI /api/vods
    participant Svc as VodAnalysisService
    participant GQL as Twitch web GQL
    participant Kafka as Kafka twitch.chat.messages
    participant Consumer as ClickHouse Consumer
    participant CH as ClickHouse

    UI->>API: POST /api/vods/analyze {video}
    API-->>UI: 202 job (or stored completed analysis)
    API->>Svc: background task
    Svc->>GQL: video metadata + comment pages (cursor)
    GQL-->>Svc: replay comments
    Svc->>Svc: normalize (source=vod, session_id=vod:id, event_ts=air time)
    Svc->>Kafka: publish, then flush()
    Kafka-->>Consumer: consume in batches
    Consumer->>CH: insert chat_messages
    Svc->>CH: poll uniqExact(message_id) until caught up
    Svc->>CH: bucket activity, peak context
    Svc->>Svc: detect peaks + heuristic labels
    Svc->>CH: upsert vod_analyses
    loop until completed/failed
        UI->>API: GET /api/vods/{id}
    end
    UI->>API: GET /api/vods/{id}/activity
    UI->>UI: Twitch embed + activity bar + peak list
    UI->>API: POST /api/vods/{id}/label (optional, OpenAI titles)
```

## Stream OCR Watch Flow

```mermaid
sequenceDiagram
    participant UI as OcrView (React)
    participant API as FastAPI /api/ocr
    participant Loop as OcrWatchManager loop
    participant Tools as streamlink + ffmpeg
    participant OCR as RapidOCR (local)
    participant Agent as LiveLookupAgent (OpenAI)
    participant Sites as Twitch / Kick / YouTube
    participant Kafka as Kafka twitch.stream.ocr
    participant Consumer as OCR Consumer
    participant CH as ClickHouse

    UI->>API: POST /api/ocr/snapshot {channel}
    API-->>UI: full-frame JPEG (draw the region)
    UI->>API: POST /api/ocr/watches {channel, region, interval, hint}
    API->>Loop: start watch task
    loop every interval_seconds
        Loop->>Tools: resolve live URL (cached), grab 1 cropped frame
        Tools-->>Loop: PNG
        Loop->>OCR: read text
        Loop->>Loop: debounce (stable N samples, changed, confident)
    end
    Loop->>Kafka: OcrReading (agent_status=pending)
    Loop->>Agent: text + hint
    Agent->>Sites: check_live / search_channels (tool calls)
    Sites-->>Agent: LiveStatus results
    Loop->>Kafka: same reading_id with outcome (newer updated_at)
    Kafka-->>Consumer: consume in batches
    Consumer->>CH: insert stream_ocr_readings (ReplacingMergeTree keeps newest)
    loop while a watch is enabled
        UI->>API: GET /api/ocr/watches, /api/ocr/readings
        API->>CH: stored readings (merged with the in-memory recent buffer)
    end
```

## OCR Feed Capture Flow

```mermaid
sequenceDiagram
    participant UI as OcrCaptureForm / OcrCapturePanel
    participant API as FastAPI /api/ocr/captures
    participant Loop as OcrCaptureManager task
    participant FF as ffmpeg (one long-lived process)
    participant OCR as RapidOCR (local)
    participant Sites as Twitch / Kick / YouTube
    participant Files as captures/<id>.jsonl + .json
    participant Kafka as Kafka twitch.stream.ocr
    participant Clips as Live-buffer clip

    UI->>API: POST /api/ocr/captures {channel, region, gate, minutes}
    API->>Loop: start capture task (202)
    loop every interval_seconds until the deadline
        FF-->>Loop: PNG of region + match-number area
        opt match gate on
            Loop->>OCR: read the match number (every gate interval)
            Note over Loop: no number for 3 checks = paused, frames skipped
        end
        Loop->>OCR: read the region
        Loop->>Files: append the sample
        Loop->>Loop: NameTracker: name seen in 2 samples?
    end
    Loop->>Sites: check exact handle, then search (once per name and platform)
    Loop->>Files: save the lookup on the capture
    Loop->>Kafka: one OcrReading per lookup (watch_id = capture id)
    opt auto_clip and live on Twitch in the same category
        Loop->>Clips: start_live_clip
    end
    loop while the capture runs
        UI->>API: GET /api/ocr/captures/{id}, /frame
    end
    UI->>API: GET /analysis, POST /search, POST /agent (on demand)
```

## Clip Flow

```mermaid
sequenceDiagram
    participant UI as ClipsView (React)
    participant API as FastAPI /api/clips
    participant Svc as ClipService
    participant GQL as Twitch web GQL
    participant SL as streamlink
    participant CDN as HLS playlist
    participant FF as ffmpeg
    participant Disk as CLIP_OUTPUT_DIR

    UI->>API: POST /api/clips {channel, mode, duration_minutes}
    API-->>UI: 202 job
    API->>Svc: background task
    alt mode = vod (Save clip)
        Svc->>GQL: live stream + newest ARCHIVE video
        Svc->>SL: --stream-url for the VOD
        Svc->>CDN: fetch playlist, keep the tail segments
    else mode = live (Clip now)
        Svc->>SL: --stream-url for the live channel
        Svc->>CDN: fetch playlist, keep every listed segment (~30 s)
    end
    Svc->>Disk: write <job_id>.m3u8
    Svc->>FF: -c copy with -progress
    FF->>Disk: <job_id>.part, renamed to <job_id>.mp4
    Svc->>Disk: <job_id>.json sidecar
    loop while a job is active
        UI->>API: GET /api/clips
    end
    UI->>API: GET /api/clips/{id}/download
```

Clips never touch Kafka or ClickHouse: they are files, not chat data.

## Stream Status Flow

```mermaid
sequenceDiagram
    participant UI as StreamsView (React)
    participant API as FastAPI /api/streams/status
    participant Svc as StreamStatusService
    participant T as Twitch web GQL
    participant K as kick.com/api/v2/channels
    participant Y as youtube.com/@handle/live

    UI->>API: GET ?name=...&twitch=&kick=&youtube=
    API->>Svc: lookup(name, overrides)
    par one check per platform, each behind a TTL cache
        Svc->>T: user.stream
    and
        Svc->>K: channel JSON
    and
        Svc->>Y: /live page
    end
    Svc-->>API: three PlatformStatus entries (live, offline, not_found or error)
    API-->>UI: StreamStatusResponse
    UI->>UI: one card per platform, live players embedded muted
    loop every 60 s while the tab is visible
        UI->>API: GET /api/streams/status
    end
```

## Flow Notes

- Kafka is required in the main ingestion path so the project exercises durable streamed-data handling from the beginning.
- ClickHouse is the analytical store for append-only chat events, rollups, and summaries.
- Realtime browser connections are optional. Ingestion and persistence continue even if no React dashboard is open.
- The React dashboard can show all channels together or filter to one channel. It batches live display updates, supports configurable display cadence, and can hide the live feed to reduce browser load.
- Docker Compose persists local ClickHouse data in the `clickhouse-data` named volume.
- Redpanda Console is available at `http://localhost:8080` for Kafka topic, message, offset, and consumer-group inspection.
- The minimal-cost AWS deployment keeps Compose, adds Caddy as the public reverse proxy, and keeps admin/data services private on the host.
- Relational storage is deferred and can later own transactional app metadata without replacing Kafka or ClickHouse.
- Prometheus scrapes backend, worker, and Kafka exporter metrics. Grafana provides the operational dashboard.
