import React from 'react';

import { loadTranscriptionJob, startTranscription } from '../../api/client';
import type { TranscriptionJob } from '../../types';

const JOB_POLL_INTERVAL_MS = 5000;

export type TranscriptionJobState = {
  job: TranscriptionJob | null;
  isStarting: boolean;
  error: string;
  start: (channel: string, durationMinutes: number) => void;
};

// Starts a timed transcription and polls the job while it is running.
export function useTranscriptionJob(): TranscriptionJobState {
  const [job, setJob] = React.useState<TranscriptionJob | null>(null);
  const [isStarting, setIsStarting] = React.useState<boolean>(false);
  const [error, setError] = React.useState<string>('');

  const start = React.useCallback(async (channel: string, durationMinutes: number) => {
    if (isStarting) {
      return;
    }

    setIsStarting(true);
    try {
      setError('');
      setJob(await startTranscription(channel, durationMinutes));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to start transcription');
    } finally {
      setIsStarting(false);
    }
  }, [isStarting]);

  React.useEffect(() => {
    if (!job || job.status !== 'running') {
      return;
    }

    const interval = window.setInterval(async () => {
      try {
        setJob(await loadTranscriptionJob(job.job_id));
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Failed to refresh transcription status');
      }
    }, JOB_POLL_INTERVAL_MS);
    return () => window.clearInterval(interval);
  }, [job]);

  return { job, isStarting, error, start };
}
