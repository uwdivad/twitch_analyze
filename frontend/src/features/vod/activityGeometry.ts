import type { VodActivity, VodPeak } from '../../types';
import { peakTitle } from './vodFormat';

// Pure layout maths for VodActivityBar: everything is in SVG pixels, for a strip
// `width` wide that shows `duration` seconds.

// Vertical lanes (fixed height; the width follows the wrapper).
export const HEIGHT = 120;
export const LABEL_BASELINE = 11;
export const MARKER_TOP = 15;
export const MARKER_TIP = 24;
export const BARS_TOP = 30;
export const BARS_BOTTOM = 100;
export const TICK_LABEL_BASELINE = 115;

const LABEL_MAX_CHARS = 18;
// Rough advance width of an 11px UI font; used only to avoid label collisions.
const LABEL_CHAR_PX = 6.2;
const LABEL_GAP_PX = 8;
const MIN_TICK_SPACING_PX = 72;
const TICK_STEPS_SECONDS = [300, 600, 900, 1800, 3600, 7200, 14400];

export type ActivityTick = { seconds: number; x: number; anchor: 'start' | 'middle' | 'end' };

export type PeakMarker = {
  peak: VodPeak;
  x: number;
  // Null when the label would collide with a stronger peak's label.
  label: { text: string; anchor: 'start' | 'end' } | null;
};

function truncate(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1).trimEnd()}…` : text;
}

// The length of the strip in seconds: the longest of what the VOD, the activity
// response and the last bucket say, and never zero.
export function activityDuration(activity: VodActivity | null, durationSeconds: number): number {
  const lastBucketEnd =
    activity && activity.buckets.length > 0
      ? activity.buckets[activity.buckets.length - 1].offset_seconds + activity.bucket_seconds
      : 0;
  return Math.max(durationSeconds || 0, activity?.duration_seconds || 0, lastBucketEnd, 1);
}

export function secondsToX(seconds: number, duration: number, width: number): number {
  return (Math.min(Math.max(seconds, 0), duration) / duration) * width;
}

// A bar with 2px-rounded top corners anchored to the baseline.
function barPath(x: number, y: number, w: number): string {
  const r = Math.min(2, w / 2, BARS_BOTTOM - y);
  if (r <= 0.25) {
    return `M${x},${BARS_BOTTOM}V${y}H${x + w}V${BARS_BOTTOM}Z`;
  }
  return (
    `M${x},${BARS_BOTTOM}V${y + r}Q${x},${y} ${x + r},${y}` +
    `H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${BARS_BOTTOM}Z`
  );
}

// Two compound paths (normal + inside-a-peak) instead of one element per
// bucket: a long VOD at 5s buckets is thousands of bars.
export function buildBarPaths(
  activity: VodActivity | null,
  peaks: VodPeak[],
  duration: number,
  width: number
): { normal: string; highlighted: string } | null {
  const bucketSeconds = activity?.bucket_seconds ?? 0;
  if (!activity || activity.buckets.length === 0 || width <= 0 || bucketSeconds <= 0) {
    return null;
  }
  const maxCount = activity.buckets.reduce((max, bucket) => Math.max(max, bucket.message_count), 1);
  const slotPx = (bucketSeconds / duration) * width;
  const bucketCount = Math.ceil(duration / bucketSeconds);
  // No gap once there are more buckets than pixels.
  const gap = bucketCount > width ? 0 : 1;
  const barWidth = Math.max(1, slotPx - gap);
  const extents = peaks.map((peak) => [peak.start_seconds, peak.end_seconds] as const);

  let normal = '';
  let highlighted = '';
  for (const bucket of activity.buckets) {
    if (bucket.message_count <= 0) {
      continue;
    }
    const x = secondsToX(bucket.offset_seconds, duration, width);
    const h = (bucket.message_count / maxCount) * (BARS_BOTTOM - BARS_TOP);
    const y = BARS_BOTTOM - Math.max(1, h);
    const w = Math.min(barWidth, Math.max(1, width - x));
    const d = barPath(x, y, w);
    const bucketEnd = bucket.offset_seconds + bucketSeconds;
    const inPeak = extents.some(([start, end]) => bucket.offset_seconds < end && bucketEnd > start);
    if (inPeak) {
      highlighted += d;
    } else {
      normal += d;
    }
  }
  return { normal, highlighted };
}

// Time-axis ticks at the smallest step that keeps the labels apart.
export function buildTicks(duration: number, width: number): ActivityTick[] {
  if (width <= 0) {
    return [];
  }
  const maxTicks = Math.max(1, Math.floor(width / MIN_TICK_SPACING_PX));
  const step =
    TICK_STEPS_SECONDS.find((candidate) => duration / candidate <= maxTicks) ??
    TICK_STEPS_SECONDS[TICK_STEPS_SECONDS.length - 1];
  const ticks: ActivityTick[] = [];
  for (let seconds = 0; seconds <= duration; seconds += step) {
    const x = secondsToX(seconds, duration, width);
    // A label this close to the right edge would be cut off.
    if (seconds > 0 && width - x < 24) {
      break;
    }
    ticks.push({ seconds, x, anchor: seconds === 0 ? 'start' : 'middle' });
  }
  return ticks;
}

// One marker per peak. Labels are placed greedily by score so the strongest peaks
// win collisions; the rest keep the flag without a label.
export function placePeakMarkers(peaks: VodPeak[], duration: number, width: number): PeakMarker[] {
  const placed: Array<[number, number]> = [];
  const byScore = [...peaks].sort((a, b) => b.score - a.score);
  const labelled = new Map<number, { text: string; anchor: 'start' | 'end' }>();
  for (const peak of byScore) {
    const x = secondsToX(peak.peak_seconds, duration, width);
    const text = truncate(peakTitle(peak), LABEL_MAX_CHARS);
    const textWidth = text.length * LABEL_CHAR_PX;
    // Flip the label to the left of the flag when it would run off the right edge.
    const anchor: 'start' | 'end' = x + textWidth + 4 > width ? 'end' : 'start';
    const left = anchor === 'start' ? x - 2 : x - textWidth - 4;
    const right = anchor === 'start' ? x + textWidth + 4 : x + 2;
    if (placed.some(([l, r]) => left < r + LABEL_GAP_PX && right + LABEL_GAP_PX > l)) {
      continue;
    }
    placed.push([left, right]);
    labelled.set(peak.peak_id, { text, anchor });
  }
  return peaks.map((peak) => ({
    peak,
    x: secondsToX(peak.peak_seconds, duration, width),
    label: labelled.get(peak.peak_id) ?? null
  }));
}
