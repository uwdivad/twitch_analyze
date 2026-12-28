// Date and number formats shared by the feature views. Each date format is built once:
// lists re-format every row on every poll.

function dateFormatter(options: Intl.DateTimeFormatOptions): (value: string | null) => string {
  const format = new Intl.DateTimeFormat(undefined, options);
  // Empty for a missing or unparseable timestamp.
  return (value) => {
    if (!value) {
      return '';
    }
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? '' : format.format(date);
  };
}

// "14:03:27"
export const formatClock = dateFormatter({ hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });

// "Dec 27, 14:03"
export const formatDayTime = dateFormatter({
  month: 'short',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false
});

// "Dec 27, 14:03:27"
export const formatDayClock = dateFormatter({
  month: 'short',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false
});

// "Dec 27, 2026"
export const formatDay = dateFormatter({ year: 'numeric', month: 'short', day: 'numeric' });

// A 0..1 fraction as a whole percentage: 0.873 -> "87%".
export function formatPercent(fraction: number): string {
  return `${Math.round(fraction * 100)}%`;
}
