import React from 'react';

import { grabSnapshot, previewRegion, type NewWatch } from '../../api/ocr';
import type { OcrPreview, OcrRegion } from '../../types';
import { RegionPicker } from './RegionPicker';

type OcrWatchFormProps = {
  initialChannel: string;
  canWatch: boolean;
  isStarting: boolean;
  onCreate: (watch: NewWatch) => Promise<boolean>;
};

const DEFAULT_INTERVAL_SECONDS = 10;

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

export function OcrWatchForm({ initialChannel, canWatch, isStarting, onCreate }: OcrWatchFormProps) {
  const [channel, setChannel] = React.useState(initialChannel);
  const [frameUrl, setFrameUrl] = React.useState('');
  // The channel the current frame belongs to: a region only makes sense for that stream.
  const [frameChannel, setFrameChannel] = React.useState('');
  const [region, setRegion] = React.useState<OcrRegion | null>(null);
  const [interval, setIntervalSeconds] = React.useState(String(DEFAULT_INTERVAL_SECONDS));
  const [hint, setHint] = React.useState('');
  const [preview, setPreview] = React.useState<OcrPreview | null>(null);
  const [isGrabbing, setIsGrabbing] = React.useState(false);
  const [isTesting, setIsTesting] = React.useState(false);
  const [error, setError] = React.useState('');
  const channelId = React.useId();
  const intervalId = React.useId();
  const hintId = React.useId();

  // Object URLs hold the image in memory until revoked.
  React.useEffect(() => {
    return () => {
      if (frameUrl) {
        URL.revokeObjectURL(frameUrl);
      }
    };
  }, [frameUrl]);

  const trimmed = channel.trim();
  const intervalSeconds = Number(interval);
  const intervalValid = Number.isInteger(intervalSeconds) && intervalSeconds >= 2 && intervalSeconds <= 3600;
  const frameIsCurrent = frameUrl !== '' && frameChannel === trimmed;
  const canGrab = canWatch && trimmed.length > 0 && !isGrabbing;
  const canTest = canWatch && frameIsCurrent && region !== null && !isTesting;
  const canSubmit = canWatch && frameIsCurrent && region !== null && intervalValid && !isStarting;

  const handleGrab = async () => {
    if (!canGrab) {
      return;
    }
    setIsGrabbing(true);
    setError('');
    try {
      const blob = await grabSnapshot(trimmed);
      setFrameUrl(URL.createObjectURL(blob));
      if (frameChannel !== trimmed) {
        setRegion(null);
        setPreview(null);
      }
      setFrameChannel(trimmed);
    } catch (err) {
      setError(errorMessage(err, 'Failed to grab a frame'));
    } finally {
      setIsGrabbing(false);
    }
  };

  const handleRegion = (next: OcrRegion | null) => {
    setRegion(next);
    setPreview(null);
  };

  const handleTest = async () => {
    if (!canTest || region === null) {
      return;
    }
    setIsTesting(true);
    setError('');
    try {
      setPreview(await previewRegion(trimmed, region));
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
    const started = await onCreate({ channel: trimmed, region, intervalSeconds, hint: hint.trim() });
    if (started) {
      setPreview(null);
    }
  };

  return (
    <form className="ocr-form card" onSubmit={handleSubmit}>
      <div className="ocr-form-row">
        <label className="ocr-field ocr-field-grow" htmlFor={channelId}>
          <span className="ocr-label">Twitch channel</span>
          <input
            id={channelId}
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

      {frameUrl ? (
        <>
          <p className="muted ocr-small ocr-step">
            {frameIsCurrent
              ? 'Drag on the frame to mark the region to read. Keep it tight around the text.'
              : 'This frame is from another channel. Grab a new frame to continue.'}
          </p>
          <RegionPicker imageUrl={frameUrl} region={region} onChange={handleRegion} />

          <div className="ocr-form-row">
            <label className="ocr-field" htmlFor={intervalId}>
              <span className="ocr-label">Check every (s)</span>
              <input
                id={intervalId}
                className="field ocr-interval"
                type="number"
                min={2}
                max={3600}
                step={1}
                value={interval}
                onChange={(event) => setIntervalSeconds(event.target.value)}
              />
            </label>
            <label className="ocr-field ocr-field-grow" htmlFor={hintId}>
              <span className="ocr-label">What the region shows (optional)</span>
              <input
                id={hintId}
                className="field"
                type="text"
                maxLength={500}
                autoComplete="off"
                placeholder="e.g. the opponent's channel name"
                value={hint}
                onChange={(event) => setHint(event.target.value)}
              />
            </label>
            <button
              type="button"
              className={`btn${isTesting ? ' is-busy' : ''}`}
              onClick={handleTest}
              disabled={!canTest}
              aria-busy={isTesting}
            >
              {isTesting ? 'Reading…' : 'Test OCR'}
            </button>
            <button
              type="submit"
              className={`btn btn-accent ocr-submit${isStarting ? ' is-busy' : ''}`}
              disabled={!canSubmit}
              aria-busy={isStarting}
            >
              {isStarting ? 'Starting…' : 'Start watch'}
            </button>
          </div>

          {preview ? (
            <div className="ocr-preview">
              <span className="ocr-label">
                Test read · {Math.round(preview.confidence * 100)}% confidence
              </span>
              {preview.text ? (
                <pre className="ocr-text">{preview.text}</pre>
              ) : (
                <p className="muted ocr-small">No text found in this region on the current frame.</p>
              )}
            </div>
          ) : null}
        </>
      ) : (
        <p className="muted ocr-small ocr-step">
          {canWatch
            ? 'Grab a frame from a channel that is live right now, then mark the region to read.'
            : 'Stream OCR is turned off in Settings. Existing readings stay listed below.'}
        </p>
      )}
    </form>
  );
}
