CREATE DATABASE IF NOT EXISTS twitch_analyze;

CREATE TABLE IF NOT EXISTS twitch_analyze.channels
(
    channel_id String,
    channel_login LowCardinality(String),
    channel_display_name String,
    tracked_at DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(tracked_at)
ORDER BY channel_id;

CREATE TABLE IF NOT EXISTS twitch_analyze.stream_sessions
(
    session_id String,
    channel_id String,
    channel_login LowCardinality(String),
    session_date Date,
    stream_started_at Nullable(DateTime64(3, 'UTC')),
    stream_ended_at Nullable(DateTime64(3, 'UTC')),
    created_at DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(created_at)
PARTITION BY toYYYYMM(session_date)
ORDER BY (channel_id, session_id);

CREATE TABLE IF NOT EXISTS twitch_analyze.chat_messages
(
    message_id String,
    eventsub_message_id String,
    channel_id String,
    channel_login LowCardinality(String),
    channel_display_name String,
    session_id String,
    session_date Date,
    chatter_user_id String,
    chatter_login LowCardinality(String),
    chatter_display_name String,
    message_text String,
    message_fragments String,
    badges String,
    emotes String,
    mentions String,
    reply String,
    raw_event String,
    event_ts DateTime64(3, 'UTC'),
    received_at DateTime64(3, 'UTC'),
    -- 'live' for realtime ingest, 'vod' for replayed VOD chat.
    source LowCardinality(String) DEFAULT 'live',
    inserted_at DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(inserted_at)
PARTITION BY toYYYYMM(event_ts)
ORDER BY (channel_id, session_id, event_ts, message_id)
-- TTLs only apply to fresh volumes (this script runs on first init);
-- existing deployments need ALTER TABLE ... MODIFY TTL (ensure_vod_schema does this).
-- TTL is keyed on received_at, not event_ts: VOD replays carry the original air
-- time in event_ts and would otherwise be deleted immediately for old VODs.
TTL toDateTime(received_at) + INTERVAL 180 DAY DELETE;

CREATE TABLE IF NOT EXISTS twitch_analyze.chat_summaries
(
    summary_id String,
    channel_id String,
    channel_login LowCardinality(String),
    session_id String,
    window_start DateTime64(3, 'UTC'),
    window_size LowCardinality(String),
    summary_text String,
    model String,
    source_stats String,
    created_at DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(created_at)
PARTITION BY toYYYYMM(window_start)
ORDER BY (channel_id, session_id, window_size, window_start, summary_id);

CREATE TABLE IF NOT EXISTS twitch_analyze.stream_transcript_segments
(
    segment_id String,
    channel_login LowCardinality(String),
    session_id String,
    segment_started_at DateTime64(3, 'UTC'),
    segment_ended_at DateTime64(3, 'UTC'),
    audio_path String,
    transcript_text String,
    model LowCardinality(String),
    status LowCardinality(String),
    error String,
    created_at DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(created_at)
PARTITION BY toYYYYMM(segment_started_at)
ORDER BY (channel_login, session_id, segment_started_at, segment_id)
-- TTL applies to fresh volumes only; see note on chat_messages above.
TTL toDateTime(segment_started_at) + INTERVAL 180 DAY DELETE;

-- Stream OCR readings. Each reading is written twice (pending, then with the lookup
-- agent's outcome); the newer updated_at wins. region and live_checks are JSON.
CREATE TABLE IF NOT EXISTS twitch_analyze.stream_ocr_readings
(
    reading_id String,
    watch_id String,
    platform LowCardinality(String),
    channel_login LowCardinality(String),
    session_id String,
    captured_at DateTime64(3, 'UTC'),
    text String,
    confidence Float32,
    region String,
    agent_status LowCardinality(String),
    agent_summary String,
    live_checks String,
    model LowCardinality(String) DEFAULT '',
    error String,
    updated_at DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(updated_at)
PARTITION BY toYYYYMM(captured_at)
ORDER BY (channel_login, watch_id, captured_at, reading_id);

-- One row per analyzed VOD; peaks is a JSON array of VodPeak objects.
CREATE TABLE IF NOT EXISTS twitch_analyze.vod_analyses
(
    video_id String,
    channel_id String,
    channel_login LowCardinality(String),
    channel_display_name String,
    title String,
    video_created_at DateTime64(3, 'UTC'),
    duration_seconds UInt32,
    bucket_seconds UInt16,
    message_count UInt32,
    unique_chatter_count UInt32,
    status LowCardinality(String),
    error String,
    peaks String,
    label_model LowCardinality(String) DEFAULT '',
    analyzed_at DateTime64(3, 'UTC'),
    updated_at DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(updated_at)
ORDER BY video_id;
