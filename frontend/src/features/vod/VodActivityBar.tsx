import React from 'react';

import type { VodActivity, VodActivityBucket, VodPeak } from '../../types';
import { formatOffset } from '../../utils/format';
import {
  activityDuration,
  BARS_BOTTOM,
  BARS_TOP,
  buildBarPaths,
  buildTicks,
  HEIGHT,
  LABEL_BASELINE,
  MARKER_TIP,
  MARKER_TOP,
  placePeakMarkers,
  secondsToX,
  TICK_LABEL_BASELINE,
  type PeakMarker
} from './activityGeometry';
import { useElementWidth } from './useElementWidth';
import { peakTitle } from './vodFormat';

type VodActivityBarProps = {
  activity: VodActivity | null;
  peaks: VodPeak[];
  currentTime: number;
  durationSeconds: number;
  onSeek: (seconds: number) => void;
};

// Used for clamping until the tooltip has been measured once.
const TOOLTIP_FALLBACK_WIDTH = 240;

type Hover = { x: number; bucket: VodActivityBucket };

type PeakMarkersProps = {
  markers: PeakMarker[];
  onSeek: (seconds: number) => void;
  // The bucket tooltip is hidden while the pointer is over a marker.
  onHoverClear: () => void;
};

// Memoized: the bar re-renders on every playhead tick and pointer move, the markers
// only change with the peaks or the width.
const PeakMarkers = React.memo(function PeakMarkers({ markers, onSeek, onHoverClear }: PeakMarkersProps) {
  return (
    <>
      {markers.map(({ peak, x, label }) => {
        const fullLabel = `${peakTitle(peak)} · ${formatOffset(peak.start_seconds)}`;
        const seek = () => onSeek(peak.start_seconds);
        return (
          <g
            key={peak.peak_id}
            className="vod-peak-marker"
            role="button"
            tabIndex={0}
            aria-label={`Seek to peak: ${fullLabel}`}
            onClick={(event) => {
              // Do not also seek to the clicked position on the strip.
              event.stopPropagation();
              seek();
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault();
                seek();
              }
            }}
            onMouseMove={(event) => event.stopPropagation()}
            onMouseEnter={onHoverClear}
          >
            <title>{fullLabel}</title>
            <rect x={x - 6} y={0} width={12} height={BARS_BOTTOM} className="vod-peak-hit" />
            <line x1={x} x2={x} y1={MARKER_TIP} y2={BARS_BOTTOM} className="vod-peak-line" />
            <path d={`M${x - 4},${MARKER_TOP}H${x + 4}L${x},${MARKER_TIP}Z`} className="vod-peak-flag" />
            {label ? (
              <text
                x={label.anchor === 'start' ? x - 2 : x + 2}
                y={LABEL_BASELINE}
                textAnchor={label.anchor}
                className="vod-peak-text"
              >
                {label.text}
              </text>
            ) : null}
          </g>
        );
      })}
    </>
  );
});

// The chat-activity strip under the player: one bar per bucket, a flag per peak, a
// time axis and the playhead. Clicking anywhere seeks the player.
export function VodActivityBar({ activity, peaks, currentTime, durationSeconds, onSeek }: VodActivityBarProps) {
  const [wrapperRef, width] = useElementWidth<HTMLDivElement>();
  const [hover, setHover] = React.useState<Hover | null>(null);
  const tooltipRef = React.useRef<HTMLDivElement | null>(null);
  const [tooltipWidth, setTooltipWidth] = React.useState(TOOLTIP_FALLBACK_WIDTH);

  // Measure the tooltip after each hover change so it can be clamped inside the bar.
  React.useLayoutEffect(() => {
    const measured = tooltipRef.current?.offsetWidth;
    if (measured && measured !== tooltipWidth) {
      setTooltipWidth(measured);
    }
  }, [hover, tooltipWidth]);

  // The tooltip is centred on `left` (translateX(-50%)); keep it fully inside.
  const tooltipLeft = (x: number) => {
    const half = tooltipWidth / 2;
    return width <= tooltipWidth ? width / 2 : Math.min(Math.max(x, half), width - half);
  };

  const bucketSeconds = activity?.bucket_seconds ?? 0;
  const duration = React.useMemo(() => activityDuration(activity, durationSeconds), [activity, durationSeconds]);
  const slotPx = (bucketSeconds / duration) * width;

  const bucketByIndex = React.useMemo(() => {
    const map = new Map<number, VodActivityBucket>();
    activity?.buckets.forEach((bucket) => map.set(bucket.index, bucket));
    return map;
  }, [activity]);

  const bars = React.useMemo(() => buildBarPaths(activity, peaks, duration, width), [activity, peaks, duration, width]);
  const ticks = React.useMemo(() => buildTicks(duration, width), [duration, width]);
  const markers = React.useMemo(() => placePeakMarkers(peaks, duration, width), [peaks, duration, width]);

  const clearHover = React.useCallback(() => setHover(null), []);

  const secondsAt = (clientX: number, svg: SVGSVGElement): number => {
    const rect = svg.getBoundingClientRect();
    const x = Math.min(Math.max(clientX - rect.left, 0), width);
    return width > 0 ? (x / width) * duration : 0;
  };

  const handleMove = (event: React.MouseEvent<SVGSVGElement>) => {
    if (!activity || bucketSeconds <= 0) {
      return;
    }
    const index = Math.floor(secondsAt(event.clientX, event.currentTarget) / bucketSeconds);
    // Buckets without messages are not in the response.
    const bucket = bucketByIndex.get(index) ?? {
      index,
      offset_seconds: index * bucketSeconds,
      message_count: 0,
      unique_chatter_count: 0
    };
    setHover({ x: secondsToX(bucket.offset_seconds + bucketSeconds / 2, duration, width), bucket });
  };

  const handleClick = (event: React.MouseEvent<SVGSVGElement>) => {
    onSeek(secondsAt(event.clientX, event.currentTarget));
  };

  const playheadX = secondsToX(currentTime, duration, width);
  const ariaLabel = `Chat activity across ${formatOffset(duration)} of VOD, ${peaks.length} ${
    peaks.length === 1 ? 'peak' : 'peaks'
  } marked. Click to seek.`;

  return (
    <div ref={wrapperRef} className="vod-activity">
      {width > 0 ? (
        <svg
          className="vod-activity-svg"
          width={width}
          height={HEIGHT}
          viewBox={`0 0 ${width} ${HEIGHT}`}
          role="group"
          aria-label={ariaLabel}
          onMouseMove={handleMove}
          onMouseLeave={clearHover}
          onClick={handleClick}
        >
          {/* Hit area so the whole strip is clickable, not only the bars. */}
          <rect x={0} y={0} width={width} height={HEIGHT} className="vod-activity-hit" />
          <line x1={0} x2={width} y1={BARS_BOTTOM + 0.5} y2={BARS_BOTTOM + 0.5} className="vod-activity-baseline" />

          {bars ? (
            <>
              <path d={bars.normal} className="vod-bar" />
              <path d={bars.highlighted} className="vod-bar is-peak" />
            </>
          ) : null}

          {hover ? (
            <rect
              x={Math.max(0, hover.x - Math.max(2, slotPx / 2))}
              y={BARS_TOP}
              width={Math.max(4, slotPx)}
              height={BARS_BOTTOM - BARS_TOP}
              className="vod-activity-hover"
            />
          ) : null}

          {ticks.map((tick) => (
            <g key={tick.seconds} className="vod-tick">
              <line x1={tick.x + 0.5} x2={tick.x + 0.5} y1={BARS_BOTTOM} y2={BARS_BOTTOM + 4} />
              <text x={tick.x} y={TICK_LABEL_BASELINE} textAnchor={tick.anchor}>
                {formatOffset(tick.seconds)}
              </text>
            </g>
          ))}

          <PeakMarkers markers={markers} onSeek={onSeek} onHoverClear={clearHover} />

          <line
            x1={playheadX}
            x2={playheadX}
            y1={MARKER_TOP}
            y2={BARS_BOTTOM + 4}
            className="vod-playhead"
            pointerEvents="none"
          />
        </svg>
      ) : null}

      {!activity ? <div className="vod-activity-skeleton skeleton" aria-hidden="true" /> : null}

      {hover ? (
        <div
          ref={tooltipRef}
          className="vod-activity-tooltip tooltip-card"
          style={{ left: tooltipLeft(hover.x) }}
          role="status"
        >
          <span className="vod-mono">{formatOffset(hover.bucket.offset_seconds)}</span>
          {' · '}
          {hover.bucket.message_count.toLocaleString()} msgs
          {' · '}
          {hover.bucket.unique_chatter_count.toLocaleString()} chatters
        </div>
      ) : null}
    </div>
  );
}
