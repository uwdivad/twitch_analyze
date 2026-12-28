import React from 'react';

import type { AppView } from '../types';

function viewFromHash(hash: string): AppView {
  const view = hash.replace(/^#/, '');
  return view === 'vods' || view === 'clips' || view === 'streams' || view === 'ocr' || view === 'settings'
    ? view
    : 'live';
}

// The active view lives in location.hash (#live / #vods / #clips / #streams / #ocr / #settings) so it
// survives reloads and works with back/forward.
export function useHashView(): [AppView, (view: AppView) => void] {
  const [view, setViewState] = React.useState<AppView>(() => viewFromHash(window.location.hash));

  React.useEffect(() => {
    const handleHashChange = () => setViewState(viewFromHash(window.location.hash));
    window.addEventListener('hashchange', handleHashChange);
    return () => window.removeEventListener('hashchange', handleHashChange);
  }, []);

  const setView = React.useCallback((next: AppView) => {
    if (viewFromHash(window.location.hash) !== next) {
      window.location.hash = next;
    }
    setViewState(next);
  }, []);

  return [view, setView];
}
