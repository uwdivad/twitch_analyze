import React from 'react';

import { Segmented } from '../../components/ui/Segmented';
import { LIVE_UPDATE_INTERVAL_OPTIONS, VOLUME_WINDOW_OPTIONS } from '../../config';
import type { Preferences, SetPreference } from '../../hooks/usePreferences';
import type { Theme } from '../../hooks/useTheme';

// Anchor id suffix of this group, as used by the section nav.
export const BROWSER_GROUP_ID = 'browser';
// What a filter has to match for this group to stay listed (its rows are not server fields).
export const BROWSER_KEYWORDS = ['this browser', 'theme', 'time window', 'update every', 'live updates', 'hide bots', 'api key'];

const THEME_OPTIONS: ReadonlyArray<{ value: Theme; label: string }> = [
  { value: 'dark', label: 'Dark' },
  { value: 'light', label: 'Light' }
];

type PreferenceRowProps = {
  // A <label> for the control, or a plain <span> when the control labels itself.
  title: React.ReactNode;
  description?: string;
  // The control, wrapped in an element with the settings-row-control class.
  children: React.ReactNode;
};

function PreferenceRow({ title, description, children }: PreferenceRowProps) {
  return (
    <div className="settings-row">
      <div className="settings-row-text">
        <div className="settings-row-title">{title}</div>
        {description ? <p className="settings-row-description">{description}</p> : null}
      </div>
      {children}
    </div>
  );
}

type PreferenceSwitchProps = {
  id: string;
  label: string;
  description: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
};

function PreferenceSwitch({ id, label, description, checked, onChange }: PreferenceSwitchProps) {
  return (
    <PreferenceRow title={<label htmlFor={id}>{label}</label>} description={description}>
      <div className="settings-row-control">
        <div className="switch-wrapper settings-switch">
          <label className="switch">
            <input checked={checked} id={id} onChange={(event) => onChange(event.target.checked)} type="checkbox" />
            <span className="slider"></span>
          </label>
          <span className="switch-state">{checked ? 'On' : 'Off'}</span>
        </div>
      </div>
    </PreferenceRow>
  );
}

type BrowserPreferencesProps = {
  preferences: Preferences;
  onPreferenceChange: SetPreference;
  onResetPreferences: () => void;
  theme: Theme;
  onThemeChange: (theme: Theme) => void;
  // The API key field is owned by the page so its text survives this group being filtered out.
  apiKey: string;
  onApiKeyChange: (value: string) => void;
  onApiKeySubmit: (event: React.FormEvent<HTMLFormElement>) => void;
};

// The "This browser" group: dashboard preferences kept in localStorage, applied at once.
export function BrowserPreferences({
  preferences,
  onPreferenceChange,
  onResetPreferences,
  theme,
  onThemeChange,
  apiKey,
  onApiKeyChange,
  onApiKeySubmit
}: BrowserPreferencesProps) {
  return (
    <section className="card settings-group" id={`settings-group-${BROWSER_GROUP_ID}`}>
      <div className="settings-group-heading">
        <h2>This browser</h2>
        <p>Dashboard preferences, saved in this browser only. Changes apply immediately.</p>
      </div>
      <PreferenceRow title={<span>Theme</span>}>
        <div className="settings-row-control">
          <Segmented ariaLabel="Theme" options={THEME_OPTIONS} value={theme} onChange={onThemeChange} />
        </div>
      </PreferenceRow>
      <PreferenceRow
        title={<label htmlFor="pref-volume-window">Time window</label>}
        description="Range of the volume charts on the Live dashboard."
      >
        <div className="settings-row-control">
          <select
            className="field"
            id="pref-volume-window"
            onChange={(event) => onPreferenceChange('volumeWindowMinutes', Number(event.target.value))}
            value={preferences.volumeWindowMinutes}
          >
            {VOLUME_WINDOW_OPTIONS.map((option) => (
              <option key={option.minutes} value={option.minutes}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
      </PreferenceRow>
      <PreferenceRow
        title={<label htmlFor="pref-update-interval">Update every</label>}
        description="How often queued live messages are drawn."
      >
        <div className="settings-row-control">
          <select
            className="field"
            id="pref-update-interval"
            onChange={(event) => onPreferenceChange('liveUpdateIntervalMs', Number(event.target.value))}
            value={preferences.liveUpdateIntervalMs}
          >
            {LIVE_UPDATE_INTERVAL_OPTIONS.map((option) => (
              <option key={option.milliseconds} value={option.milliseconds}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
      </PreferenceRow>
      <PreferenceSwitch
        checked={preferences.showLiveFeed}
        description="Stream messages over SSE and show the live feed."
        id="pref-live-feed"
        label="Live updates"
        onChange={(checked) => onPreferenceChange('showLiveFeed', checked)}
      />
      <PreferenceSwitch
        checked={preferences.hideBots}
        description="Hide known chat bots from the live feed and top chatters."
        id="pref-hide-bots"
        label="Hide bots"
        onChange={(checked) => onPreferenceChange('hideBots', checked)}
      />
      <PreferenceRow
        title={<label htmlFor="pref-api-key">API key</label>}
        description="The backend's API_AUTH_TOKEN, if one is set. Sent as X-API-Key with every request."
      >
        <form className="settings-row-control settings-secret" onSubmit={onApiKeySubmit}>
          <input
            autoComplete="off"
            className="field"
            id="pref-api-key"
            onChange={(event) => onApiKeyChange(event.target.value)}
            placeholder="Not set"
            spellCheck={false}
            type="password"
            value={apiKey}
          />
          <button className="btn btn-ghost btn-sm" type="submit">
            Use key
          </button>
        </form>
      </PreferenceRow>
      <div className="settings-group-footer">
        <button className="btn btn-ghost btn-sm" onClick={onResetPreferences} type="button">
          Reset preferences
        </button>
      </div>
    </section>
  );
}
