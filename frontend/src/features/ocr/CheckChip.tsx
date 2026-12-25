import type { LiveStatus } from '../../types';

const PLATFORM_LABELS: Record<string, string> = { twitch: 'Twitch', kick: 'Kick', youtube: 'YouTube' };

type CheckChipProps = {
  check: LiveStatus;
  // Shown after the state, e.g. "via search" for a capture lookup that needed the platform's search.
  note?: string;
};

// One live-status lookup result: platform, channel and whether it is live.
export function CheckChip({ check, note }: CheckChipProps) {
  const platform = PLATFORM_LABELS[check.platform] ?? check.platform;
  const name = check.display_name || check.handle;
  let state = 'offline';
  let className = 'is-offline';
  if (check.error) {
    state = 'lookup failed';
    className = 'is-error';
  } else if (!check.found) {
    state = 'not found';
    className = 'is-missing';
  } else if (check.is_live) {
    state = check.viewers !== null ? `live · ${check.viewers.toLocaleString()} viewers` : 'live';
    className = 'is-live';
  }
  const title = check.error || check.title || undefined;
  const body = (
    <>
      <span className="ocr-chip-platform">{platform}</span>
      <span className="ocr-chip-name">{name}</span>
      <span className="ocr-chip-state">{note ? `${state} · ${note}` : state}</span>
    </>
  );
  // Only link when the lookup itself produced an https URL on a known host.
  const safeUrl = check.found && /^https:\/\/(www\.)?(twitch\.tv|kick\.com|youtube\.com)\//.test(check.url) ? check.url : '';
  return safeUrl ? (
    <a className={`ocr-chip ${className}`} href={safeUrl} target="_blank" rel="noreferrer noopener" title={title}>
      {body}
    </a>
  ) : (
    <span className={`ocr-chip ${className}`} title={title}>
      {body}
    </span>
  );
}
