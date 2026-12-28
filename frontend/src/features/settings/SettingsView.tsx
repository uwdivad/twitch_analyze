import React from 'react';
import { RefreshCw, Search } from 'lucide-react';

import { readApiKey, writeApiKey } from '../../api/client';
import type { Theme } from '../../hooks/useTheme';
import type { Preferences, SetPreference } from '../../hooks/usePreferences';
import type { FeatureFlags } from '../../types';
import { BROWSER_GROUP_ID, BROWSER_KEYWORDS, BrowserPreferences } from './BrowserPreferences';
import { SettingRow } from './SettingRow';
import { matchesFilter } from './settingValues';
import { useServerSettings, type UseServerSettings } from './useServerSettings';
import './settings.css';

type SettingsViewProps = {
  preferences: Preferences;
  onPreferenceChange: SetPreference;
  onResetPreferences: () => void;
  theme: Theme;
  onThemeChange: (theme: Theme) => void;
  onFeaturesChange: (features: FeatureFlags) => void;
};

function scrollToGroup(id: string) {
  document.getElementById(`settings-group-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function plural(count: number): string {
  return count === 1 ? '' : 's';
}

type SaveBarProps = {
  settings: UseServerSettings;
};

// Sticky bar with the unsaved-change count (or what blocks saving), Discard and Save.
function SaveBar({ settings }: SaveBarProps) {
  const { dirtyKeys, invalidKeys, isSaving, saveError } = settings;
  return (
    <div className="settings-savebar" role="region" aria-label="Unsaved changes">
      <span className="settings-savebar-text">
        {saveError ? (
          <span className="settings-error">{saveError}</span>
        ) : invalidKeys.length > 0 ? (
          <span className="settings-error">Fix {invalidKeys.length} invalid value{plural(invalidKeys.length)} to save</span>
        ) : (
          `${dirtyKeys.length} unsaved change${plural(dirtyKeys.length)}`
        )}
      </span>
      <div className="settings-savebar-actions">
        <button className="btn btn-ghost" disabled={isSaving} onClick={settings.discardAll} type="button">
          Discard
        </button>
        <button
          className={`btn btn-accent${isSaving ? ' is-busy' : ''}`}
          disabled={isSaving || dirtyKeys.length === 0 || invalidKeys.length > 0}
          onClick={() => void settings.save()}
          type="button"
        >
          {isSaving ? 'Saving…' : 'Save changes'}
        </button>
      </div>
    </div>
  );
}

export function SettingsView({
  preferences,
  onPreferenceChange,
  onResetPreferences,
  theme,
  onThemeChange,
  onFeaturesChange
}: SettingsViewProps) {
  const settings = useServerSettings(onFeaturesChange);
  const { data, draft, refresh } = settings;
  const [filter, setFilter] = React.useState('');
  const [apiKey, setApiKey] = React.useState(readApiKey);

  const handleApiKeySave = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    writeApiKey(apiKey.trim());
    setApiKey(apiKey.trim());
    void refresh();
  };

  // The server groups with the fields the filter leaves, without the groups it empties.
  const normalizedFilter = filter.trim().toLowerCase();
  const groups = React.useMemo(() => {
    if (!data) {
      return [];
    }
    return data.groups
      .map((group) => ({
        ...group,
        fields: data.settings.filter((field) => field.group === group.id && matchesFilter(field, normalizedFilter))
      }))
      .filter((group) => group.fields.length > 0);
  }, [data, normalizedFilter]);

  const showBrowserGroup =
    !normalizedFilter || BROWSER_KEYWORDS.some((keyword) => keyword.includes(normalizedFilter));
  const pendingRestart = (data?.settings ?? []).filter((field) => field.pending_restart);

  return (
    <section className="settings-view">
      <header className="page-header settings-header">
        <h1>
          Settings <span className="muted">configuration and feature flags</span>
        </h1>
        <div className="settings-header-tools">
          <label className="settings-filter">
            <Search size={16} aria-hidden="true" />
            <input
              aria-label="Filter settings"
              className="field"
              onChange={(event) => setFilter(event.target.value)}
              placeholder="Filter settings"
              type="search"
              value={filter}
            />
          </label>
          <button
            className={`btn btn-ghost${settings.isLoading ? ' is-busy' : ''}`}
            disabled={settings.isLoading}
            onClick={() => void refresh()}
            type="button"
          >
            <RefreshCw size={16} />
            Reload
          </button>
        </div>
      </header>

      <div className="settings-layout">
        <nav className="settings-nav" aria-label="Settings sections">
          <ul>
            {showBrowserGroup ? (
              <li>
                <button onClick={() => scrollToGroup(BROWSER_GROUP_ID)} type="button">
                  This browser
                </button>
              </li>
            ) : null}
            {groups.map((group) => {
              const dirty = group.fields.some((field) => field.key in draft);
              return (
                <li key={group.id}>
                  <button onClick={() => scrollToGroup(group.id)} type="button">
                    {group.label}
                    {dirty ? <span className="settings-nav-dot" aria-label="unsaved changes" /> : null}
                  </button>
                </li>
              );
            })}
          </ul>
        </nav>

        <div className="settings-main">
          {pendingRestart.length > 0 ? (
            <div className="settings-banner" role="status">
              Saved but not active until a restart: {pendingRestart.map((field) => field.label).join(', ')}.
            </div>
          ) : null}
          {settings.notice ? (
            <div className="settings-banner is-success" role="status">
              {settings.notice}
            </div>
          ) : null}

          {showBrowserGroup ? (
            <BrowserPreferences
              preferences={preferences}
              onPreferenceChange={onPreferenceChange}
              onResetPreferences={onResetPreferences}
              theme={theme}
              onThemeChange={onThemeChange}
              apiKey={apiKey}
              onApiKeyChange={setApiKey}
              onApiKeySubmit={handleApiKeySave}
            />
          ) : null}

          {settings.loadError ? (
            <div className="alert" role="alert">
              {settings.needsApiKey
                ? 'The backend requires an API key to read settings. Enter it under This browser → API key.'
                : `Server settings unavailable: ${settings.loadError}`}
            </div>
          ) : null}

          {!data && settings.isLoading ? <div className="card settings-group skeleton settings-skeleton" /> : null}

          {groups.map((group) => (
            <section className="card settings-group" id={`settings-group-${group.id}`} key={group.id}>
              <div className="settings-group-heading">
                <h2>{group.label}</h2>
                {group.description ? <p>{group.description}</p> : null}
              </div>
              {group.fields.map((field) => (
                <SettingRow
                  draft={draft[field.key]}
                  field={field}
                  hasDraft={field.key in draft}
                  key={field.key}
                  onChange={settings.change}
                  onDiscard={settings.discard}
                />
              ))}
            </section>
          ))}

          {data && groups.length === 0 && !showBrowserGroup ? (
            <div className="empty">No settings match “{filter}”.</div>
          ) : null}

          {data ? (
            <p className="settings-footnote muted">
              Saved values override .env and live in <code>{data.overrides_file}</code> on the backend.
            </p>
          ) : null}
        </div>
      </div>

      {settings.dirtyKeys.length > 0 || settings.saveError ? <SaveBar settings={settings} /> : null}
    </section>
  );
}
