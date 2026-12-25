import React from 'react';

import type { OcrRegion } from '../../types';

// Smallest region the backend accepts (fraction of the frame per side).
const MIN_SIDE = 0.01;

type RegionPickerProps = {
  imageUrl: string;
  region: OcrRegion | null;
  onChange: (region: OcrRegion | null) => void;
  // A second rectangle shown for reference only (the capture's other region).
  secondary?: OcrRegion | null;
  // Colors the active rectangle: the match-number region is drawn in the warning color.
  tone?: 'region' | 'gate';
};

function clamp01(value: number): number {
  return Math.min(1, Math.max(0, value));
}

function round4(value: number): number {
  return Math.round(value * 10_000) / 10_000;
}

function boxStyle(region: OcrRegion): React.CSSProperties {
  return {
    left: `${region.x * 100}%`,
    top: `${region.y * 100}%`,
    width: `${region.w * 100}%`,
    height: `${region.h * 100}%`
  };
}

const ARROWS: Record<string, [number, number]> = {
  ArrowLeft: [-1, 0],
  ArrowRight: [1, 0],
  ArrowUp: [0, -1],
  ArrowDown: [0, 1]
};

// A snapshot frame with a drag-to-draw rectangle. The region is reported as fractions
// of the frame, so it stays valid whatever resolution the stream is sampled at.
// With the picker focused, the arrow keys move the region one frame pixel at a time
// and Shift + arrows move its bottom-right corner (resize).
export function RegionPicker({ imageUrl, region, onChange, secondary = null, tone = 'region' }: RegionPickerProps) {
  const surfaceRef = React.useRef<HTMLDivElement | null>(null);
  const imageRef = React.useRef<HTMLImageElement | null>(null);
  const anchorRef = React.useRef<{ x: number; y: number } | null>(null);
  const [draft, setDraft] = React.useState<OcrRegion | null>(null);

  const pointFromEvent = (event: React.PointerEvent<HTMLDivElement>) => {
    const rect = surfaceRef.current?.getBoundingClientRect();
    if (!rect || rect.width === 0 || rect.height === 0) {
      return null;
    }
    return {
      x: clamp01((event.clientX - rect.left) / rect.width),
      y: clamp01((event.clientY - rect.top) / rect.height)
    };
  };

  const regionFromPoints = (a: { x: number; y: number }, b: { x: number; y: number }): OcrRegion => ({
    x: round4(Math.min(a.x, b.x)),
    y: round4(Math.min(a.y, b.y)),
    w: round4(Math.abs(a.x - b.x)),
    h: round4(Math.abs(a.y - b.y))
  });

  const handlePointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) {
      return;
    }
    const point = pointFromEvent(event);
    if (!point) {
      return;
    }
    event.preventDefault();
    event.currentTarget.focus();
    event.currentTarget.setPointerCapture(event.pointerId);
    anchorRef.current = point;
    setDraft({ x: point.x, y: point.y, w: 0, h: 0 });
  };

  const handlePointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    const anchor = anchorRef.current;
    const point = pointFromEvent(event);
    if (anchor && point) {
      setDraft(regionFromPoints(anchor, point));
    }
  };

  const finish = (event: React.PointerEvent<HTMLDivElement>, commit: boolean) => {
    const anchor = anchorRef.current;
    anchorRef.current = null;
    setDraft(null);
    if (!anchor || !commit) {
      return;
    }
    const point = pointFromEvent(event);
    if (!point) {
      return;
    }
    const next = regionFromPoints(anchor, point);
    // A click without a drag clears nothing: keep the previous region.
    if (next.w >= MIN_SIDE && next.h >= MIN_SIDE) {
      onChange(next);
    }
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const arrow = ARROWS[event.key];
    if (!arrow || !region) {
      return;
    }
    event.preventDefault();
    const image = imageRef.current;
    // One pixel of the frame itself, not of the scaled-down picture on the page.
    const stepX = arrow[0] / (image?.naturalWidth || 1920);
    const stepY = arrow[1] / (image?.naturalHeight || 1080);
    if (event.shiftKey) {
      onChange({
        ...region,
        w: round4(Math.min(1 - region.x, Math.max(MIN_SIDE, region.w + stepX))),
        h: round4(Math.min(1 - region.y, Math.max(MIN_SIDE, region.h + stepY)))
      });
    } else {
      onChange({
        ...region,
        x: round4(Math.min(1 - region.w, Math.max(0, region.x + stepX))),
        y: round4(Math.min(1 - region.h, Math.max(0, region.y + stepY)))
      });
    }
  };

  const shown = draft ?? region;

  return (
    <div
      ref={surfaceRef}
      className="ocr-picker"
      tabIndex={0}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={(event) => finish(event, true)}
      onPointerCancel={(event) => finish(event, false)}
      onKeyDown={handleKeyDown}
      role="application"
      aria-label="Stream frame. Drag to draw the region. Arrow keys move it, Shift plus arrow keys resize it."
    >
      <img ref={imageRef} className="ocr-picker-image" src={imageUrl} alt="" draggable={false} />
      {secondary ? <div className={`ocr-picker-secondary is-${tone === 'gate' ? 'region' : 'gate'}`} style={boxStyle(secondary)} /> : null}
      {shown ? <div className={`ocr-picker-region is-${tone}`} style={boxStyle(shown)} /> : null}
    </div>
  );
}
