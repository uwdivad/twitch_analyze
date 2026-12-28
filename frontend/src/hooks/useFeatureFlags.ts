import React from 'react';

import { loadFeatures } from '../api/settings';
import type { FeatureFlags } from '../types';

// Until /api/features answers, assume everything is on (the backend still enforces flags).
const DEFAULT_FEATURES: FeatureFlags = {
  twitch_ingestion: true,
  summaries: true,
  transcription: true,
  vod_analysis: true,
  vod_labels: true,
  audio_capture: false,
  ocr: true,
  stream_status: true
};

// Loads the backend feature flags once. The setter lets the Settings page push
// the flags it gets back from a save without another request.
export function useFeatureFlags(): [FeatureFlags, (features: FeatureFlags) => void] {
  const [features, setFeatures] = React.useState<FeatureFlags>(DEFAULT_FEATURES);

  React.useEffect(() => {
    let cancelled = false;
    loadFeatures()
      .then((next) => {
        if (!cancelled) {
          setFeatures(next);
        }
      })
      .catch(() => {
        // Fail soft: keep the defaults; gated endpoints still answer 403 when off.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return [features, setFeatures];
}
