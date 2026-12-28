import React from 'react';

import {
  createCapture,
  deleteCapture,
  loadCaptureAnalysis,
  loadCaptureDetail,
  loadCaptures,
  runCaptureAgent,
  searchCaptureNames,
  stopCapture,
  type NewCapture
} from '../../api/ocr';
import type { OcrCapture, OcrCaptureAnalysis, OcrCaptureLogEntry } from '../../types';
import { errorMessage } from '../shared/errors';
import { useIdSet } from '../shared/useIdSet';
import { usePollWhile, type PollStatus } from '../shared/usePollWhile';
import { writeStoredChannel } from './ocrStorage';

const POLL_INTERVAL_MS = 2000;
const LOG_ROWS = 60;

export function isCaptureActive(capture: OcrCapture): boolean {
  return capture.status === 'starting' || capture.status === 'waiting' || capture.status === 'reading';
}

// Still changing on the backend: sampling, or a search/agent step in the background.
function isCaptureBusy(capture: OcrCapture): boolean {
  return isCaptureActive(capture) || capture.search_running || capture.agent_status === 'pending';
}

export type UseOcrCaptures = {
  captures: OcrCapture[];
  selected: OcrCapture | null;
  log: OcrCaptureLogEntry[];
  analysis: OcrCaptureAnalysis | null;
  isAnalyzing: boolean;
  isStarting: boolean;
  busyIds: ReadonlySet<string>;
  error: string;
  // The polling loop: whether it gave up, and how to restart it.
  poll: PollStatus;
  select: (captureId: string | null) => void;
  create: (capture: NewCapture) => Promise<boolean>;
  stop: (captureId: string) => Promise<void>;
  remove: (captureId: string) => Promise<void>;
  search: (captureId: string, onlySameLine: boolean) => Promise<void>;
  askAgent: (captureId: string) => Promise<void>;
  refreshAnalysis: () => void;
};

export function useOcrCaptures(): UseOcrCaptures {
  const [captures, setCaptures] = React.useState<OcrCapture[]>([]);
  const [selectedId, setSelectedId] = React.useState<string | null>(null);
  const [log, setLog] = React.useState<OcrCaptureLogEntry[]>([]);
  const [analysis, setAnalysis] = React.useState<OcrCaptureAnalysis | null>(null);
  const [isAnalyzing, setIsAnalyzing] = React.useState(false);
  const [isStarting, setIsStarting] = React.useState(false);
  const [busyIds, markBusy] = useIdSet();
  const [error, setError] = React.useState('');
  const selectedRef = React.useRef<string | null>(null);
  selectedRef.current = selectedId;

  const putCapture = React.useCallback((capture: OcrCapture) => {
    setCaptures((current) =>
      current.some((item) => item.capture_id === capture.capture_id)
        ? current.map((item) => (item.capture_id === capture.capture_id ? capture : item))
        : [capture, ...current]
    );
  }, []);

  // The list, plus the newest log rows of the open capture.
  const refresh = React.useCallback(async () => {
    const openId = selectedRef.current;
    const [nextCaptures, detail] = await Promise.all([
      loadCaptures(),
      openId ? loadCaptureDetail(openId, LOG_ROWS).catch(() => null) : Promise.resolve(null)
    ]);
    setCaptures(nextCaptures);
    if (detail && selectedRef.current === detail.capture.capture_id) {
      setLog(detail.log);
    }
  }, []);

  const loadAnalysis = React.useCallback(async (captureId: string) => {
    setIsAnalyzing(true);
    try {
      const next = await loadCaptureAnalysis(captureId);
      if (selectedRef.current === captureId) {
        setAnalysis(next);
      }
    } catch (err) {
      if (selectedRef.current === captureId) {
        setError(errorMessage(err, 'Failed to load the capture analysis'));
      }
    } finally {
      setIsAnalyzing(false);
    }
  }, []);

  React.useEffect(() => {
    refresh().catch((err) => setError(errorMessage(err, 'Failed to load captures')));
  }, [refresh]);

  const select = React.useCallback(
    (captureId: string | null) => {
      selectedRef.current = captureId;
      setSelectedId(captureId);
      setLog([]);
      setAnalysis(null);
      if (captureId) {
        refresh().catch(() => undefined);
        void loadAnalysis(captureId);
      }
    },
    [loadAnalysis, refresh]
  );

  const selected = captures.find((capture) => capture.capture_id === selectedId) ?? null;

  // Recompute the analysis once the open capture stops sampling: it is then final.
  const selectedActive = selected ? isCaptureActive(selected) : false;
  const wasActiveRef = React.useRef(false);
  React.useEffect(() => {
    if (wasActiveRef.current && !selectedActive && selectedId) {
      void loadAnalysis(selectedId);
    }
    wasActiveRef.current = selectedActive;
  }, [selectedActive, selectedId, loadAnalysis]);

  // Runs one row action: marks the row busy, and stores the capture the backend returns.
  const act = React.useCallback(
    async (captureId: string, fallback: string, action: () => Promise<OcrCapture | void>) => {
      markBusy(captureId, true);
      setError('');
      try {
        const capture = await action();
        if (capture) {
          putCapture(capture);
        }
      } catch (err) {
        setError(errorMessage(err, fallback));
      } finally {
        markBusy(captureId, false);
      }
    },
    [markBusy, putCapture]
  );

  const create = React.useCallback(
    async (capture: NewCapture) => {
      if (isStarting) {
        return false;
      }
      setIsStarting(true);
      setError('');
      try {
        const started = await createCapture(capture);
        writeStoredChannel(capture.channel);
        putCapture(started);
        select(started.capture_id);
        return true;
      } catch (err) {
        setError(errorMessage(err, 'Failed to start the capture'));
        return false;
      } finally {
        setIsStarting(false);
      }
    },
    [isStarting, putCapture, select]
  );

  const stop = React.useCallback(
    (captureId: string) => act(captureId, 'Failed to stop the capture', () => stopCapture(captureId)),
    [act]
  );

  const remove = React.useCallback(
    (captureId: string) =>
      act(captureId, 'Failed to delete the capture', async () => {
        await deleteCapture(captureId);
        setCaptures((current) => current.filter((item) => item.capture_id !== captureId));
        if (selectedRef.current === captureId) {
          select(null);
        }
      }),
    [act, select]
  );

  const search = React.useCallback(
    (captureId: string, onlySameLine: boolean) =>
      act(captureId, 'Failed to start the account search', () => searchCaptureNames(captureId, onlySameLine)),
    [act]
  );

  const askAgent = React.useCallback(
    (captureId: string) => act(captureId, 'Failed to start the agent', () => runCaptureAgent(captureId)),
    [act]
  );

  const refreshAnalysis = React.useCallback(() => {
    if (selectedRef.current) {
      void loadAnalysis(selectedRef.current);
    }
  }, [loadAnalysis]);

  // Poll while anything is still changing, keyed on the busy id set so counter updates
  // do not restart the loop.
  const busyKey = captures
    .filter(isCaptureBusy)
    .map((capture) => capture.capture_id)
    .sort()
    .join(',');

  const poll = usePollWhile(busyKey, {
    intervalMs: POLL_INTERVAL_MS,
    poll: refresh,
    // One last read so the final state (finished, search done) is shown.
    onStop: () => {
      refresh().catch(() => undefined);
    }
  });

  return {
    captures,
    selected,
    log,
    analysis,
    isAnalyzing,
    isStarting,
    busyIds,
    error,
    poll,
    select,
    create,
    stop,
    remove,
    search,
    askAgent,
    refreshAnalysis
  };
}
