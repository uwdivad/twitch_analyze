import React from 'react';

import { createWatch, deleteWatch, loadReadings, loadWatches, setWatchEnabled, type NewWatch } from '../../api/ocr';
import type { OcrReading, OcrWatchState } from '../../types';
import { errorMessage } from '../shared/errors';
import { useIdSet } from '../shared/useIdSet';
import { usePollWhile, type PollStatus } from '../shared/usePollWhile';
import { writeStoredChannel } from './ocrStorage';

const POLL_INTERVAL_MS = 3000;
const READING_LIMIT = 50;

// A watch that is running but reading nothing new answers every poll with the same
// data. Keeping the previous array then lets the memoized lists skip the render.
function keepIfUnchanged<T>(next: T): (current: T) => T {
  return (current) => (JSON.stringify(current) === JSON.stringify(next) ? current : next);
}

export type UseOcrWatches = {
  watches: OcrWatchState[];
  readings: OcrReading[];
  isStarting: boolean;
  busyIds: ReadonlySet<string>;
  error: string;
  // The polling loop: whether it gave up, and how to restart it.
  poll: PollStatus;
  create: (watch: NewWatch) => Promise<boolean>;
  setEnabled: (watchId: string, enabled: boolean) => Promise<void>;
  remove: (watchId: string) => Promise<void>;
};

export function useOcrWatches(): UseOcrWatches {
  const [watches, setWatches] = React.useState<OcrWatchState[]>([]);
  const [readings, setReadings] = React.useState<OcrReading[]>([]);
  const [isStarting, setIsStarting] = React.useState(false);
  const [busyIds, markBusy] = useIdSet();
  const [error, setError] = React.useState('');

  const refresh = React.useCallback(async () => {
    const [nextWatches, nextReadings] = await Promise.all([loadWatches(), loadReadings(READING_LIMIT)]);
    setWatches(keepIfUnchanged(nextWatches));
    setReadings(keepIfUnchanged(nextReadings));
  }, []);

  React.useEffect(() => {
    refresh().catch((err) => setError(errorMessage(err, 'Failed to load OCR watches')));
  }, [refresh]);

  const create = React.useCallback(
    async (watch: NewWatch) => {
      if (isStarting) {
        return false;
      }
      setIsStarting(true);
      setError('');
      try {
        const state = await createWatch(watch);
        writeStoredChannel(watch.channel);
        setWatches((current) => [state, ...current.filter((item) => item.watch.watch_id !== state.watch.watch_id)]);
        return true;
      } catch (err) {
        setError(errorMessage(err, 'Failed to start the watch'));
        return false;
      } finally {
        setIsStarting(false);
      }
    },
    [isStarting]
  );

  const setEnabled = React.useCallback(
    async (watchId: string, enabled: boolean) => {
      markBusy(watchId, true);
      setError('');
      try {
        const state = await setWatchEnabled(watchId, enabled);
        setWatches((current) => current.map((item) => (item.watch.watch_id === watchId ? state : item)));
      } catch (err) {
        setError(errorMessage(err, 'Failed to update the watch'));
      } finally {
        markBusy(watchId, false);
      }
    },
    [markBusy]
  );

  const remove = React.useCallback(
    async (watchId: string) => {
      markBusy(watchId, true);
      setError('');
      try {
        await deleteWatch(watchId);
        setWatches((current) => current.filter((item) => item.watch.watch_id !== watchId));
      } catch (err) {
        setError(errorMessage(err, 'Failed to delete the watch'));
      } finally {
        markBusy(watchId, false);
      }
    },
    [markBusy]
  );

  // Poll while any watch is running, keyed on the enabled id set so status updates do
  // not restart the loop.
  const activeKey = watches
    .filter((state) => state.watch.enabled)
    .map((state) => state.watch.watch_id)
    .sort()
    .join(',');

  const poll = usePollWhile(activeKey, { intervalMs: POLL_INTERVAL_MS, poll: refresh });

  return { watches, readings, isStarting, busyIds, error, poll, create, setEnabled, remove };
}
