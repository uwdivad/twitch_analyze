import React from 'react';

import { HttpError } from '../../api/client';
import { loadSettings, saveSettings } from '../../api/settings';
import type { FeatureFlags, SettingField, SettingsResponse, SettingValue } from '../../types';
import { isUnchanged, toPayloadValue, validateSetting } from './settingValues';

// Unsaved edits by setting key. A null value means "clear the saved override".
export type SettingsDraft = Record<string, SettingValue>;

// Not the shared errorMessage: this one keeps an Error's message even when it is empty.
function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error ? err.message : fallback;
}

function isUnauthorized(err: unknown): boolean {
  return err instanceof HttpError && err.status === 401;
}

function savedNotice(response: SettingsResponse): string {
  const count = response.changed.length;
  return [
    count === 0 ? 'Saved. No values changed.' : `Saved ${count} ${count === 1 ? 'setting' : 'settings'}.`,
    response.ingestion_restarted ? 'Twitch ingestion restarted.' : ''
  ]
    .filter(Boolean)
    .join(' ');
}

export type UseServerSettings = {
  // Null until the first load succeeds.
  data: SettingsResponse | null;
  isLoading: boolean;
  loadError: string;
  // The backend answered 401: an API key has to be entered first.
  needsApiKey: boolean;
  draft: SettingsDraft;
  dirtyKeys: string[];
  // Drafted keys whose value does not validate; saving is blocked while there are any.
  invalidKeys: string[];
  isSaving: boolean;
  saveError: string;
  // Confirmation shown after a save.
  notice: string;
  refresh: () => Promise<void>;
  change: (field: SettingField, value: SettingValue) => void;
  discard: (key: string) => void;
  discardAll: () => void;
  save: () => Promise<void>;
};

// The server settings shown on the Settings page: loads them, keeps the unsaved draft
// and saves it. Every response also carries the feature flags, passed on to the app.
export function useServerSettings(onFeaturesChange: (features: FeatureFlags) => void): UseServerSettings {
  const [data, setData] = React.useState<SettingsResponse | null>(null);
  const [isLoading, setIsLoading] = React.useState(true);
  const [loadError, setLoadError] = React.useState('');
  const [needsApiKey, setNeedsApiKey] = React.useState(false);
  const [draft, setDraft] = React.useState<SettingsDraft>({});
  const [isSaving, setIsSaving] = React.useState(false);
  const [saveError, setSaveError] = React.useState('');
  const [notice, setNotice] = React.useState('');

  const fieldsByKey = React.useMemo(
    () => new Map((data?.settings ?? []).map((field) => [field.key, field])),
    [data]
  );

  const applyResponse = React.useCallback(
    (response: SettingsResponse) => {
      setData(response);
      onFeaturesChange(response.features);
    },
    [onFeaturesChange]
  );

  const refresh = React.useCallback(async () => {
    setIsLoading(true);
    try {
      const response = await loadSettings();
      applyResponse(response);
      setLoadError('');
      setNeedsApiKey(false);
    } catch (err) {
      setNeedsApiKey(isUnauthorized(err));
      setLoadError(errorMessage(err, 'Failed to load settings'));
    } finally {
      setIsLoading(false);
    }
  }, [applyResponse]);

  React.useEffect(() => {
    void refresh();
  }, [refresh]);

  const dirtyKeys = Object.keys(draft);
  const invalidKeys = dirtyKeys.filter((key) => {
    const field = fieldsByKey.get(key);
    return field ? validateSetting(field, draft[key]) !== '' : false;
  });

  // Warn before a reload/close drops unsaved server settings.
  React.useEffect(() => {
    if (dirtyKeys.length === 0) {
      return;
    }
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
    };
    window.addEventListener('beforeunload', handleBeforeUnload);
    return () => window.removeEventListener('beforeunload', handleBeforeUnload);
  }, [dirtyKeys.length]);

  const change = React.useCallback((field: SettingField, value: SettingValue) => {
    setNotice('');
    setDraft((current) => {
      const next = { ...current };
      if (isUnchanged(field, value)) {
        delete next[field.key];
      } else {
        next[field.key] = value;
      }
      return next;
    });
  }, []);

  const discard = React.useCallback((key: string) => {
    setDraft((current) => {
      const next = { ...current };
      delete next[key];
      return next;
    });
  }, []);

  const discardAll = React.useCallback(() => {
    setDraft({});
    setSaveError('');
  }, []);

  const save = async () => {
    if (dirtyKeys.length === 0 || invalidKeys.length > 0) {
      return;
    }
    setIsSaving(true);
    setSaveError('');
    try {
      const values: SettingsDraft = {};
      for (const [key, value] of Object.entries(draft)) {
        values[key] = toPayloadValue(fieldsByKey.get(key), value);
      }
      const response = await saveSettings(values);
      applyResponse(response);
      setDraft({});
      setNotice(savedNotice(response));
    } catch (err) {
      if (isUnauthorized(err)) {
        setNeedsApiKey(true);
      }
      setSaveError(errorMessage(err, 'Failed to save settings'));
    } finally {
      setIsSaving(false);
    }
  };

  return {
    data,
    isLoading,
    loadError,
    needsApiKey,
    draft,
    dirtyKeys,
    invalidKeys,
    isSaving,
    saveError,
    notice,
    refresh,
    change,
    discard,
    discardAll,
    save
  };
}
