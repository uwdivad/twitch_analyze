import React from 'react';

import { formatPercent } from '../shared/format';

// The pieces the watch form and the capture form have in common.

type ChannelGrabRowProps = {
  channel: string;
  onChannelChange: (channel: string) => void;
  hasFrame: boolean;
  isGrabbing: boolean;
  canGrab: boolean;
  onGrab: () => void;
};

// First row of both forms: the channel input and the "Grab frame" button.
export function ChannelGrabRow({ channel, onChannelChange, hasFrame, isGrabbing, canGrab, onGrab }: ChannelGrabRowProps) {
  const channelId = React.useId();
  return (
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
          onChange={(event) => onChannelChange(event.target.value)}
        />
      </label>
      <button
        type="button"
        className={`btn${isGrabbing ? ' is-busy' : ''}`}
        onClick={onGrab}
        disabled={!canGrab}
        aria-busy={isGrabbing}
      >
        {isGrabbing ? 'Grabbing…' : hasFrame ? 'Grab a new frame' : 'Grab frame'}
      </button>
    </div>
  );
}

export function FormError({ message }: { message: string }) {
  return message ? (
    <div className="ocr-error" role="alert">
      {message}
    </div>
  ) : null;
}

type TestReadResultProps = {
  confidence: number;
  text: string;
};

// What a "Test OCR" / "Test read" sample found in the region.
export function TestReadResult({ confidence, text }: TestReadResultProps) {
  return (
    <>
      <span className="ocr-label">Test read · {formatPercent(confidence)} confidence</span>
      {text ? (
        <pre className="ocr-text">{text}</pre>
      ) : (
        <p className="muted ocr-small">No text found in this region on the current frame.</p>
      )}
    </>
  );
}
