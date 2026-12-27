import React from 'react';

import type { NewCapture, NewWatch } from '../../api/ocr';
import { Segmented } from '../../components/ui/Segmented';
import type { OcrReading, OcrWatchState } from '../../types';
import { CheckChip } from './CheckChip';
import { OcrCaptureForm } from './OcrCaptureForm';
import { OcrCapturePanel } from './OcrCapturePanel';
import { useOcrCaptures } from './useOcrCaptures';
import { OcrWatchForm } from './OcrWatchForm';
import { readStoredChannel, useOcrWatches } from './useOcrWatches';
import './ocr.css';

function formatTime(value: string | null): string {
  if (!value) {
    return '';
  }
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? ''
    : new Intl.DateTimeFormat(undefined, {
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false
      }).format(date);
}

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
  const sampled = formatTime(state.last_sample_at);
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
            <span className="muted"> ({Math.round(state.last_confidence * 100)}%)</span>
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
          {formatTime(reading.captured_at)} · {Math.round(reading.confidence * 100)}% confidence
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

type OcrViewProps = {
  // False while the Stream OCR feature flag is off: nothing new can be started.
  canWatch: boolean;
};

type OcrMode = 'watch' | 'capture';

const MODE_OPTIONS: ReadonlyArray<{ value: OcrMode; label: string }> = [
  { value: 'watch', label: 'Watches' },
  { value: 'capture', label: 'Feed capture' }
];
const MODE_STORAGE_KEY = 'twitch-analyze-ocr-mode';

function readStoredMode(): OcrMode {
  try {
    return window.localStorage.getItem(MODE_STORAGE_KEY) === 'capture' ? 'capture' : 'watch';
  } catch {
    return 'watch';
  }
}

// Memoized: App re-renders on every live-feed flush.
export const OcrView = React.memo(function OcrView({ canWatch }: OcrViewProps) {
  const ocr = useOcrWatches();
  const captures = useOcrCaptures();
  const initialChannel = React.useMemo(readStoredChannel, []);
  const [mode, setMode] = React.useState<OcrMode>(readStoredMode);

  const handleMode = React.useCallback((next: OcrMode) => {
    setMode(next);
    try {
      window.localStorage.setItem(MODE_STORAGE_KEY, next);
    } catch {
      // Storage can be unavailable; remembering the tab is a convenience.
    }
  }, []);

  const handleCreate = React.useCallback((watch: NewWatch) => ocr.create(watch), [ocr.create]);
  const handleCapture = React.useCallback((capture: NewCapture) => captures.create(capture), [captures.create]);
  const handleToggle = React.useCallback(
    (watchId: string, enabled: boolean) => {
      void ocr.setEnabled(watchId, enabled);
    },
    [ocr.setEnabled]
  );
  const handleDelete = React.useCallback(
    (watchId: string) => {
      void ocr.remove(watchId);
    },
    [ocr.remove]
  );

  return (
    <section className="ocr-view">
      <header className="ocr-hero">
        <h1>
          OCR <span className="muted">read the screen, check who is live</span>
        </h1>
        <p className="muted ocr-intro">
          {mode === 'watch'
            ? 'Mark a region of a live stream. The backend reads the text there every few seconds, saves it when it changes, and asks an AI agent to look up any channels it names on Twitch, Kick and YouTube.'
            : 'Read a region of a live stream every second for a set time and keep every sample, for text that scrolls such as a kill feed. Player names read next to the streamer are looked up on Twitch, Kick and YouTube while the capture runs.'}
        </p>
        <Segmented options={MODE_OPTIONS} value={mode} onChange={handleMode} ariaLabel="OCR mode" className="ocr-mode" />
      </header>

      {mode === 'capture' ? (
        <>
          <OcrCaptureForm
            initialChannel={initialChannel}
            canWatch={canWatch}
            isStarting={captures.isStarting}
            onCreate={handleCapture}
          />
          <OcrCapturePanel captures={captures} canWatch={canWatch} />
        </>
      ) : (
        <>
          <OcrWatchForm initialChannel={initialChannel} canWatch={canWatch} isStarting={ocr.isStarting} onCreate={handleCreate} />

          {ocr.error ? (
            <div className="ocr-error" role="alert">
              {ocr.error}
            </div>
          ) : null}

          <div className="ocr-list card">
            <div className="ocr-card-heading card-heading">
              <h3>Watches</h3>
              <span className="muted">{ocr.watches.length} total</span>
            </div>
            {ocr.watches.length === 0 ? (
              <p className="ocr-empty muted">No watches yet.</p>
            ) : (
              <ul className="ocr-rows">
                {ocr.watches.map((state) => (
                  <WatchRow
                    key={state.watch.watch_id}
                    state={state}
                    isBusy={ocr.busyIds.has(state.watch.watch_id)}
                    canWatch={canWatch}
                    onToggle={handleToggle}
                    onDelete={handleDelete}
                  />
                ))}
              </ul>
            )}
          </div>

          <div className="ocr-list card">
            <div className="ocr-card-heading card-heading">
              <h3>Readings</h3>
              <span className="muted">newest first</span>
            </div>
            {ocr.readings.length === 0 ? (
              <p className="ocr-empty muted">Nothing read yet. Text is saved each time it changes.</p>
            ) : (
              <ul className="ocr-rows">
                {ocr.readings.map((reading) => (
                  <ReadingRow key={reading.reading_id} reading={reading} />
                ))}
              </ul>
            )}
          </div>
        </>
      )}
    </section>
  );
});
