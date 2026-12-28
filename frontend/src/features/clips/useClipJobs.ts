import React from 'react';

import { createClip, deleteClip, loadClips } from '../../api/clips';
import type { ClipJob, ClipJobStatus, ClipMode, ClipPlatform } from '../../types';
import { errorMessage } from '../shared/errors';
import { readStorage, writeStorage } from '../shared/storage';
import { useIdSet } from '../shared/useIdSet';
import { usePollWhile, type PollStatus } from '../shared/usePollWhile';

const POLL_INTERVAL_MS = 2000;
const LIST_LIMIT = 50;
// Remembers the last channel typed so a reload or view switch keeps it.
const CHANNEL_STORAGE_KEY = 'twitch-analyze-clip-channel';

const ACTIVE_STATUSES: ReadonlySet<ClipJobStatus> = new Set(['queued', 'resolving', 'downloading']);

export function isActiveClipStatus(status: string | null | undefined): boolean {
  return !!status && ACTIVE_STATUSES.has(status as ClipJobStatus);
}

export function readStoredChannel(): string {
  return readStorage('local', CHANNEL_STORAGE_KEY) ?? '';
}

export type UseClipJobs = {
  jobs: ClipJob[];
  isStarting: boolean;
  deletingIds: ReadonlySet<string>;
  error: string;
  // The job polling loop: whether it gave up, and how to restart it.
  poll: PollStatus;
  create: (channel: string, durationMinutes: number, platform?: ClipPlatform, mode?: ClipMode) => Promise<void>;
  remove: (jobId: string) => Promise<void>;
};

export function useClipJobs(): UseClipJobs {
  const [jobs, setJobs] = React.useState<ClipJob[]>([]);
  const [isStarting, setIsStarting] = React.useState(false);
  const [deletingIds, markDeleting] = useIdSet();
  const [error, setError] = React.useState('');

  React.useEffect(() => {
    loadClips(LIST_LIMIT)
      .then(setJobs)
      .catch((err) => setError(errorMessage(err, 'Failed to load clips')));
  }, []);

  const create = React.useCallback(
    async (channel: string, durationMinutes: number, platform: ClipPlatform = 'twitch', mode: ClipMode = 'vod') => {
      const trimmed = channel.trim();
      if (!trimmed || isStarting) {
        return;
      }
      setIsStarting(true);
      setError('');
      try {
        const job = await createClip(trimmed, durationMinutes, platform, mode);
        writeStorage('local', CHANNEL_STORAGE_KEY, trimmed);
        setJobs((current) => [job, ...current.filter((item) => item.job_id !== job.job_id)]);
      } catch (err) {
        setError(errorMessage(err, 'Failed to start the clip'));
      } finally {
        setIsStarting(false);
      }
    },
    [isStarting]
  );

  const remove = React.useCallback(
    async (jobId: string) => {
      markDeleting(jobId, true);
      setError('');
      try {
        await deleteClip(jobId);
        setJobs((current) => current.filter((item) => item.job_id !== jobId));
      } catch (err) {
        setError(errorMessage(err, 'Failed to delete the clip'));
      } finally {
        markDeleting(jobId, false);
      }
    },
    [markDeleting]
  );

  // Poll while any job is active, keyed on the active id set so progress updates do
  // not restart the loop.
  const activeKey = jobs
    .filter((job) => isActiveClipStatus(job.status))
    .map((job) => job.job_id)
    .sort()
    .join(',');

  const poll = usePollWhile(activeKey, {
    intervalMs: POLL_INTERVAL_MS,
    poll: async (isStale) => {
      const next = await loadClips(LIST_LIMIT);
      if (!isStale()) {
        setJobs(next);
      }
    }
  });

  return { jobs, isStarting, deletingIds, error, poll, create, remove };
}
