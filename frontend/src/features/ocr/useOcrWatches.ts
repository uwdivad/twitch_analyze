import React from 'react';

import { createWatch, deleteWatch, loadReadings, loadWatches, setWatchEnabled, type NewWatch } from '../../api/ocr';
import type { OcrReading, OcrWatchState } from '../../types';

const POLL_INTERVAL_MS = 3000;
const MAX_POLL_FAILURES = 5;
const READING_LIMIT = 50;
// Remembers the last channel typed so a reload or view switch keeps it.
const CHANNEL_STORAGE_KEY = 'twitch-analyze-ocr-channel';

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

export function readStoredChannel(): string {
  try {
    return window.localStorage.getItem(CHANNEL_STORAGE_KEY) ?? '';
  } catch {
    return '';
  }
}

export function writeStoredChannel(channel: string): void {
  try {
    window.localStorage.setItem(CHANNEL_STORAGE_KEY, channel);
  } catch {
    // Storage can be unavailable (private mode, blocked site data); persistence is a convenience.
  }
}

export type UseOcrWatches = {
  watches: OcrWatchState[];
  readings: OcrReading[];
  isStarting: boolean;
  busyIds: ReadonlySet<string>;
  error: string;
  create: (watch: NewWatch) => Promise<boolean>;
  setEnabled: (watchId: string, enabled: boolean) => Promise<void>;
  remove: (watchId: string) => Promise<void>;
};

export function useOcrWatches(): UseOcrWatches {
  const [watches, setWatches] = React.useState<OcrWatchState[]>([]);
  const [readings, setReadings] = React.useState<OcrReading[]>([]);
  const [isStarting, setIsStarting] = React.useState(false);
  const [busyIds, setBusyIds] = React.useState<ReadonlySet<string>>(() => new Set());
  const [error, setError] = React.useState('');

  const refresh = React.useCallback(async () => {
    const [nextWatches, nextReadings] = await Promise.all([loadWatches(), loadReadings(READING_LIMIT)]);
    setWatches(nextWatches);
    setReadings(nextReadings);
  }, []);

  React.useEffect(() => {
    refresh().catch((err) => setError(errorMessage(err, 'Failed to load OCR watches')));
  }, [refresh]);

  const markBusy = React.useCallback((watchId: string, busy: boolean) => {
    setBusyIds((current) => {
      const next = new Set(current);
      if (busy) {
        next.add(watchId);
      } else {
        next.delete(watchId);
      }
      return next;
    });
  }, []);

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

  // Poll while any watch is running. Each poll is scheduled only after the previous
  // request settles, so requests never overlap. Keyed on the enabled id set so status
  // updates do not restart the loop.
  const activeKey = watches
    .filter((state) => state.watch.enabled)
    .map((state) => state.watch.watch_id)
    .sort()
    .join(',');

  React.useEffect(() => {
    if (!activeKey) {
      return;
    }

    let disposed = false;
    let timer: number | null = null;
    let failures = 0;

    const poll = async () => {
      timer = null;
      try {
        await refresh();
        if (disposed) {
          return;
        }
        failures = 0;
      } catch (err) {
        if (disposed) {
          return;
        }
        failures += 1;
        if (failures >= MAX_POLL_FAILURES) {
          setError(`Lost contact with the backend: ${errorMessage(err, 'request failed')}`);
          return;
        }
      }
      if (!disposed) {
        timer = window.setTimeout(poll, POLL_INTERVAL_MS);
      }
    };

    timer = window.setTimeout(poll, POLL_INTERVAL_MS);

    return () => {
      disposed = true;
      if (timer !== null) {
        window.clearTimeout(timer);
      }
    };
  }, [activeKey, refresh]);

  return { watches, readings, isStarting, busyIds, error, create, setEnabled, remove };
}
