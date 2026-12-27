import React from 'react';

import { loadCaptureFrame } from '../../api/ocr';
import type { OcrCapture, OcrCaptureFrame } from '../../types';
import { isCaptureActive } from './useOcrCaptures';

// How many past frames' text stays listed under the current one.
const HISTORY_ROWS = 12;
// Only data URLs made by the backend are put into <img src>.
const IMAGE_PREFIX = 'data:image/jpeg;base64,';

function clock(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? ''
    : new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }).format(date);
}

type CaptureLiveViewProps = {
  capture: OcrCapture;
};

// Side by side: the frame the backend scanned last, and the text read in that same
// frame. Both come from one response, so the picture and the text always belong together.
export function CaptureLiveView({ capture }: CaptureLiveViewProps) {
  const [frame, setFrame] = React.useState<OcrCaptureFrame | null>(null);
  const [history, setHistory] = React.useState<OcrCaptureFrame[]>([]);
  const [loaded, setLoaded] = React.useState(false);
  const frameRef = React.useRef<OcrCaptureFrame | null>(null);
  const shownIdRef = React.useRef('');
  const captureId = capture.capture_id;
  const active = isCaptureActive(capture);
  // The stream cannot deliver frames faster than the capture samples them.
  const pollMs = Math.max(1000, capture.interval_seconds * 1000);

  React.useEffect(() => {
    let disposed = false;
    let timer: number | null = null;
    if (shownIdRef.current !== captureId) {
      // Another capture was opened: start clean. (A capture finishing keeps its last frame.)
      shownIdRef.current = captureId;
      frameRef.current = null;
      setFrame(null);
      setHistory([]);
      setLoaded(false);
    }

    const poll = async () => {
      timer = null;
      try {
        const next = await loadCaptureFrame(captureId);
        if (disposed) {
          return;
        }
        setLoaded(true);
        if (next && next.image.startsWith(IMAGE_PREFIX)) {
          const current = frameRef.current;
          if (!current || current.seq !== next.seq) {
            if (current && !current.skipped && current.lines.length > 0) {
              // Keep the text only: holding every past picture would grow without bound.
              setHistory((rows) => [{ ...current, image: '' }, ...rows].slice(0, HISTORY_ROWS));
            }
            frameRef.current = next;
            setFrame(next);
          }
        }
      } catch {
        // A missed poll just leaves the last frame up; the next one catches up.
      }
      if (!disposed && active) {
        timer = window.setTimeout(poll, pollMs);
      }
    };

    void poll();

    return () => {
      disposed = true;
      if (timer !== null) {
        window.clearTimeout(timer);
      }
    };
  }, [captureId, active, pollMs]);

  if (!frame) {
    if (!loaded || !active) {
      // Finished captures loaded after a restart have no frame to show.
      return null;
    }
    return (
      <section className="ocr-section">
        <h4>Live view</h4>
        <p className="ocr-empty muted">Waiting for the first frame from the stream…</p>
      </section>
    );
  }

  const caption = frame.skipped
    ? `${clock(frame.at)} · not read: no match number on screen`
    : `${clock(frame.at)} · sample #${frame.n} · ${Math.round(frame.confidence * 100)}% confidence`;

  return (
    <section className="ocr-section">
      <h4>
        {active ? 'Live view' : 'Last frame'}
        <span className="muted ocr-small">
          {active ? 'the frame being scanned and the text read in it' : 'the last frame scanned and the text read in it'}
        </span>
      </h4>
      <div className="ocr-live">
        <figure className="ocr-live-frame">
          <img src={frame.image} alt={frame.skipped ? 'Stream frame, not read' : 'Stream region that was scanned'} />
          <figcaption className="muted ocr-small">
            {frame.skipped ? 'Region and match-number area' : 'Scanned region'} · {caption}
          </figcaption>
        </figure>
        <div className="ocr-live-text" aria-live="off">
          <span className="ocr-label">Text read in this frame</span>
          {frame.skipped ? (
            <p className="muted ocr-small ocr-row-line">
              Nothing: frames are skipped until the match number shows in its area.
            </p>
          ) : frame.lines.length > 0 ? (
            <ol className="ocr-live-lines">
              {frame.lines.map((line, index) => (
                <li key={index}>{line}</li>
              ))}
            </ol>
          ) : (
            <p className="muted ocr-small ocr-row-line">No text found in this frame.</p>
          )}
          {history.length > 0 ? (
            <>
              <span className="ocr-label">Earlier frames</span>
              <ul className="ocr-live-history">
                {history.map((row) => (
                  <li key={row.seq}>
                    <span className="muted">{clock(row.at)} #{row.n}</span> {row.lines.join(' / ')}
                  </li>
                ))}
              </ul>
            </>
          ) : null}
        </div>
      </div>
    </section>
  );
}
