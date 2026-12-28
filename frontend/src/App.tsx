import React from 'react';

import { preloadSummaryMarkdown } from './components/SummaryPanel';
import { Topbar } from './components/Topbar';
import { ViewErrorBoundary } from './components/ViewErrorBoundary';
import { LiveView } from './features/live/LiveView';
import { useLiveDashboard } from './features/live/useLiveDashboard';
import { useTranscriptionJob } from './features/live/useTranscriptionJob';
import { useFeatureFlags } from './hooks/useFeatureFlags';
import { useHashView } from './hooks/useHashView';
import { usePreferences } from './hooks/usePreferences';
import { useTheme } from './hooks/useTheme';

// Every view except Live is its own chunk (JS and CSS), so the Live dashboard
// loads without them. The view files export memoized named components.
const loadVodView = () => import('./features/vod/VodView').then((module) => ({ default: module.VodView }));
const loadClipsView = () => import('./features/clips/ClipsView').then((module) => ({ default: module.ClipsView }));
const loadStreamsView = () =>
  import('./features/streams/StreamsView').then((module) => ({ default: module.StreamsView }));
const loadOcrView = () => import('./features/ocr/OcrView').then((module) => ({ default: module.OcrView }));
const loadSettingsView = () =>
  import('./features/settings/SettingsView').then((module) => ({ default: module.SettingsView }));

const VodView = React.lazy(loadVodView);
const ClipsView = React.lazy(loadClipsView);
const StreamsView = React.lazy(loadStreamsView);
const OcrView = React.lazy(loadOcrView);
const SettingsView = React.lazy(loadSettingsView);

const LAZY_CHUNK_LOADERS = [
  loadVodView,
  loadClipsView,
  loadStreamsView,
  loadOcrView,
  loadSettingsView,
  preloadSummaryMarkdown
];
const PRELOAD_FALLBACK_DELAY_MS = 2000;

// Fetch the lazy chunks once the browser is idle, so the first switch to a view
// is instant and still works if the server goes away after the page has loaded.
function usePreloadLazyChunks() {
  React.useEffect(() => {
    const preload = () => {
      for (const load of LAZY_CHUNK_LOADERS) {
        // Not fatal here: opening the view imports it again and reports a failure.
        load().catch(() => undefined);
      }
    };
    if (typeof window.requestIdleCallback === 'function') {
      const handle = window.requestIdleCallback(preload, { timeout: PRELOAD_FALLBACK_DELAY_MS });
      return () => window.cancelIdleCallback(handle);
    }
    const timer = window.setTimeout(preload, PRELOAD_FALLBACK_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, []);
}

// The shell: topbar plus the active view. It also owns everything that has to
// outlive a view switch (preferences, theme, feature flags, and the Live
// dashboard's stream and polling), so it re-renders on every live-message flush;
// that is why the other views are memoized.
export function App() {
  const [view, setView] = useHashView();
  // The topbar follows `view` at once; the body follows a deferred copy so that a
  // view whose chunk is still loading leaves the current view on screen instead
  // of flashing the empty Suspense fallback.
  const bodyView = React.useDeferredValue(view);
  const { theme, setTheme, toggleTheme } = useTheme();
  const [preferences, setPreference, resetPreferences] = usePreferences();
  const [features, setFeatures] = useFeatureFlags();
  const dashboard = useLiveDashboard(preferences);
  const transcription = useTranscriptionJob();
  usePreloadLazyChunks();

  return (
    <div className="app">
      <Topbar
        socketState={dashboard.socketState}
        view={view}
        onViewChange={setView}
        theme={theme}
        onToggleTheme={toggleTheme}
      />

      {/* Only the body switches: a view is unmounted when another one is opened. */}
      <main className="shell">
        {/* Mounted once around every view: a boundary created together with a
            lazy view would show its fallback instead of holding the old view. */}
        <React.Suspense fallback={null}>
          {bodyView === 'live' ? (
            <LiveView
              dashboard={dashboard}
              transcription={transcription}
              preferences={preferences}
              onPreferenceChange={setPreference}
              canSummarize={features.summaries}
              canTranscribe={features.transcription}
            />
          ) : (
            <ViewErrorBoundary key={bodyView}>
              {bodyView === 'settings' ? (
                <SettingsView
                  preferences={preferences}
                  onPreferenceChange={setPreference}
                  onResetPreferences={resetPreferences}
                  theme={theme}
                  onThemeChange={setTheme}
                  onFeaturesChange={setFeatures}
                />
              ) : bodyView === 'vods' ? (
                <VodView canAnalyze={features.vod_analysis} canLabel={features.vod_labels} />
              ) : bodyView === 'clips' ? (
                <ClipsView />
              ) : bodyView === 'streams' ? (
                <StreamsView enabled={features.stream_status} />
              ) : (
                <OcrView canWatch={features.ocr} />
              )}
            </ViewErrorBoundary>
          )}
        </React.Suspense>
      </main>
    </div>
  );
}
