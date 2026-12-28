import React from 'react';

import type { OcrWatchState } from '../../types';
import { formatDayClock, formatPercent } from '../shared/format';

function statusLabel(state: OcrWatchState): string {
  switch (state.status) {
    case 'starting':
      return 'starting';
    case 'watching':
      return 'watching';
    case 'offline':
      return 'channel offline';
    case 'error':
      return 'retrying';
    case 'paused':
      return 'paused';
    default:
      return state.status;
  }
}

type WatchRowProps = {
  state: OcrWatchState;
  isBusy: boolean;
  canWatch: boolean;
  onToggle: (watchId: string, enabled: boolean) => void;
  onDelete: (watchId: string) => void;
};

function WatchRow({ state, isBusy, canWatch, onToggle, onDelete }: WatchRowProps) {
  const { watch } = state;
  const running = watch.enabled && state.status !== 'paused';
  const meta = [`every ${watch.interval_seconds}s`, `${state.reading_count} saved this session`];
  const sampled = formatDayClock(state.last_sample_at);
  if (sampled) {
    meta.push(`last sample ${sampled}`);
  }
  return (
    <li className={`ocr-row${state.status === 'watching' ? ' is-active' : ''}`}>
      <div className="ocr-row-main">
        <div className="ocr-row-head">
          <span className="ocr-row-channel">{watch.channel_login}</span>
          <span className={`pill pill-sm ocr-status is-${state.status}`}>
            {state.status === 'watching' ? <span className="ocr-status-dot" aria-hidden="true" /> : null}
            {statusLabel(state)}
          </span>
          <span className="muted ocr-small">{meta.join(' · ')}</span>
        </div>
        {watch.hint ? <p className="muted ocr-small ocr-row-line">Region shows: {watch.hint}</p> : null}
        {state.last_text ? (
          <p className="ocr-small ocr-row-line">
            <span className="muted">Now reading: </span>
            <span className="ocr-mono">{state.last_text.replace(/\s+/g, ' ')}</span>
            <span className="muted"> ({formatPercent(state.last_confidence)})</span>
          </p>
        ) : running && state.last_sample_at ? (
          <p className="muted ocr-small ocr-row-line">No text in the region right now.</p>
        ) : null}
        {state.status === 'error' && state.error ? (
          <p className="ocr-row-error" role="alert">
            {state.error}
          </p>
        ) : null}
        {state.status === 'paused' && state.detail && watch.enabled ? (
          <p className="muted ocr-small ocr-row-line">{state.detail}</p>
        ) : null}
      </div>
      <div className="ocr-row-actions">
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => onToggle(watch.watch_id, !watch.enabled)}
          disabled={isBusy || !canWatch}
        >
          {watch.enabled ? 'Pause' : 'Resume'}
        </button>
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => onDelete(watch.watch_id)} disabled={isBusy}>
          Delete
        </button>
      </div>
    </li>
  );
}

type OcrWatchListProps = {
  watches: OcrWatchState[];
  busyIds: ReadonlySet<string>;
  canWatch: boolean;
  onToggle: (watchId: string, enabled: boolean) => void;
  onDelete: (watchId: string) => void;
};

// Memoized: the hook keeps the same array while a poll brings nothing new.
export const OcrWatchList = React.memo(function OcrWatchList({
  watches,
  busyIds,
  canWatch,
  onToggle,
  onDelete
}: OcrWatchListProps) {
  return (
    <div className="ocr-list card">
      <div className="ocr-card-heading card-heading">
        <h3>Watches</h3>
        <span className="muted">{watches.length} total</span>
      </div>
      {watches.length === 0 ? (
        <p className="ocr-empty muted">No watches yet.</p>
      ) : (
        <ul className="ocr-rows">
          {watches.map((state) => (
            <WatchRow
              key={state.watch.watch_id}
              state={state}
              isBusy={busyIds.has(state.watch.watch_id)}
              canWatch={canWatch}
              onToggle={onToggle}
              onDelete={onDelete}
            />
          ))}
        </ul>
      )}
    </div>
  );
});
