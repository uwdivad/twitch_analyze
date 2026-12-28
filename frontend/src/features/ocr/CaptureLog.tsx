import type { OcrCaptureLogEntry } from '../../types';
import { formatClock } from '../shared/format';

function logLine(entry: OcrCaptureLogEntry): string {
  const at = formatClock(entry.at);
  return entry.kind === 'note'
    ? `# ${at} ${entry.text}\n`
    : `${at} #${entry.n} ocr=${entry.ocr_seconds.toFixed(2)}s conf=${entry.confidence.toFixed(2)} | ${entry.lines.join(' / ')}\n`;
}

type CaptureLogProps = {
  // Oldest first, as the backend sends it; shown newest first.
  log: OcrCaptureLogEntry[];
};

// The newest rows of a capture's log: one line per sample, plus notes.
export function CaptureLog({ log }: CaptureLogProps) {
  return (
    <section className="ocr-section">
      <h4>
        Log <span className="muted ocr-small">newest first</span>
      </h4>
      {log.length === 0 ? (
        <p className="ocr-empty muted">Nothing logged yet.</p>
      ) : (
        <pre className="ocr-text ocr-log" aria-label="Newest capture log rows">
          {[...log].reverse().map((entry, index) => (
            <span key={index} className={entry.kind === 'note' ? 'ocr-log-note' : undefined}>
              {logLine(entry)}
            </span>
          ))}
        </pre>
      )}
    </section>
  );
}
