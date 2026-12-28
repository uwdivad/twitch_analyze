// Mirrors the backend Pydantic models (backend/app/models, backend/app/api). Keep the
// field names and shapes in step with them.

// --- Live dashboard: chat, analytics, summaries, transcription ---

export type ChannelInfo = {
  channel_id: string;
  channel_login: string;
  channel_display_name: string;
  status: string;
  detail?: string | null;
};

export type ChatMessage = {
  message_id: string;
  channel_login: string;
  channel_display_name: string;
  session_id: string;
  chatter_login: string;
  chatter_display_name: string;
  message_text: string;
  badges: Array<Record<string, unknown>>;
  emotes: Array<Record<string, unknown>>;
  event_ts: string;
  received_at: string;
};

export type VolumePoint = {
  bucket: string;
  message_count: number;
  unique_chatter_count: number;
};

export type MessageTotal = {
  count: number;
};

export type ChannelVolumeSeries = Record<string, VolumePoint[]>;

export type TopItem = {
  value: string;
  count: number;
};

export type SummarySourceStats = {
  message_count: number;
  unique_chatter_count: number;
  top_chatters: TopItem[];
  top_emotes: TopItem[];
  spike_windows: Array<{
    bucket: string;
    message_count: number;
    unique_chatter_count: number;
  }>;
  sampled_message_count: number;
};

export type ChatSummary = {
  summary_id: string;
  channel_login: string;
  session_id: string;
  window_start: string;
  window_end: string;
  window_size: string;
  summary_text: string;
  model: string;
  source_stats: SummarySourceStats;
  created_at: string;
};

export type TranscriptionJob = {
  job_id: string;
  channel_login: string;
  duration_seconds: number;
  status: string;
  started_at: string;
  ends_at: string;
  detail: string;
};

// --- App shell ---

export type AppView = 'live' | 'vods' | 'clips' | 'streams' | 'ocr' | 'settings';

export type FeatureFlags = {
  twitch_ingestion: boolean;
  summaries: boolean;
  transcription: boolean;
  vod_analysis: boolean;
  vod_labels: boolean;
  audio_capture: boolean;
  ocr: boolean;
  stream_status: boolean;
};

// --- Settings page ---

export type SettingKind = 'string' | 'secret' | 'int' | 'float' | 'bool' | 'select' | 'list';

// When a saved change takes effect (see backend app/core/runtime_settings.py).
export type SettingApply = 'live' | 'ingestion' | 'restart' | 'worker';

export type SettingValue = string | number | boolean | null;

export type SettingField = {
  key: string;
  env_var: string;
  group: string;
  label: string;
  description: string;
  kind: SettingKind;
  apply: SettingApply;
  options: string[];
  minimum: number | null;
  maximum: number | null;
  secret: boolean;
  value: SettingValue;
  default: SettingValue;
  env_value: SettingValue;
  is_set: boolean;
  overridden: boolean;
  pending_restart: boolean;
};

export type SettingGroup = {
  id: string;
  label: string;
  description: string;
};

export type SettingsResponse = {
  groups: SettingGroup[];
  settings: SettingField[];
  features: FeatureFlags;
  overrides_file: string;
  changed: string[];
  ingestion_restarted: boolean;
};

// --- Streams view ---

export type StreamPlatform = 'twitch' | 'kick' | 'youtube';

export type StreamState = 'live' | 'offline' | 'not_found' | 'error';

// Mirrors backend app/models/streams.py PlatformStatus.
export type PlatformStatus = {
  platform: StreamPlatform;
  handle: string;
  state: StreamState;
  display_name: string;
  channel_url: string;
  avatar_url: string;
  title: string;
  category: string;
  viewer_count: number | null;
  started_at: string | null;
  thumbnail_url: string;
  video_id: string;
  channel_id: string;
  detail: string;
  checked_at: string;
};

export type StreamStatusResponse = {
  name: string;
  checked_at: string;
  platforms: PlatformStatus[];
};

// --- Clips ---

export type ClipPlatform = 'twitch';

// 'vod': the last N minutes of the VOD being recorded. 'live': the whole buffer of the live playlist.
export type ClipMode = 'vod' | 'live';

export type ClipJobStatus = 'queued' | 'resolving' | 'downloading' | 'completed' | 'failed';

export type ClipJob = {
  job_id: string;
  platform: ClipPlatform | string;
  channel_login: string;
  channel_display_name: string;
  mode: ClipMode;
  requested_seconds: number;
  status: ClipJobStatus;
  started_at: string;
  updated_at: string;
  video_id: string;
  video_title: string;
  video_created_at: string | null;
  clip_start_seconds: number;
  clip_end_seconds: number;
  clip_duration_seconds: number;
  clip_ended_at: string | null;
  downloaded_seconds: number;
  file_name: string;
  file_size_bytes: number;
  // Why the clip was made when nobody clicked for it.
  origin: string;
  detail: string;
  error: string;
};

// --- OCR ---

// Stream OCR watches (see backend app/models/ocr.py).

// A rectangle as fractions (0..1) of the video frame, origin top-left.
export type OcrRegion = { x: number; y: number; w: number; h: number };

export type OcrWatchStatus = 'starting' | 'watching' | 'offline' | 'error' | 'paused';

export type OcrWatch = {
  watch_id: string;
  platform: string;
  channel_login: string;
  region: OcrRegion;
  interval_seconds: number;
  hint: string;
  enabled: boolean;
  created_at: string;
};

export type OcrWatchState = {
  watch: OcrWatch;
  status: OcrWatchStatus;
  detail: string;
  error: string;
  last_text: string;
  last_confidence: number;
  last_sample_at: string | null;
  reading_count: number;
};

export type LiveStatus = {
  platform: string;
  handle: string;
  display_name: string;
  found: boolean;
  is_live: boolean;
  title: string;
  category: string;
  viewers: number | null;
  url: string;
  error: string;
};

export type OcrAgentStatus = 'pending' | 'completed' | 'skipped' | 'failed';

export type OcrReading = {
  reading_id: string;
  watch_id: string;
  platform: string;
  channel_login: string;
  session_id: string;
  captured_at: string;
  text: string;
  confidence: number;
  region: OcrRegion;
  agent_status: OcrAgentStatus;
  agent_summary: string;
  live_checks: LiveStatus[];
  model: string;
  error: string;
  updated_at: string;
};

export type OcrPreview = { text: string; confidence: number; lines: string[] };

// OCR feed captures (see backend app/models/ocr_capture.py).

export type OcrCaptureStatus = 'starting' | 'waiting' | 'reading' | 'completed' | 'stopped' | 'failed';
export type OcrLiveSearchMode = 'same_line' | 'all' | 'off';

// Only read while a match is on: a long number (the match ID) shows in `region`.
export type OcrMatchGate = {
  region: OcrRegion;
  min_digits: number;
  interval_seconds: number;
  misses: number;
};

export type OcrAccountMatch = {
  platform: string;
  how: 'exact' | 'search';
  status: LiveStatus;
  // Auto clip: the clip job started for this account ('' when none), and why or why not.
  clip_job_id: string;
  clip_note: string;
};

export type OcrNameLookup = {
  name: string;
  order: string;
  line: string;
  at: string;
  source: 'live' | 'search';
  accounts: OcrAccountMatch[];
};

export type OcrCapture = {
  capture_id: string;
  platform: string;
  channel_login: string;
  region: OcrRegion;
  minutes: number;
  interval_seconds: number;
  gate: OcrMatchGate | null;
  streamer_name: string;
  live_search: OcrLiveSearchMode;
  live_min_samples: number;
  hint: string;
  auto_clip: boolean;
  clips_started: number;
  category: string;
  status: OcrCaptureStatus;
  detail: string;
  error: string;
  started_at: string;
  updated_at: string;
  finished_at: string | null;
  sample_count: number;
  skipped_frames: number;
  gate_checks: number;
  match_id: string;
  names_looked_up: number;
  live_found: number;
  lookups: OcrNameLookup[];
  search_running: boolean;
  agent_status: '' | OcrAgentStatus;
  agent_summary: string;
  agent_checks: LiveStatus[];
  agent_model: string;
  agent_error: string;
};

export type OcrCaptureLogEntry = {
  kind: 'sample' | 'note';
  at: string;
  text: string;
  n: number;
  ocr_seconds: number;
  confidence: number;
  lines: string[];
  match: string;
};

export type OcrCaptureDetail = { capture: OcrCapture; log: OcrCaptureLogEntry[] };

// The frame the capture scanned last, with the text read in it (the live view).
export type OcrCaptureFrame = {
  seq: number;
  at: string;
  // Dropped without OCR because no match was on screen.
  skipped: boolean;
  n: number;
  confidence: number;
  lines: string[];
  match: string;
  // data:image/jpeg;base64,...
  image: string;
};

export type OcrCaptureLine = { text: string; first_seen: string; samples: number };

export type OcrCaptureName = {
  name: string;
  tag: string;
  samples: number;
  tagged: number;
  first_seen: string;
  kind: 'on screen' | 'feed';
  game_word: boolean;
  spellings: string[];
};

export type OcrSameLineName = {
  name: string;
  samples: number;
  first_seen: string;
  order: string;
  line: string;
  kind: 'on screen' | 'feed';
  game_word: boolean;
};

export type OcrCaptureAnalysis = {
  sample_count: number;
  computed_at: string;
  streamer_spellings: string[];
  lines: OcrCaptureLine[];
  names: OcrCaptureName[];
  same_line: OcrSameLineName[];
};

export type OcrCapturePreview = { region: OcrPreview; gate_checked: boolean; match_id: string };

// --- VOD analysis ---

export type VodJobStatus = 'queued' | 'fetching' | 'ingesting' | 'analyzing' | 'completed' | 'failed';

export type VodAnalysisJob = {
  video_id: string;
  status: VodJobStatus;
  started_at: string;
  updated_at: string;
  pages_fetched: number;
  fetched_comments: number;
  stored_comments: number;
  duration_seconds: number;
  last_offset_seconds: number;
  detail: string;
  error: string;
};

export type VodPeak = {
  peak_id: number;
  start_seconds: number;
  end_seconds: number;
  peak_seconds: number;
  message_count: number;
  peak_bucket_count: number;
  messages_per_second: number;
  score: number;
  baseline: number;
  top_emotes: TopItem[];
  top_tokens: TopItem[];
  sample_messages: string[];
  label: string;
  title: string;
};

export type VodAnalysis = {
  video_id: string;
  channel_id: string;
  channel_login: string;
  channel_display_name: string;
  title: string;
  video_created_at: string;
  duration_seconds: number;
  bucket_seconds: number;
  message_count: number;
  unique_chatter_count: number;
  status: string;
  error: string;
  peaks: VodPeak[];
  label_model: string;
  analyzed_at: string;
  updated_at: string;
};

export type VodAnalysisResponse = {
  job: VodAnalysisJob | null;
  analysis: VodAnalysis | null;
};

export type VodActivityBucket = {
  index: number;
  offset_seconds: number;
  message_count: number;
  unique_chatter_count: number;
};

export type VodActivity = {
  video_id: string;
  bucket_seconds: number;
  duration_seconds: number;
  buckets: VodActivityBucket[];
};

// --- Live feed stream (SSE) ---

export type SocketState = 'connecting' | 'live' | 'offline';

export type LiveEnvelope =
  | {
      type: 'chat_message';
      payload: ChatMessage;
    }
  | {
      type: string;
      payload: unknown;
    };
