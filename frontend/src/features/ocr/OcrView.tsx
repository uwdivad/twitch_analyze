import React from 'react';

import { Segmented } from '../../components/ui/Segmented';
import { PollStalledNotice } from '../shared/PollStalledNotice';
import { OcrCaptureForm } from './OcrCaptureForm';
import { OcrCapturePanel } from './OcrCapturePanel';
import { OcrReadingList } from './OcrReadingList';
import { OcrWatchForm } from './OcrWatchForm';
import { OcrWatchList } from './OcrWatchList';
import { readStoredChannel, readStoredMode, writeStoredMode, type OcrMode } from './ocrStorage';
import { useOcrCaptures } from './useOcrCaptures';
import { useOcrWatches } from './useOcrWatches';
import './ocr.css';

type OcrViewProps = {
  // False while the Stream OCR feature flag is off: nothing new can be started.
  canWatch: boolean;
};

const MODE_OPTIONS: ReadonlyArray<{ value: OcrMode; label: string }> = [
  { value: 'watch', label: 'Watches' },
  { value: 'capture', label: 'Feed capture' }
];

const MODE_INTRO: Record<OcrMode, string> = {
  watch:
    'Mark a region of a live stream. The backend reads the text there every few seconds, saves it when it changes, and asks an AI agent to look up any channels it names on Twitch, Kick and YouTube.',
  capture:
    'Read a region of a live stream every second for a set time and keep every sample, for text that scrolls such as a kill feed. Player names read next to the streamer are looked up on Twitch, Kick and YouTube while the capture runs.'
};

// Memoized: App re-renders on every live-feed flush.
export const OcrView = React.memo(function OcrView({ canWatch }: OcrViewProps) {
  // Both hooks stay mounted whichever tab is open, so each keeps polling its own work.
  const ocr = useOcrWatches();
  const captures = useOcrCaptures();
  const initialChannel = React.useMemo(readStoredChannel, []);
  const [mode, setMode] = React.useState<OcrMode>(readStoredMode);

  const handleMode = React.useCallback((next: OcrMode) => {
    setMode(next);
    writeStoredMode(next);
  }, []);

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
        <p className="muted ocr-intro">{MODE_INTRO[mode]}</p>
        <Segmented options={MODE_OPTIONS} value={mode} onChange={handleMode} ariaLabel="OCR mode" className="ocr-mode" />
      </header>

      {mode === 'capture' ? (
        <>
          <OcrCaptureForm
            initialChannel={initialChannel}
            canWatch={canWatch}
            isStarting={captures.isStarting}
            onCreate={captures.create}
          />
          <OcrCapturePanel captures={captures} canWatch={canWatch} />
        </>
      ) : (
        <>
          <OcrWatchForm initialChannel={initialChannel} canWatch={canWatch} isStarting={ocr.isStarting} onCreate={ocr.create} />

          {ocr.error ? (
            <div className="ocr-error" role="alert">
              {ocr.error}
            </div>
          ) : null}
          <PollStalledNotice poll={ocr.poll} className="ocr-error" />

          <OcrWatchList
            watches={ocr.watches}
            busyIds={ocr.busyIds}
            canWatch={canWatch}
            onToggle={handleToggle}
            onDelete={handleDelete}
          />
          <OcrReadingList readings={ocr.readings} />
        </>
      )}
    </section>
  );
});
