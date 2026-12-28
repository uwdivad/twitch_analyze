import React from 'react';

// A set of ids held in state, e.g. the rows that have a request in flight.
// The setter is stable.
export function useIdSet(): [ReadonlySet<string>, (id: string, present: boolean) => void] {
  const [ids, setIds] = React.useState<ReadonlySet<string>>(() => new Set());

  const setPresent = React.useCallback((id: string, present: boolean) => {
    setIds((current) => {
      const next = new Set(current);
      if (present) {
        next.add(id);
      } else {
        next.delete(id);
      }
      return next;
    });
  }, []);

  return [ids, setPresent];
}
