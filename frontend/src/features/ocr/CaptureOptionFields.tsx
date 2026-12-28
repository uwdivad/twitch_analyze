import React from 'react';

import type { OcrLiveSearchMode } from '../../types';
import type { CaptureFormValues } from './captureFormStorage';

type CaptureOptionFieldsProps = {
  values: CaptureFormValues;
  onChange: (patch: Partial<CaptureFormValues>) => void;
};

// The capture form's option rows: how long and how often to read, whose names to
// look up, the agent hint and auto-clipping.
export function CaptureOptionFields({ values, onChange }: CaptureOptionFieldsProps) {
  const minutesId = React.useId();
  const intervalId = React.useId();
  const streamerId = React.useId();
  const searchId = React.useId();
  const hintId = React.useId();
  const lookupsOff = values.liveSearch === 'off';

  return (
    <>
      <div className="ocr-form-row">
        <label className="ocr-field" htmlFor={minutesId}>
          <span className="ocr-label">Capture for (min)</span>
          <input
            id={minutesId}
            className="field ocr-interval"
            type="number"
            min={1}
            max={1440}
            step={1}
            value={values.minutes}
            onChange={(event) => onChange({ minutes: event.target.value })}
          />
        </label>
        <label className="ocr-field" htmlFor={intervalId}>
          <span className="ocr-label">Read every (s)</span>
          <input
            id={intervalId}
            className="field ocr-interval"
            type="number"
            min={1}
            max={60}
            step={1}
            value={values.interval}
            onChange={(event) => onChange({ interval: event.target.value })}
          />
        </label>
        <label className="ocr-field" htmlFor={streamerId}>
          <span className="ocr-label">Streamer's in-game name</span>
          <input
            id={streamerId}
            className="field"
            type="text"
            maxLength={50}
            autoComplete="off"
            spellCheck={false}
            placeholder="same as the channel"
            value={values.streamerName}
            onChange={(event) => onChange({ streamerName: event.target.value })}
          />
        </label>
        <label className="ocr-field" htmlFor={searchId}>
          <span className="ocr-label">Look up while capturing</span>
          <select
            id={searchId}
            className="field"
            value={values.liveSearch}
            onChange={(event) => onChange({ liveSearch: event.target.value as OcrLiveSearchMode })}
          >
            <option value="same_line">Names on the streamer's line</option>
            <option value="all">Every name read</option>
            <option value="off">Nothing</option>
          </select>
        </label>
      </div>

      <div className="ocr-form-row">
        <label className="ocr-field ocr-field-grow" htmlFor={hintId}>
          <span className="ocr-label">What the region shows (for the agent, optional)</span>
          <input
            id={hintId}
            className="field"
            type="text"
            maxLength={500}
            autoComplete="off"
            placeholder="e.g. Warzone kill feed and squad list: player names, often with a [clan] tag"
            value={values.hint}
            onChange={(event) => onChange({ hint: event.target.value })}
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
            checked={values.autoClip && !lookupsOff}
            disabled={lookupsOff}
            onChange={(event) => onChange({ autoClip: event.target.checked })}
          />
          Clip accounts found live in the same game
        </label>
      </div>
    </>
  );
}
