import { clipDownloadUrl } from '../../api/clips';
import type { ClipJob } from '../../types';
import { formatOffset } from '../../utils/format';
import { formatDayTime } from '../shared/format';
import { isActiveClipStatus } from './useClipJobs';

function formatBytes(bytes: number): string {
  if (bytes >= 1_000_000_000) {
    return `${(bytes / 1_000_000_000).toFixed(2)} GB`;
  }
  if (bytes >= 1_000_000) {
    return `${(bytes / 1_000_000).toFixed(1)} MB`;
  }
  return `${Math.max(1, Math.round(bytes / 1000))} kB`;
}

function statusLabel(job: ClipJob): string {
  switch (job.status) {
    case 'queued':
      return 'queued';
    case 'resolving':
      return job.mode === 'live' ? 'finding stream' : 'finding VOD';
    case 'downloading':
      return 'downloading';
    case 'completed':
      return 'saved';
    case 'failed':
      return 'failed';
    default:
      return job.status;
  }
}

// Download progress as 0..1, or null while it cannot be measured yet.
function progressRatio(job: ClipJob): number | null {
  if (job.status !== 'downloading' || job.clip_duration_seconds <= 0) {
    return null;
  }
  return Math.min(1, Math.max(0, job.downloaded_seconds / job.clip_duration_seconds));
}

// The "title · origin · what was saved · size · when" line under the row heading.
function metaLine(job: ClipJob): string {
  const meta: string[] = [];
  if (job.video_title) {
    meta.push(job.video_title);
  }
  if (job.origin) {
    meta.push(job.origin);
  }
  const hasLiveWindow = job.mode === 'live' && job.clip_duration_seconds > 0;
  if (hasLiveWindow) {
    meta.push(`${Math.round(job.clip_duration_seconds)} s up to ${formatDayTime(job.clip_ended_at ?? job.started_at)}`);
  } else if (job.clip_end_seconds > 0) {
    meta.push(`${formatOffset(job.clip_start_seconds)} – ${formatOffset(job.clip_end_seconds)} of the VOD`);
  }
  if (job.status === 'completed' && job.file_size_bytes > 0) {
    meta.push(formatBytes(job.file_size_bytes));
  }
  const when = formatDayTime(job.started_at);
  // A live-buffer clip already shows when it ends.
  if (when && !hasLiveWindow) {
    meta.push(when);
  }
  return meta.join(' · ');
}

type ClipRowProps = {
  job: ClipJob;
  isDeleting: boolean;
  onDelete: (jobId: string) => void;
};

export function ClipRow({ job, isDeleting, onDelete }: ClipRowProps) {
  const active = isActiveClipStatus(job.status);
  const ratio = progressRatio(job);
  const meta = metaLine(job);

  return (
    <li className={`clips-row${active ? ' is-active' : ''}`}>
      <div className="clips-row-main">
        <div className="clips-row-head">
          <span className="clips-row-channel">{job.channel_display_name || job.channel_login}</span>
          <span className={`pill pill-sm clips-status is-${job.status}`}>
            {active ? <span className="clips-status-dot" aria-hidden="true" /> : null}
            {statusLabel(job)}
          </span>
          <span className="muted clips-small">
            {job.mode === 'live' ? 'live buffer' : `last ${Math.round(job.requested_seconds / 60)} min`}
          </span>
        </div>
        {meta ? <p className="muted clips-small clips-row-meta">{meta}</p> : null}
        {active ? (
          <>
            <div
              className={`clips-progress${ratio === null ? ' is-indeterminate' : ''}`}
              role="progressbar"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={ratio === null ? undefined : Math.round(ratio * 100)}
            >
              <div className="clips-progress-fill" style={ratio === null ? undefined : { width: `${ratio * 100}%` }} />
            </div>
            {job.detail ? (
              <p className="muted clips-small clips-mono">
                {job.detail}
                {ratio !== null
                  ? ` · ${formatOffset(job.downloaded_seconds)} / ${formatOffset(job.clip_duration_seconds)}`
                  : ''}
              </p>
            ) : null}
          </>
        ) : null}
        {job.status === 'failed' ? (
          <p className="clips-row-error" role="alert">
            {job.error || job.detail || 'Clip failed'}
          </p>
        ) : null}
      </div>
      <div className="clips-row-actions">
        {job.status === 'completed' ? (
          <a className="btn btn-primary btn-sm" href={clipDownloadUrl(job.job_id)} download={job.file_name || undefined}>
            Download
          </a>
        ) : null}
        <button
          type="button"
          className={`btn btn-ghost btn-sm${isDeleting ? ' is-busy' : ''}`}
          onClick={() => onDelete(job.job_id)}
          disabled={isDeleting}
          aria-busy={isDeleting}
        >
          {active ? 'Cancel' : 'Delete'}
        </button>
      </div>
    </li>
  );
}
