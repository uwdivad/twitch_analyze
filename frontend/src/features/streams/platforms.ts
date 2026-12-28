import type { StreamPlatform } from '../../types';

export type PlatformMeta = {
  id: StreamPlatform;
  label: string;
  // Shown in front of the handle, e.g. "twitch.tv/".
  handlePrefix: string;
};

// The platforms checked for every name, in card order.
export const PLATFORMS: ReadonlyArray<PlatformMeta> = [
  { id: 'twitch', label: 'Twitch', handlePrefix: 'twitch.tv/' },
  { id: 'kick', label: 'Kick', handlePrefix: 'kick.com/' },
  { id: 'youtube', label: 'YouTube', handlePrefix: 'youtube.com/@' }
];

export function platformMeta(platform: StreamPlatform): PlatformMeta {
  return PLATFORMS.find((item) => item.id === platform) ?? PLATFORMS[0];
}
