import React from 'react';

import { PollStalledNotice } from '../shared/PollStalledNotice';
import { CaptureDetail } from './CaptureDetail';
import { CaptureList } from './CaptureList';
import type { UseOcrCaptures } from './useOcrCaptures';

type OcrCapturePanelProps = {
  captures: UseOcrCaptures;
  canWatch: boolean;
};

// Everything under the capture form: the list of captures and the one that is open.
export function OcrCapturePanel({ captures, canWatch }: OcrCapturePanelProps) {
  const handleStop = React.useCallback((captureId: string) => void captures.stop(captureId), [captures.stop]);
  const handleDelete = React.useCallback((captureId: string) => void captures.remove(captureId), [captures.remove]);

  return (
    <>
      {captures.error ? (
        <div className="ocr-error" role="alert">
          {captures.error}
        </div>
      ) : null}
      <PollStalledNotice poll={captures.poll} className="ocr-error" />

      <CaptureList
        captures={captures.captures}
        openId={captures.selected?.capture_id ?? null}
        busyIds={captures.busyIds}
        onOpen={captures.select}
        onStop={handleStop}
        onDelete={handleDelete}
      />

      {captures.selected ? <CaptureDetail capture={captures.selected} captures={captures} canWatch={canWatch} /> : null}
    </>
  );
}
