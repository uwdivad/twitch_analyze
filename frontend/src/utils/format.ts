// Shown in place of a time that cannot be read as a date.
const NO_TIME = '--:--';

const TIME_FORMAT = new Intl.DateTimeFormat(undefined, {
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false
});

const MINUTE_TIME_FORMAT = new Intl.DateTimeFormat(undefined, {
  hour: '2-digit',
  minute: '2-digit',
  hour12: false
});

// Intl's format() throws a RangeError on an invalid date, which would take the whole
// view down with it, so an unreadable value becomes a placeholder.
function formatWith(format: Intl.DateTimeFormat, value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? NO_TIME : format.format(date);
}

export function formatTime(value: string): string {
  return formatWith(TIME_FORMAT, value);
}

export function formatMinuteTime(value: string): string {
  return formatWith(MINUTE_TIME_FORMAT, value);
}

// Formats a VOD offset as "h:mm:ss" (>= 1 hour) or "m:ss".
export function formatOffset(seconds: number): string {
  const total = Number.isFinite(seconds) ? Math.max(0, Math.floor(seconds)) : 0;
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const ss = String(secs).padStart(2, '0');
  if (hours > 0) {
    return `${hours}:${String(minutes).padStart(2, '0')}:${ss}`;
  }
  return `${minutes}:${ss}`;
}

export function formatSecondsAgo(milliseconds: number): string {
  const seconds = Math.max(0, Math.round(milliseconds / 1000));
  if (seconds < 5) {
    return 'just now';
  }
  if (seconds < 60) {
    return `${seconds}s ago`;
  }
  const minutes = Math.floor(seconds / 60);
  return `${minutes}m ago`;
}
