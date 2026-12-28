import React from 'react';

import { vodExportUrl } from '../../api/vods';
import type { VodAnalysis } from '../../types';
import { VodRecentList } from './VodRecentList';

const BUCKET_OPTIONS = [5, 10, 15, 30, 60, 120, 300];

function Stat({ label, value }: { label: string; value: number }) {
  return (
    <div className="stat vod-stat">
      <span className="vod-stat-label">{label}</span>
      <strong className="vod-stat-value">{value.toLocaleString()}</strong>
    </div>
  );
}

type BucketSelectProps = {
  analysis: VodAnalysis;
  selected: number;
  onChange: (seconds: number) => void;
};

function BucketSelect({ analysis, selected, onChange }: BucketSelectProps) {
  // Sizes below this would produce more than ~3600 buckets; the backend rejects or clamps them.
  const minBucketSeconds = Math.ceil((analysis.duration_seconds ?? 0) / 3600);
  // The backend may answer with a size that is not in the list (a clamped one).
  const options =
    selected && !BUCKET_OPTIONS.includes(selected) ? [...BUCKET_OPTIONS, selected].sort((a, b) => a - b) : BUCKET_OPTIONS;

  return (
    <label className="vod-side-field">
      <span className="vod-stat-label">Bucket size</span>
      <select className="field" value={selected || ''} onChange={(event) => onChange(Number(event.target.value))}>
        {options.map((seconds) => (
          <option key={seconds} value={seconds} disabled={seconds < minBucketSeconds}>
            {seconds < 60 ? `${seconds} s` : `${seconds / 60} min`}
            {seconds === analysis.bucket_seconds ? ' (default)' : ''}
          </option>
        ))}
      </select>
    </label>
  );
}

type VodSidePanelProps = {
  analysis: VodAnalysis;
  // The histogram bucket size on screen; 0 while none is known yet.
  selectedBucket: number;
  // False while the AI labeling feature flag is off.
  canLabel: boolean;
  isLabeling: boolean;
  recent: VodAnalysis[];
  onBucketChange: (seconds: number) => void;
  onLabel: () => Promise<void>;
  onOpen: (videoId: string) => Promise<void>;
};

// The column beside the peak list: totals, bucket size, AI labeling, exports and
// the recent analyses. Memoized: VodView re-renders on every playhead tick.
export const VodSidePanel = React.memo(function VodSidePanel({
  analysis,
  selectedBucket,
  canLabel,
  isLabeling,
  recent,
  onBucketChange,
  onLabel,
  onOpen
}: VodSidePanelProps) {
  return (
    <aside className="vod-side card">
      <div className="vod-stats">
        <Stat label="Messages" value={analysis.message_count} />
        <Stat label="Unique chatters" value={analysis.unique_chatter_count} />
        <Stat label="Peaks" value={analysis.peaks.length} />
      </div>

      <BucketSelect analysis={analysis} selected={selectedBucket} onChange={onBucketChange} />

      {canLabel ? (
        <div className="vod-label-action">
          <button
            type="button"
            className={`btn btn-primary${isLabeling ? ' is-busy' : ''}`}
            onClick={() => void onLabel()}
            disabled={isLabeling || analysis.peaks.length === 0 || analysis.status !== 'completed'}
            aria-busy={isLabeling}
          >
            {isLabeling ? 'Labeling…' : 'Label peaks with AI'}
          </button>
          {analysis.label_model ? <span className="muted vod-small">Labeled by {analysis.label_model}</span> : null}
        </div>
      ) : null}

      <div className="vod-export">
        <span className="vod-stat-label">Export</span>
        <div className="vod-export-actions">
          <a
            className="btn"
            href={vodExportUrl(analysis.video_id, 'json', selectedBucket)}
            download
            title="Analysis, peaks and activity at the selected bucket size"
          >
            JSON
          </a>
          <a className="btn" href={vodExportUrl(analysis.video_id, 'csv')} download title="One row per peak, for spreadsheets">
            Peaks CSV
          </a>
        </div>
      </div>

      <VodRecentList recent={recent} activeId={analysis.video_id} onOpen={onOpen} />
    </aside>
  );
});
