import type { VodAnalysis, VodPeak } from '../../types';

export function vodChannelName(analysis: VodAnalysis): string {
  return analysis.channel_display_name || analysis.channel_login || 'unknown channel';
}

export function vodTitle(analysis: VodAnalysis): string {
  return analysis.title || `VOD ${analysis.video_id}`;
}

// The AI title when the peak has been labeled, else the keyword label.
export function peakTitle(peak: VodPeak): string {
  return peak.title || peak.label || `Peak ${peak.peak_id}`;
}
