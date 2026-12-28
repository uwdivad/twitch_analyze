import type { OcrCapture } from '../../types';
import { formatDayTime } from '../shared/format';
import { CaptureStatusPill } from './CaptureStatusPill';
import { isCaptureActive } from './useOcrCaptures';

function captureMeta(capture: OcrCapture): string {
  const parts = [
    formatDayTime(capture.started_at),
    `${capture.minutes} min, every ${capture.interval_seconds}s`,
    `${capture.sample_count.toLocaleString()} samples`
  ];
  if (capture.gate) {
    parts.push(`${capture.skipped_frames.toLocaleString()} frames skipped outside a match`);
  }
  if (capture.names_looked_up > 0) {
    parts.push(`${capture.names_looked_up} names looked up, ${capture.live_found} live`);
  }
  if (capture.auto_clip) {
    parts.push(`${capture.clips_started} clipped`);
  }
  return parts.filter(Boolean).join(' · ');
}

type CaptureRowProps = {
  capture: OcrCapture;
  isOpen: boolean;
  isBusy: boolean;
  onOpen: (captureId: string | null) => void;
  onStop: (captureId: string) => void;
  onDelete: (captureId: string) => void;
};

function CaptureRow({ capture, isOpen, isBusy, onOpen, onStop, onDelete }: CaptureRowProps) {
  const active = isCaptureActive(capture);
  return (
    <li className={`ocr-row${isOpen ? ' is-active' : ''}`}>
      <div className="ocr-row-main">
        <div className="ocr-row-head">
          <span className="ocr-row-channel">{capture.channel_login}</span>
          <CaptureStatusPill capture={capture} />
          <span className="muted ocr-small">{captureMeta(capture)}</span>
        </div>
        {capture.status === 'failed' && capture.error ? (
          <p className="ocr-row-error" role="alert">
            {capture.error}
          </p>
        ) : !active && capture.detail && capture.status !== 'completed' ? (
          <p className="muted ocr-small ocr-row-line">{capture.detail}</p>
        ) : null}
      </div>
      <div className="ocr-row-actions">
        <button type="button" className="btn btn-sm" onClick={() => onOpen(isOpen ? null : capture.capture_id)}>
          {isOpen ? 'Close' : 'Open'}
        </button>
        {active ? (
          <button type="button" className="btn btn-sm" onClick={() => onStop(capture.capture_id)} disabled={isBusy}>
            Stop
          </button>
        ) : null}
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => onDelete(capture.capture_id)} disabled={isBusy}>
          Delete
        </button>
      </div>
    </li>
  );
}

type CaptureListProps = {
  captures: OcrCapture[];
  // The capture shown in the detail card below the list, if any.
  openId: string | null;
  busyIds: ReadonlySet<string>;
  // Called with null to close the open capture.
  onOpen: (captureId: string | null) => void;
  onStop: (captureId: string) => void;
  onDelete: (captureId: string) => void;
};

export function CaptureList({ captures, openId, busyIds, onOpen, onStop, onDelete }: CaptureListProps) {
  return (
    <div className="ocr-list card">
      <div className="ocr-card-heading card-heading">
        <h3>Captures</h3>
        <span className="muted">{captures.length} total</span>
      </div>
      {captures.length === 0 ? (
        <p className="ocr-empty muted">No captures yet.</p>
      ) : (
        <ul className="ocr-rows">
          {captures.map((capture) => (
            <CaptureRow
              key={capture.capture_id}
              capture={capture}
              isOpen={capture.capture_id === openId}
              isBusy={busyIds.has(capture.capture_id)}
              onOpen={onOpen}
              onStop={onStop}
              onDelete={onDelete}
            />
          ))}
        </ul>
      )}
    </div>
  );
}
