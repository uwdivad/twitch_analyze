import type { VodAnalysisJob } from '../../types';
import { formatOffset } from '../../utils/format';

// The status line for a running job, and how far along it is (null: unknown).
function jobProgress(job: VodAnalysisJob): { text: string; ratio: number | null } {
  switch (job.status) {
    case 'queued':
      return { text: 'queued: waiting for a free worker…', ratio: null };
    case 'fetching': {
      const ratio = job.duration_seconds > 0 ? job.last_offset_seconds / job.duration_seconds : null;
      return {
        text: `fetching: fetched ${job.fetched_comments.toLocaleString()} comments · ${formatOffset(
          job.last_offset_seconds
        )} / ${formatOffset(job.duration_seconds)}`,
        ratio
      };
    }
    case 'ingesting':
      return {
        text: `ingesting: stored ${job.stored_comments.toLocaleString()} / ${job.fetched_comments.toLocaleString()}`,
        ratio: job.fetched_comments > 0 ? job.stored_comments / job.fetched_comments : null
      };
    case 'analyzing':
      return { text: 'analyzing: detecting peaks…', ratio: null };
    default:
      return { text: job.status, ratio: null };
  }
}

type VodJobStatusProps = {
  // A job that is still running.
  job: VodAnalysisJob;
};

// Progress card shown while a VOD is being fetched, ingested and analyzed.
export function VodJobStatus({ job }: VodJobStatusProps) {
  const { text, ratio } = jobProgress(job);
  return (
    <div className="vod-status card" role="status" aria-live="polite">
      <div className="vod-status-line">
        <span className="vod-status-dot" aria-hidden="true" />
        <span className="vod-mono">{text}</span>
      </div>
      <div
        className={`vod-progress${ratio === null ? ' is-indeterminate' : ''}`}
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={ratio === null ? undefined : Math.round(Math.min(1, ratio) * 100)}
      >
        <div
          className="vod-progress-fill"
          style={ratio === null ? undefined : { width: `${Math.min(1, Math.max(0, ratio)) * 100}%` }}
        />
      </div>
      {job.detail ? <p className="vod-status-detail muted">{job.detail}</p> : null}
    </div>
  );
}
