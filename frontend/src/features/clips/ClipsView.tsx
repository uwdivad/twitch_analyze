import React from 'react';

import type { ClipMode } from '../../types';
import { PollStalledNotice } from '../shared/PollStalledNotice';
import { ClipForm } from './ClipForm';
import { ClipRow } from './ClipRow';
import { readStoredChannel, useClipJobs } from './useClipJobs';
import './clips.css';

// Memoized: App re-renders on every live-feed flush, and ClipsView takes no props.
export const ClipsView = React.memo(function ClipsView() {
  const clips = useClipJobs();
  const initialChannel = React.useMemo(readStoredChannel, []);

  const handleCreate = React.useCallback(
    (channel: string, durationMinutes: number, platform: 'twitch', mode: ClipMode) => {
      void clips.create(channel, durationMinutes, platform, mode);
    },
    [clips.create]
  );

  const handleDelete = React.useCallback(
    (jobId: string) => {
      void clips.remove(jobId);
    },
    [clips.remove]
  );

  return (
    <section className="clips-view">
      <header className="clips-hero">
        <h1>
          Clips <span className="muted">save the last few minutes of a live stream</span>
        </h1>
        <p className="muted clips-intro">
          Enter a channel that is live right now. The backend finds the VOD Twitch is recording for that stream and
          saves its last 5, 10 or 15 minutes as an MP4 you can download here. "Clip now" instead saves everything the
          live stream has buffered at that moment (about 30 seconds on Twitch) and needs no VOD.
        </p>
      </header>

      <ClipForm initialChannel={initialChannel} isStarting={clips.isStarting} onCreate={handleCreate} />

      {clips.error ? (
        <div className="clips-error" role="alert">
          {clips.error}
        </div>
      ) : null}
      <PollStalledNotice poll={clips.poll} className="clips-error" />

      <div className="clips-list card">
        <div className="clips-card-heading card-heading">
          <h3>Clips</h3>
          <span className="muted">{clips.jobs.length} total</span>
        </div>
        {clips.jobs.length === 0 ? (
          <p className="clips-empty muted">No clips yet. Saved clips stay listed here until you delete them.</p>
        ) : (
          <ul className="clips-rows">
            {clips.jobs.map((job) => (
              <ClipRow key={job.job_id} job={job} isDeleting={clips.deletingIds.has(job.job_id)} onDelete={handleDelete} />
            ))}
          </ul>
        )}
      </div>
    </section>
  );
});
