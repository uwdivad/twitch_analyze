import type { ClipJob, ClipMode, ClipPlatform } from '../types';
import { API_BASE, apiFetch, getJson, postJson } from './client';

function clipPath(jobId: string): string {
  return `/api/clips/${encodeURIComponent(jobId)}`;
}

export async function createClip(
  channel: string,
  durationMinutes: number,
  platform: ClipPlatform = 'twitch',
  mode: ClipMode = 'vod'
): Promise<ClipJob> {
  return postJson<ClipJob>('/api/clips', { channel, platform, mode, duration_minutes: durationMinutes });
}

export async function loadClips(limit = 50): Promise<ClipJob[]> {
  return getJson<ClipJob[]>(`/api/clips?limit=${limit}`);
}

// Plain link target: the browser downloads the MP4 directly.
export function clipDownloadUrl(jobId: string): string {
  return `${API_BASE}${clipPath(jobId)}/download`;
}

export async function deleteClip(jobId: string): Promise<void> {
  await apiFetch(clipPath(jobId), { method: 'DELETE' }, 15_000);
}
