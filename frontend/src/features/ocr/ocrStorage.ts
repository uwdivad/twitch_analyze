import { readStorage, writeStorage } from '../shared/storage';

// The last channel typed, shared by the watch form and the capture form so a reload or
// view switch keeps it.
const CHANNEL_STORAGE_KEY = 'twitch-analyze-ocr-channel';
// Which tab of the OCR view was open.
const MODE_STORAGE_KEY = 'twitch-analyze-ocr-mode';

export type OcrMode = 'watch' | 'capture';

export function readStoredChannel(): string {
  return readStorage('local', CHANNEL_STORAGE_KEY) ?? '';
}

export function writeStoredChannel(channel: string): void {
  writeStorage('local', CHANNEL_STORAGE_KEY, channel);
}

export function readStoredMode(): OcrMode {
  return readStorage('local', MODE_STORAGE_KEY) === 'capture' ? 'capture' : 'watch';
}

export function writeStoredMode(mode: OcrMode): void {
  writeStorage('local', MODE_STORAGE_KEY, mode);
}
