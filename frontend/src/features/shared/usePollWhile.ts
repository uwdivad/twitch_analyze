import React from 'react';

import { errorMessage } from './errors';

// Consecutive failed polls before the loop gives up.
const MAX_POLL_FAILURES = 5;

type PollOptions = {
  intervalMs: number;
  // One poll. `isStale()` turns true once this loop has been stopped, for polls that
  // must not apply a late answer.
  poll: (isStale: () => boolean) => Promise<void>;
  // Called when the loop is stopped (the key changed or the component unmounted).
  onStop?: () => void;
};

export type PollStatus = {
  // Why the loop gave up after repeated failures; '' while it is running or idle.
  stalledMessage: string;
  // Starts the loop again after it gave up, with one poll straight away.
  retry: () => void;
};

// Polls while `activeKey` is non-empty: the first poll runs one interval after the key
// is set, and each next one is scheduled only after the previous request settles, so
// requests never overlap. The loop restarts only when the key changes, so callers key
// it on the ids of whatever is still active and progress updates leave it running.
//
// After MAX_POLL_FAILURES failures in a row the loop stops and `stalledMessage` says
// why; `retry` starts it again. Show both with `PollStalledNotice`.
export function usePollWhile(activeKey: string, options: PollOptions): PollStatus {
  // The loop always calls the latest callbacks without restarting for them.
  const optionsRef = React.useRef(options);
  optionsRef.current = options;

  const [stalledMessage, setStalledMessage] = React.useState('');
  // Bumped by `retry` to run the effect again for the same key.
  const [attempt, setAttempt] = React.useState(0);
  const pollNowRef = React.useRef(false);

  React.useEffect(() => {
    setStalledMessage('');
    if (!activeKey) {
      return;
    }

    let disposed = false;
    let timer: number | null = null;
    let failures = 0;
    const isStale = () => disposed;

    const tick = async () => {
      timer = null;
      try {
        await optionsRef.current.poll(isStale);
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
          setStalledMessage(`Lost contact with the backend: ${errorMessage(err, 'request failed')}`);
          return;
        }
      }
      timer = window.setTimeout(tick, optionsRef.current.intervalMs);
    };

    const firstDelayMs = pollNowRef.current ? 0 : optionsRef.current.intervalMs;
    pollNowRef.current = false;
    timer = window.setTimeout(tick, firstDelayMs);

    return () => {
      disposed = true;
      if (timer !== null) {
        window.clearTimeout(timer);
      }
      optionsRef.current.onStop?.();
    };
  }, [activeKey, attempt]);

  const retry = React.useCallback(() => {
    pollNowRef.current = true;
    setAttempt((current) => current + 1);
  }, []);

  return React.useMemo(() => ({ stalledMessage, retry }), [stalledMessage, retry]);
}
