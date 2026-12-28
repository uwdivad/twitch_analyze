import type { OcrCapture } from '../../types';

const STATUS_LABELS: Record<string, string> = {
  starting: 'connecting',
  waiting: 'waiting for a match',
  reading: 'reading',
  completed: 'finished',
  stopped: 'stopped',
  failed: 'failed'
};

// Reuses the watch status colors: reading = watching, waiting = offline.
function statusTone(status: string): string {
  switch (status) {
    case 'reading':
      return 'is-watching';
    case 'failed':
      return 'is-error';
    case 'waiting':
      return 'is-offline';
    default:
      return '';
  }
}

export function CaptureStatusPill({ capture }: { capture: OcrCapture }) {
  return (
    <span className={`pill pill-sm ocr-status ${statusTone(capture.status)}`}>
      {capture.status === 'reading' ? <span className="ocr-status-dot" aria-hidden="true" /> : null}
      {STATUS_LABELS[capture.status] ?? capture.status}
    </span>
  );
}
