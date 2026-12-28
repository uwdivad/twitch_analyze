import React from 'react';

import { errorMessage } from './errors';

// Consecutive failed polls before the loop gives up.
const MAX_POLL_FAILURES = 5;

type PollOptions = {
  intervalMs: number;
  // One poll. `isStale()` turns true once this loop has been stopped, for polls that
  // must not apply a late answer.
  poll: (isStale: () => boolean) => Promise<void>;
  // Called once with a message when the loop gives up after repeated failures.
  onGiveUp: (message: string) => void;
  // Called when the loop is stopped (the key changed or the component unmounted).
  onStop?: () => void;
};

// Polls while `activeKey` is non-empty: the first poll runs one interval after the key
// is set, and each next one is scheduled only after the previous request settles, so
// requests never overlap. The loop restarts only when the key changes, so callers key
// it on the ids of whatever is still active and progress updates leave it running.
export function usePollWhile(activeKey: string, options: PollOptions): void {
  // The loop always calls the latest callbacks without restarting for them.
  const optionsRef = React.useRef(options);
  optionsRef.current = options;

  React.useEffect(() => {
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
          optionsRef.current.onGiveUp(`Lost contact with the backend: ${errorMessage(err, 'request failed')}`);
          return;
        }
      }
      timer = window.setTimeout(tick, optionsRef.current.intervalMs);
    };

    timer = window.setTimeout(tick, optionsRef.current.intervalMs);

    return () => {
      disposed = true;
      if (timer !== null) {
        window.clearTimeout(timer);
      }
      optionsRef.current.onStop?.();
    };
  }, [activeKey]);
}
