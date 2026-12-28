import type { OcrLiveSearchMode, OcrRegion } from '../../types';
import { readStorage, writeStorage } from '../shared/storage';

// Remembers the regions and options between visits, so a layout is drawn once.
const FORM_STORAGE_KEY = 'twitch-analyze-ocr-capture-form';

// Where the standard Warzone layout prints the match ID (same default as the backend).
const DEFAULT_GATE_REGION: OcrRegion = { x: 0, y: 0.955, w: 0.16, h: 0.045 };

// Everything the capture form remembers. The number inputs stay strings, as typed.
export type CaptureFormValues = {
  region: OcrRegion | null;
  gateRegion: OcrRegion;
  onlyDuringMatch: boolean;
  minutes: string;
  interval: string;
  streamerName: string;
  liveSearch: OcrLiveSearchMode;
  hint: string;
  autoClip: boolean;
};

const DEFAULTS: CaptureFormValues = {
  region: null,
  gateRegion: DEFAULT_GATE_REGION,
  onlyDuringMatch: true,
  minutes: '5',
  interval: '1',
  streamerName: '',
  liveSearch: 'same_line',
  hint: '',
  autoClip: false
};

function isRegion(value: unknown): value is OcrRegion {
  if (!value || typeof value !== 'object') {
    return false;
  }
  const region = value as Record<string, unknown>;
  return ['x', 'y', 'w', 'h'].every((key) => typeof region[key] === 'number' && Number.isFinite(region[key]));
}

export function readCaptureForm(): CaptureFormValues {
  try {
    const parsed: unknown = JSON.parse(readStorage('local', FORM_STORAGE_KEY) ?? 'null');
    if (!parsed || typeof parsed !== 'object') {
      return DEFAULTS;
    }
    const saved = parsed as Partial<CaptureFormValues>;
    return {
      ...DEFAULTS,
      ...saved,
      region: isRegion(saved.region) ? saved.region : null,
      gateRegion: isRegion(saved.gateRegion) ? saved.gateRegion : DEFAULT_GATE_REGION,
      autoClip: saved.autoClip === true
    };
  } catch {
    return DEFAULTS;
  }
}

export function writeCaptureForm(values: CaptureFormValues): void {
  // Listed one by one so the stored shape is exactly these keys.
  const { region, gateRegion, onlyDuringMatch, minutes, interval, streamerName, liveSearch, hint, autoClip } = values;
  writeStorage(
    'local',
    FORM_STORAGE_KEY,
    JSON.stringify({ region, gateRegion, onlyDuringMatch, minutes, interval, streamerName, liveSearch, hint, autoClip })
  );
}
