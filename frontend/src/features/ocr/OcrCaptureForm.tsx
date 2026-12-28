import React from 'react';

import { previewCapture, type NewCapture } from '../../api/ocr';
import { Segmented } from '../../components/ui/Segmented';
import type { OcrCapturePreview, OcrRegion } from '../../types';
import { errorMessage } from '../shared/errors';
import { CaptureOptionFields } from './CaptureOptionFields';
import { readCaptureForm, writeCaptureForm, type CaptureFormValues } from './captureFormStorage';
import { ChannelGrabRow, FormError, TestReadResult } from './OcrFormParts';
import { RegionPicker } from './RegionPicker';
import { useFrameGrab } from './useFrameGrab';

type OcrCaptureFormProps = {
  initialChannel: string;
  canWatch: boolean;
  isStarting: boolean;
  onCreate: (capture: NewCapture) => Promise<boolean>;
};

const GATE_DEFAULTS = { min_digits: 15, interval_seconds: 10, misses: 3 };

// Which of the two rectangles a drag on the frame draws.
type Target = 'region' | 'gate';

const TARGET_OPTIONS: ReadonlyArray<{ value: Target; label: string }> = [
  { value: 'region', label: 'Region to read' },
  { value: 'gate', label: 'Match number' }
];

function describe(region: OcrRegion): string {
  return `x ${region.x.toFixed(4)} · y ${region.y.toFixed(4)} · w ${region.w.toFixed(4)} · h ${region.h.toFixed(4)}`;
}

function CapturePreviewResult({ preview }: { preview: OcrCapturePreview }) {
  return (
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
      <TestReadResult confidence={preview.region.confidence} text={preview.region.text} />
    </div>
  );
}

export function OcrCaptureForm({ initialChannel, canWatch, isStarting, onCreate }: OcrCaptureFormProps) {
  const [channel, setChannel] = React.useState(initialChannel);
  const frame = useFrameGrab();
  // The regions and options, remembered between visits.
  const [values, setValues] = React.useState<CaptureFormValues>(readCaptureForm);
  const [target, setTarget] = React.useState<Target>('region');
  const [preview, setPreview] = React.useState<OcrCapturePreview | null>(null);
  const [isTesting, setIsTesting] = React.useState(false);
  const [error, setError] = React.useState('');

  React.useEffect(() => {
    writeCaptureForm(values);
  }, [values]);

  const update = React.useCallback((patch: Partial<CaptureFormValues>) => {
    setValues((current) => ({ ...current, ...patch }));
  }, []);

  const { frameUrl, isGrabbing } = frame;
  const { region, gateRegion, onlyDuringMatch } = values;
  const trimmed = channel.trim();
  const minutesValue = Number(values.minutes);
  const intervalValue = Number(values.interval);
  const minutesValid = Number.isInteger(minutesValue) && minutesValue >= 1 && minutesValue <= 1440;
  const intervalValid = Number.isInteger(intervalValue) && intervalValue >= 1 && intervalValue <= 60;
  const gate = onlyDuringMatch ? { region: gateRegion, ...GATE_DEFAULTS } : null;
  const ready = canWatch && trimmed.length > 0 && region !== null;
  const canGrab = canWatch && trimmed.length > 0 && !isGrabbing;
  const canTest = ready && !isTesting;
  const canSubmit = ready && minutesValid && intervalValid && !isStarting;
  // Without the match gate there is only one rectangle to draw.
  const drawing: Target = onlyDuringMatch ? target : 'region';

  const handleGrab = async () => {
    if (!canGrab) {
      return;
    }
    setError('');
    try {
      await frame.grab(trimmed);
    } catch (err) {
      setError(errorMessage(err, 'Failed to grab a frame'));
    }
  };

  const handleDrawn = (next: OcrRegion | null) => {
    if (!next) {
      return;
    }
    update(drawing === 'gate' ? { gateRegion: next } : { region: next });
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
      streamerName: values.streamerName.trim(),
      liveSearch: values.liveSearch,
      hint: values.hint.trim(),
      autoClip: values.autoClip && values.liveSearch !== 'off'
    });
    if (started) {
      setPreview(null);
    }
  };

  return (
    <form className="ocr-form card" onSubmit={handleSubmit}>
      <ChannelGrabRow
        channel={channel}
        onChannelChange={setChannel}
        hasFrame={frameUrl !== ''}
        isGrabbing={isGrabbing}
        canGrab={canGrab}
        onGrab={handleGrab}
      />

      <FormError message={error} />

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

          <CaptureOptionFields values={values} onChange={update} />

          <div className="ocr-form-row ocr-form-row-center">
            <label className="check">
              <input
                type="checkbox"
                checked={onlyDuringMatch}
                onChange={(event) => {
                  update({ onlyDuringMatch: event.target.checked });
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

      {preview ? <CapturePreviewResult preview={preview} /> : null}
    </form>
  );
}
