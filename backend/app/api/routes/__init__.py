"""Every HTTP route of the API, one module per feature.

``router`` is the combined router that ``app.main`` mounts. The names below are
re-exported so callers can keep using ``from app.api import routes`` and
``routes.<name>`` without knowing which module a route lives in.

``get_settings`` is re-exported on purpose: route code that calls it directly goes
through ``deps.current_settings()``, which reads it from this package, so tests can
replace ``app.api.routes.get_settings`` in one place.
"""

from fastapi import APIRouter

from app.api.routes import (
    analytics,
    chat_summaries,
    clip_jobs,
    live_stream,
    messages,
    ocr_feed_capture,
    ocr_watch,
    streams,
    system,
    transcription,
    vods,
)
from app.api.routes.analytics import message_total, top_chatters, top_emotes, volume, volume_by_channel
from app.api.routes.clip_jobs import MAX_FAILED_CLIP_JOBS, clip, clips, create_clip, delete_clip, download_clip
from app.api.routes.deps import (
    MAX_FINISHED_TRANSCRIPTION_JOBS,
    _OCR_FEATURE,
    _prune_finished_jobs,
    current_settings,
    get_channel_reference_parser,
    get_clickhouse,
    get_clip_service,
    get_hub,
    get_ocr_capture_manager,
    get_ocr_manager,
    get_stream_status_service,
    get_summary_service,
    get_vod_label_service,
    get_vod_reference_parser,
    get_vod_service,
    parse_channel_or_400,
    require_api_key,
    require_feature,
)
from app.api.routes.live_stream import message_stream
from app.api.routes.messages import MAX_MESSAGE_BATCH_SIZE, insert_messages, recent_messages
from app.api.routes.ocr_feed_capture import (
    create_ocr_capture,
    delete_ocr_capture,
    ocr_capture,
    ocr_capture_analysis,
    ocr_capture_frame,
    ocr_capture_log,
    ocr_capture_preview,
    ocr_captures,
    run_ocr_capture_agent,
    search_ocr_capture,
    stop_ocr_capture,
)
from app.api.routes.ocr_watch import (
    create_ocr_watch,
    delete_ocr_watch,
    ocr_preview,
    ocr_readings,
    ocr_snapshot,
    ocr_watches,
    update_ocr_watch,
)
from app.api.routes.streams import stream_status
from app.api.routes.chat_summaries import generate_summary, insert_summary, summaries, summary_context
from app.api.routes.system import channels, features, health, read_settings, update_settings
from app.api.routes.transcription import start_transcription, transcription_job
from app.api.routes.vods import (
    MAX_FINISHED_VOD_JOBS,
    MAX_VOD_ACTIVITY_BUCKETS,
    analyze_vod,
    export_vod,
    label_vod,
    vod_activity,
    vod_analyses,
    vod_analysis,
)
from app.core.config import get_settings

# Registration order is the order FastAPI matches (and lists in /docs); it is the
# order the routes had in the former single-file module.
router = APIRouter()
for _feature in (
    system,
    transcription,
    vods,
    clip_jobs,
    ocr_watch,
    ocr_feed_capture,
    streams,
    messages,
    analytics,
    chat_summaries,
    live_stream,
):
    router.include_router(_feature.router)
del _feature

__all__ = [
    "MAX_FAILED_CLIP_JOBS",
    "MAX_FINISHED_TRANSCRIPTION_JOBS",
    "MAX_FINISHED_VOD_JOBS",
    "MAX_MESSAGE_BATCH_SIZE",
    "MAX_VOD_ACTIVITY_BUCKETS",
    "_OCR_FEATURE",
    "_prune_finished_jobs",
    "analyze_vod",
    "channels",
    "clip",
    "clips",
    "create_clip",
    "create_ocr_capture",
    "create_ocr_watch",
    "current_settings",
    "delete_clip",
    "delete_ocr_capture",
    "delete_ocr_watch",
    "download_clip",
    "export_vod",
    "features",
    "generate_summary",
    "get_channel_reference_parser",
    "get_clickhouse",
    "get_clip_service",
    "get_hub",
    "get_ocr_capture_manager",
    "get_ocr_manager",
    "get_settings",
    "get_stream_status_service",
    "get_summary_service",
    "get_vod_label_service",
    "get_vod_reference_parser",
    "get_vod_service",
    "health",
    "insert_messages",
    "insert_summary",
    "label_vod",
    "message_stream",
    "message_total",
    "ocr_capture",
    "ocr_capture_analysis",
    "ocr_capture_frame",
    "ocr_capture_log",
    "ocr_capture_preview",
    "ocr_captures",
    "ocr_preview",
    "ocr_readings",
    "ocr_snapshot",
    "ocr_watches",
    "parse_channel_or_400",
    "read_settings",
    "recent_messages",
    "require_api_key",
    "require_feature",
    "router",
    "run_ocr_capture_agent",
    "search_ocr_capture",
    "stop_ocr_capture",
    "stream_status",
    "summaries",
    "summary_context",
    "top_chatters",
    "top_emotes",
    "transcription_job",
    "update_settings",
    "update_ocr_watch",
    "vod_activity",
    "vod_analyses",
    "vod_analysis",
    "volume",
    "volume_by_channel",
    "start_transcription",
]
