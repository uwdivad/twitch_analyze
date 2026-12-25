import type {
  OcrCapture,
  OcrCaptureAnalysis,
  OcrCaptureDetail,
  OcrCaptureFrame,
  OcrCapturePreview,
  OcrLiveSearchMode,
  OcrMatchGate,
  OcrPreview,
  OcrReading,
  OcrRegion,
  OcrWatchState
} from '../types';
import { API_BASE, getJson, postJson, readApiKey, readError, RequestTimeoutError } from './client';

// Snapshot/preview resolve the stream with streamlink and run ffmpeg on the backend,
// which takes far longer than an ordinary API call.
const SAMPLE_TIMEOUT_MS = 100_000;

function watchPath(watchId: string): string {
  return `/api/ocr/watches/${encodeURIComponent(watchId)}`;
}

async function request(path: string, init: RequestInit, timeoutMs = 15_000): Promise<Response> {
  const headers = new Headers(init.headers);
  const apiKey = readApiKey();
  if (apiKey) {
    headers.set('X-API-Key', apiKey);
  }
  try {
    const response = await fetch(`${API_BASE}${path}`, { ...init, headers, signal: AbortSignal.timeout(timeoutMs) });
    if (!response.ok) {
      throw await readError(response);
    }
    return response;
  } catch (err) {
    if (err instanceof DOMException && (err.name === 'TimeoutError' || err.name === 'AbortError')) {
      throw new RequestTimeoutError();
    }
    throw err;
  }
}

// Full-frame JPEG of the live stream, for drawing the watch region.
export async function grabSnapshot(channel: string): Promise<Blob> {
  const response = await request(
    '/api/ocr/snapshot',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ channel, platform: 'twitch' })
    },
    SAMPLE_TIMEOUT_MS
  );
  return response.blob();
}

export async function previewRegion(channel: string, region: OcrRegion): Promise<OcrPreview> {
  return postJson<OcrPreview>('/api/ocr/preview', { channel, platform: 'twitch', region }, SAMPLE_TIMEOUT_MS);
}

export async function loadWatches(): Promise<OcrWatchState[]> {
  return getJson<OcrWatchState[]>('/api/ocr/watches');
}

export type NewWatch = { channel: string; region: OcrRegion; intervalSeconds: number; hint: string };

export async function createWatch(watch: NewWatch): Promise<OcrWatchState> {
  return postJson<OcrWatchState>('/api/ocr/watches', {
    channel: watch.channel,
    platform: 'twitch',
    region: watch.region,
    interval_seconds: watch.intervalSeconds,
    hint: watch.hint
  });
}

export async function setWatchEnabled(watchId: string, enabled: boolean): Promise<OcrWatchState> {
  const response = await request(watchPath(watchId), {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled })
  });
  return (await response.json()) as OcrWatchState;
}

export async function deleteWatch(watchId: string): Promise<void> {
  await request(watchPath(watchId), { method: 'DELETE' });
}

export async function loadReadings(limit = 50): Promise<OcrReading[]> {
  return getJson<OcrReading[]>(`/api/ocr/readings?limit=${limit}`);
}

// Feed captures

function capturePath(captureId: string, suffix = ''): string {
  return `/api/ocr/captures/${encodeURIComponent(captureId)}${suffix}`;
}

export type NewCapture = {
  channel: string;
  region: OcrRegion;
  minutes: number;
  intervalSeconds: number;
  // null reads every frame.
  gate: OcrMatchGate | null;
  streamerName: string;
  liveSearch: OcrLiveSearchMode;
  hint: string;
  autoClip: boolean;
};

export async function previewCapture(
  channel: string,
  region: OcrRegion,
  gate: OcrMatchGate | null
): Promise<OcrCapturePreview> {
  return postJson<OcrCapturePreview>(
    '/api/ocr/captures/preview',
    { channel, platform: 'twitch', region, gate },
    SAMPLE_TIMEOUT_MS
  );
}

export async function loadCaptures(): Promise<OcrCapture[]> {
  return getJson<OcrCapture[]>('/api/ocr/captures');
}

export async function createCapture(capture: NewCapture): Promise<OcrCapture> {
  return postJson<OcrCapture>('/api/ocr/captures', {
    channel: capture.channel,
    platform: 'twitch',
    region: capture.region,
    minutes: capture.minutes,
    interval_seconds: capture.intervalSeconds,
    gate: capture.gate,
    streamer_name: capture.streamerName,
    live_search: capture.liveSearch,
    hint: capture.hint,
    auto_clip: capture.autoClip
  });
}

export async function loadCaptureDetail(captureId: string, logLimit = 60): Promise<OcrCaptureDetail> {
  return getJson<OcrCaptureDetail>(capturePath(captureId, `?log_limit=${logLimit}`));
}

// The frame scanned last with the text read in it; null before the first frame and
// for captures loaded after a backend restart (frames are kept in memory only).
export async function loadCaptureFrame(captureId: string): Promise<OcrCaptureFrame | null> {
  return getJson<OcrCaptureFrame | null>(capturePath(captureId, '/frame'));
}

// Similarity matching over a long capture takes a while on the backend.
export async function loadCaptureAnalysis(captureId: string): Promise<OcrCaptureAnalysis> {
  const response = await request(capturePath(captureId, '/analysis'), {}, SAMPLE_TIMEOUT_MS);
  return (await response.json()) as OcrCaptureAnalysis;
}

export async function stopCapture(captureId: string): Promise<OcrCapture> {
  return postJson<OcrCapture>(capturePath(captureId, '/stop'), {});
}

export async function searchCaptureNames(captureId: string, onlySameLine: boolean): Promise<OcrCapture> {
  return postJson<OcrCapture>(capturePath(captureId, '/search'), { only_same_line: onlySameLine });
}

export async function runCaptureAgent(captureId: string): Promise<OcrCapture> {
  return postJson<OcrCapture>(capturePath(captureId, '/agent'), {});
}

export async function deleteCapture(captureId: string): Promise<void> {
  await request(capturePath(captureId), { method: 'DELETE' });
}

// The whole log as a text file. Fetched (not linked) so the API key header is sent.
export async function downloadCaptureLog(captureId: string): Promise<{ blob: Blob; fileName: string }> {
  const response = await request(capturePath(captureId, '/log'), {}, SAMPLE_TIMEOUT_MS);
  const match = /filename="([^"]+)"/.exec(response.headers.get('Content-Disposition') ?? '');
  return { blob: await response.blob(), fileName: match ? match[1] : `${captureId}.txt` };
}
