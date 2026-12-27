import React from 'react';

import { grabSnapshot, previewCapture, type NewCapture } from '../../api/ocr';
import { Segmented } from '../../components/ui/Segmented';
import type { OcrCapturePreview, OcrLiveSearchMode, OcrRegion } from '../../types';
import { RegionPicker } from './RegionPicker';

type OcrCaptureFormProps = {
  initialChannel: string;
  canWatch: boolean;
  isStarting: boolean;
  onCreate: (capture: NewCapture) => Promise<boolean>;
};

// Where the standard Warzone layout prints the match ID (same default as the backend).
const DEFAULT_GATE_REGION: OcrRegion = { x: 0, y: 0.955, w: 0.16, h: 0.045 };
const GATE_DEFAULTS = { min_digits: 15, interval_seconds: 10, misses: 3 };
// Remembers the regions and options between visits, so a layout is drawn once.
const FORM_STORAGE_KEY = 'twitch-analyze-ocr-capture-form';

type Target = 'region' | 'gate';

type Stored = {
  region: OcrRegion | null;
  gateRegion: OcrRegion;
  onlyDuringMatch: boolean;
  minutes: string;
  interval: string;
  streamerName: string;
  liveSearch: OcrLiveSearchMode;
  hint: string;
  autoClip: boolean;
};

const DEFAULTS: Stored = {
  region: null,
  gateRegion: DEFAULT_GATE_REGION,
  onlyDuringMatch: true,
  minutes: '5',
  interval: '1',
  streamerName: '',
  liveSearch: 'same_line',
  hint: '',
  autoClip: false
};

function isRegion(value: unknown): value is OcrRegion {
  if (!value || typeof value !== 'object') {
    return false;
  }
  const region = value as Record<string, unknown>;
  return ['x', 'y', 'w', 'h'].every((key) => typeof region[key] === 'number' && Number.isFinite(region[key]));
}

function readStored(): Stored {
  try {
    const parsed: unknown = JSON.parse(window.localStorage.getItem(FORM_STORAGE_KEY) ?? 'null');
    if (!parsed || typeof parsed !== 'object') {
      return DEFAULTS;
    }
    const saved = parsed as Partial<Stored>;
    return {
      ...DEFAULTS,
      ...saved,
      region: isRegion(saved.region) ? saved.region : null,
      gateRegion: isRegion(saved.gateRegion) ? saved.gateRegion : DEFAULT_GATE_REGION,
      autoClip: saved.autoClip === true
    };
  } catch {
    return DEFAULTS;
  }
}

function writeStored(value: Stored): void {
  try {
    window.localStorage.setItem(FORM_STORAGE_KEY, JSON.stringify(value));
  } catch {
    // Storage can be unavailable; remembering the form is a convenience.
  }
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

function describe(region: OcrRegion): string {
  return `x ${region.x.toFixed(4)} · y ${region.y.toFixed(4)} · w ${region.w.toFixed(4)} · h ${region.h.toFixed(4)}`;
}

const TARGET_OPTIONS: ReadonlyArray<{ value: Target; label: string }> = [
  { value: 'region', label: 'Region to read' },
  { value: 'gate', label: 'Match number' }
];

export function OcrCaptureForm({ initialChannel, canWatch, isStarting, onCreate }: OcrCaptureFormProps) {
  const stored = React.useMemo(readStored, []);
  const [channel, setChannel] = React.useState(initialChannel);
  const [frameUrl, setFrameUrl] = React.useState('');
  const [region, setRegion] = React.useState<OcrRegion | null>(stored.region);
  const [gateRegion, setGateRegion] = React.useState<OcrRegion>(stored.gateRegion);
  const [onlyDuringMatch, setOnlyDuringMatch] = React.useState(stored.onlyDuringMatch);
  const [target, setTarget] = React.useState<Target>('region');
  const [minutes, setMinutes] = React.useState(stored.minutes);
  const [interval, setIntervalSeconds] = React.useState(stored.interval);
  const [streamerName, setStreamerName] = React.useState(stored.streamerName);
  const [liveSearch, setLiveSearch] = React.useState<OcrLiveSearchMode>(stored.liveSearch);
  const [hint, setHint] = React.useState(stored.hint);
  const [autoClip, setAutoClip] = React.useState(stored.autoClip);
  const [preview, setPreview] = React.useState<OcrCapturePreview | null>(null);
  const [isGrabbing, setIsGrabbing] = React.useState(false);
  const [isTesting, setIsTesting] = React.useState(false);
  const [error, setError] = React.useState('');
  const ids = { channel: React.useId(), minutes: React.useId(), interval: React.useId(), streamer: React.useId(), search: React.useId(), hint: React.useId() };

  // Object URLs hold the image in memory until revoked.
  React.useEffect(() => {
    return () => {
      if (frameUrl) {
        URL.revokeObjectURL(frameUrl);
      }
    };
  }, [frameUrl]);

  React.useEffect(() => {
    writeStored({ region, gateRegion, onlyDuringMatch, minutes, interval, streamerName, liveSearch, hint, autoClip });
  }, [region, gateRegion, onlyDuringMatch, minutes, interval, streamerName, liveSearch, hint, autoClip]);

  const trimmed = channel.trim();
  const minutesValue = Number(minutes);
  const intervalValue = Number(interval);
  const minutesValid = Number.isInteger(minutesValue) && minutesValue >= 1 && minutesValue <= 1440;
  const intervalValid = Number.isInteger(intervalValue) && intervalValue >= 1 && intervalValue <= 60;
  const gate = onlyDuringMatch ? { region: gateRegion, ...GATE_DEFAULTS } : null;
  const ready = canWatch && trimmed.length > 0 && region !== null;
  const canGrab = canWatch && trimmed.length > 0 && !isGrabbing;
  const canTest = ready && !isTesting;
  const canSubmit = ready && minutesValid && intervalValid && !isStarting;
  const drawing: Target = onlyDuringMatch ? target : 'region';

  const handleGrab = async () => {
    if (!canGrab) {
      return;
    }
    setIsGrabbing(true);
    setError('');
    try {
      const blob = await grabSnapshot(trimmed);
      setFrameUrl(URL.createObjectURL(blob));
    } catch (err) {
      setError(errorMessage(err, 'Failed to grab a frame'));
    } finally {
      setIsGrabbing(false);
    }
  };

  const handleDrawn = (next: OcrRegion | null) => {
    if (!next) {
      return;
    }
    if (drawing === 'gate') {
      setGateRegion(next);
    } else {
      setRegion(next);
    }
    setPreview(null);
  };

  const handleTest = async () => {
    if (!canTest || region === null) {
      return;
    }
    setIsTesting(true);
    setError('');
    try {
      setPreview(await previewCapture(trimmed, region, gate));
    } catch (err) {
      setError(errorMessage(err, 'Failed to read the region'));
    } finally {
      setIsTesting(false);
    }
  };

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!canSubmit || region === null) {
      return;
    }
    const started = await onCreate({
      channel: trimmed,
      region,
      minutes: minutesValue,
      intervalSeconds: intervalValue,
      gate,
      streamerName: streamerName.trim(),
      liveSearch,
      hint: hint.trim(),
      autoClip: autoClip && liveSearch !== 'off'
    });
    if (started) {
      setPreview(null);
    }
  };

  return (
    <form className="ocr-form card" onSubmit={handleSubmit}>
      <div className="ocr-form-row">
        <label className="ocr-field ocr-field-grow" htmlFor={ids.channel}>
          <span className="ocr-label">Twitch channel</span>
          <input
            id={ids.channel}
            className="field"
            type="text"
            autoComplete="off"
            spellCheck={false}
            placeholder="channel name or https://www.twitch.tv/channel"
            value={channel}
            onChange={(event) => setChannel(event.target.value)}
          />
        </label>
        <button
          type="button"
          className={`btn${isGrabbing ? ' is-busy' : ''}`}
          onClick={handleGrab}
          disabled={!canGrab}
          aria-busy={isGrabbing}
        >
          {isGrabbing ? 'Grabbing…' : frameUrl ? 'Grab a new frame' : 'Grab frame'}
        </button>
      </div>

      {error ? (
        <div className="ocr-error" role="alert">
          {error}
        </div>
      ) : null}

      {!canWatch ? (
        <p className="muted ocr-small ocr-step">Stream OCR is turned off in Settings. Saved captures stay listed below.</p>
      ) : frameUrl ? (
        <>
          <div className="ocr-form-row ocr-form-row-center">
            {onlyDuringMatch ? (
              <Segmented options={TARGET_OPTIONS} value={target} onChange={setTarget} ariaLabel="Rectangle to draw" />
            ) : null}
            <span className="muted ocr-small">
              Drag on the frame to draw the {drawing === 'gate' ? 'area where the match number shows' : 'region to read'}.
              Click the frame, then use the arrow keys to move it and Shift + arrows to resize.
            </span>
          </div>
          <RegionPicker
            imageUrl={frameUrl}
            region={drawing === 'gate' ? gateRegion : region}
            secondary={onlyDuringMatch ? (drawing === 'gate' ? region : gateRegion) : null}
            tone={drawing}
            onChange={handleDrawn}
          />
        </>
      ) : (
        <p className="muted ocr-small ocr-step">
          {region
            ? 'Using the regions from last time. Grab a frame to see or redraw them.'
            : 'Grab a frame from a channel that is live right now, then mark the region to read.'}
        </p>
      )}

      {canWatch ? (
        <>
          <p className="muted ocr-small ocr-step ocr-mono">
            Region: {region ? describe(region) : 'not drawn yet'}
            {onlyDuringMatch ? ` | Match number: ${describe(gateRegion)}` : ''}
          </p>

          <div className="ocr-form-row">
            <label className="ocr-field" htmlFor={ids.minutes}>
              <span className="ocr-label">Capture for (min)</span>
              <input
                id={ids.minutes}
                className="field ocr-interval"
                type="number"
                min={1}
                max={1440}
                step={1}
                value={minutes}
                onChange={(event) => setMinutes(event.target.value)}
              />
            </label>
            <label className="ocr-field" htmlFor={ids.interval}>
              <span className="ocr-label">Read every (s)</span>
              <input
                id={ids.interval}
                className="field ocr-interval"
                type="number"
                min={1}
                max={60}
                step={1}
                value={interval}
                onChange={(event) => setIntervalSeconds(event.target.value)}
              />
            </label>
            <label className="ocr-field" htmlFor={ids.streamer}>
              <span className="ocr-label">Streamer's in-game name</span>
              <input
                id={ids.streamer}
                className="field"
                type="text"
                maxLength={50}
                autoComplete="off"
                spellCheck={false}
                placeholder="same as the channel"
                value={streamerName}
                onChange={(event) => setStreamerName(event.target.value)}
              />
            </label>
            <label className="ocr-field" htmlFor={ids.search}>
              <span className="ocr-label">Look up while capturing</span>
              <select
                id={ids.search}
                className="field"
                value={liveSearch}
                onChange={(event) => setLiveSearch(event.target.value as OcrLiveSearchMode)}
              >
                <option value="same_line">Names on the streamer's line</option>
                <option value="all">Every name read</option>
                <option value="off">Nothing</option>
              </select>
            </label>
          </div>

          <div className="ocr-form-row">
            <label className="ocr-field ocr-field-grow" htmlFor={ids.hint}>
              <span className="ocr-label">What the region shows (for the agent, optional)</span>
              <input
                id={ids.hint}
                className="field"
                type="text"
                maxLength={500}
                autoComplete="off"
                placeholder="e.g. Warzone kill feed and squad list: player names, often with a [clan] tag"
                value={hint}
                onChange={(event) => setHint(event.target.value)}
              />
            </label>
          </div>

          <div className="ocr-form-row ocr-form-row-center">
            <label
              className="check"
              title="When a name is found live on Twitch in the same category as this channel, save that channel's live buffer (about 30 seconds) to Clips."
            >
              <input
                type="checkbox"
                checked={autoClip && liveSearch !== 'off'}
                disabled={liveSearch === 'off'}
                onChange={(event) => setAutoClip(event.target.checked)}
              />
              Clip accounts found live in the same game
            </label>
          </div>

          <div className="ocr-form-row ocr-form-row-center">
            <label className="check">
              <input
                type="checkbox"
                checked={onlyDuringMatch}
                onChange={(event) => {
                  setOnlyDuringMatch(event.target.checked);
                  setPreview(null);
                }}
              />
              Only read during a match (while the match number is on screen)
            </label>
            <span className="ocr-form-spacer" />
            <button
              type="button"
              className={`btn${isTesting ? ' is-busy' : ''}`}
              onClick={handleTest}
              disabled={!canTest}
              aria-busy={isTesting}
            >
              {isTesting ? 'Reading…' : 'Test read'}
            </button>
            <button
              type="submit"
              className={`btn btn-accent ocr-submit${isStarting ? ' is-busy' : ''}`}
              disabled={!canSubmit}
              aria-busy={isStarting}
            >
              {isStarting ? 'Starting…' : 'Start capture'}
            </button>
          </div>
        </>
      ) : null}

      {preview ? (
        <div className="ocr-preview">
          {preview.gate_checked ? (
            <p className="ocr-small">
              <span className="ocr-label">Match number </span>
              {preview.match_id ? (
                <span>
                  <span className="ocr-mono">{preview.match_id}</span> is on screen: the capture would read this frame.
                </span>
              ) : (
                <span>none found: the capture would skip this frame. Is a match on screen?</span>
              )}
            </p>
          ) : null}
          <span className="ocr-label">Test read · {Math.round(preview.region.confidence * 100)}% confidence</span>
          {preview.region.text ? (
            <pre className="ocr-text">{preview.region.text}</pre>
          ) : (
            <p className="muted ocr-small">No text found in this region on the current frame.</p>
          )}
        </div>
      ) : null}
    </form>
  );
}
