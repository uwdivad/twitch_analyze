"""Column lists and runtime DDL for the tables ``ClickHouseRepository`` reads and writes.

``sql/init-clickhouse.sql`` only runs on a fresh ClickHouse volume, so tables and
columns added later are also created here and applied idempotently at startup
(the ``ensure_*`` methods of the repository).

The ``*_DDL`` statements here repeat the ones in ``sql/init-clickhouse.sql`` (which
``k8s/local/clickhouse-init-configmap.yaml`` embeds). ``tests/test_schema_sync.py``
fails when the copies differ, so change them together.

Each ``*_COLUMNS`` tuple is the single source of column order for its table: inserts
pass it as ``column_names``, SELECTs join it, and the row mappers in ``clickhouse.py``
build and read tuples in the same order.
"""

# -- chat_messages ---------------------------------------------------------------

CHAT_MESSAGE_COLUMNS: tuple[str, ...] = (
    "message_id",
    "eventsub_message_id",
    "channel_id",
    "channel_login",
    "channel_display_name",
    "session_id",
    "session_date",
    "chatter_user_id",
    "chatter_login",
    "chatter_display_name",
    "message_text",
    "message_fragments",
    "badges",
    "emotes",
    "mentions",
    "reply",
    "raw_event",
    "event_ts",
    "received_at",
    "source",
)

CHAT_MESSAGES_TTL_EXPRESSION = "toDateTime(received_at) + INTERVAL 180 DAY DELETE"

# -- chat_summaries --------------------------------------------------------------

CHAT_SUMMARY_COLUMNS: tuple[str, ...] = (
    "summary_id",
    "channel_id",
    "channel_login",
    "session_id",
    "window_start",
    "window_size",
    "summary_text",
    "model",
    "source_stats",
    "created_at",
)

# -- stream_transcript_segments --------------------------------------------------

TRANSCRIPT_SEGMENT_COLUMNS: tuple[str, ...] = (
    "segment_id",
    "channel_login",
    "session_id",
    "segment_started_at",
    "segment_ended_at",
    "audio_path",
    "transcript_text",
    "model",
    "status",
    "error",
    "created_at",
)

TRANSCRIPT_SEGMENTS_DDL = """
    CREATE TABLE IF NOT EXISTS stream_transcript_segments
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
    TTL toDateTime(segment_started_at) + INTERVAL 180 DAY DELETE
"""

# -- stream_ocr_readings ---------------------------------------------------------

OCR_READING_COLUMNS: tuple[str, ...] = (
    "reading_id",
    "watch_id",
    "platform",
    "channel_login",
    "session_id",
    "captured_at",
    "text",
    "confidence",
    "region",
    "agent_status",
    "agent_summary",
    "live_checks",
    "model",
    "error",
    "updated_at",
)

OCR_READINGS_DDL = """
    CREATE TABLE IF NOT EXISTS stream_ocr_readings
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
    ORDER BY (channel_login, watch_id, captured_at, reading_id)
"""

# -- vod_analyses ----------------------------------------------------------------

VOD_ANALYSIS_COLUMNS: tuple[str, ...] = (
    "video_id",
    "channel_id",
    "channel_login",
    "channel_display_name",
    "title",
    "video_created_at",
    "duration_seconds",
    "bucket_seconds",
    "message_count",
    "unique_chatter_count",
    "status",
    "error",
    "peaks",
    "label_model",
    "analyzed_at",
    "updated_at",
)

VOD_ANALYSES_DDL = """
    CREATE TABLE IF NOT EXISTS vod_analyses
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
    ORDER BY video_id
"""
