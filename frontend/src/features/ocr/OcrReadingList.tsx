import React from 'react';

import type { OcrReading } from '../../types';
import { formatDayClock, formatPercent } from '../shared/format';
import { CheckChip } from './CheckChip';

// The line under a reading that says what the lookup agent did with it.
function agentNote(reading: OcrReading): string {
  switch (reading.agent_status) {
    case 'pending':
      return 'Checking who is live…';
    case 'failed':
      return `Lookup failed${reading.error ? ` (${reading.error})` : ''}.`;
    default:
      return reading.agent_summary;
  }
}

function ReadingRow({ reading }: { reading: OcrReading }) {
  const note = agentNote(reading);
  return (
    <li className="ocr-reading">
      <div className="ocr-reading-head">
        <span className="ocr-row-channel">{reading.channel_login}</span>
        <span className="muted ocr-small">
          {formatDayClock(reading.captured_at)} · {formatPercent(reading.confidence)} confidence
        </span>
      </div>
      <pre className="ocr-text">{reading.text}</pre>
      {reading.live_checks.length > 0 ? (
        <div className="ocr-chips">
          {reading.live_checks.map((check) => (
            <CheckChip key={`${check.platform}:${check.handle}`} check={check} />
          ))}
        </div>
      ) : null}
      {note ? (
        <p className={`ocr-small ocr-row-line${reading.agent_status === 'failed' ? ' ocr-row-error' : ' muted'}`}>{note}</p>
      ) : null}
    </li>
  );
}

type OcrReadingListProps = {
  readings: OcrReading[];
};

// Memoized: the hook keeps the same array while a poll brings nothing new.
export const OcrReadingList = React.memo(function OcrReadingList({ readings }: OcrReadingListProps) {
  return (
    <div className="ocr-list card">
      <div className="ocr-card-heading card-heading">
        <h3>Readings</h3>
        <span className="muted">newest first</span>
      </div>
      {readings.length === 0 ? (
        <p className="ocr-empty muted">Nothing read yet. Text is saved each time it changes.</p>
      ) : (
        <ul className="ocr-rows">
          {readings.map((reading) => (
            <ReadingRow key={reading.reading_id} reading={reading} />
          ))}
        </ul>
      )}
    </div>
  );
});
