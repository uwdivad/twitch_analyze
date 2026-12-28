// Web storage that never throws. Storage can be unavailable (private mode, blocked
// site data); everything kept in it is a convenience, so failures are ignored.

export type StorageKind = 'local' | 'session';

function storageOf(kind: StorageKind): Storage {
  return kind === 'local' ? window.localStorage : window.sessionStorage;
}

export function readStorage(kind: StorageKind, key: string): string | null {
  try {
    return storageOf(kind).getItem(key);
  } catch {
    return null;
  }
}

// A null value removes the key.
export function writeStorage(kind: StorageKind, key: string, value: string | null): void {
  try {
    if (value === null) {
      storageOf(kind).removeItem(key);
    } else {
      storageOf(kind).setItem(key, value);
    }
  } catch {
    // See the note at the top of the file.
  }
}
