import React from 'react';

import { ChannelControls } from '../../components/ChannelControls';
import { ChannelVolumeCharts } from '../../components/ChannelVolumeCharts';
import { LiveFeed } from '../../components/LiveFeed';
import { Metrics } from '../../components/Metrics';
import { SummaryPanel } from '../../components/SummaryPanel';
import { TopList } from '../../components/TopList';
import { TranscriptionPanel } from '../../components/TranscriptionPanel';
import { VolumeChart } from '../../components/VolumeChart';
import { KNOWN_BOTS, VOLUME_WINDOW_OPTIONS } from '../../config';
import type { Preferences, SetPreference } from '../../hooks/usePreferences';
import type { LiveDashboard } from './useLiveDashboard';
import type { TranscriptionJobState } from './useTranscriptionJob';

type LiveViewProps = {
  dashboard: LiveDashboard;
  transcription: TranscriptionJobState;
  preferences: Preferences;
  onPreferenceChange: SetPreference;
  canSummarize: boolean;
  canTranscribe: boolean;
};

// The Live dashboard body. It only renders: the state lives in useLiveDashboard
// and useTranscriptionJob, which App keeps mounted across view switches.
export function LiveView({
  dashboard,
  transcription,
  preferences,
  onPreferenceChange,
  canSummarize,
  canTranscribe
}: LiveViewProps) {
  const { volumeWindowMinutes, liveUpdateIntervalMs, showLiveFeed, hideBots } = preferences;
  const { channels, selectedChannel: activeChannel, messages, volume, topChatters } = dashboard;

  const volumeWindowLabel =
    VOLUME_WINDOW_OPTIONS.find((option) => option.minutes === volumeWindowMinutes)?.label ??
    `${volumeWindowMinutes}m`;

  const handleVolumeWindowChange = React.useCallback(
    (minutes: number) => onPreferenceChange('volumeWindowMinutes', minutes),
    [onPreferenceChange]
  );
  const handleLiveUpdateIntervalChange = React.useCallback(
    (milliseconds: number) => onPreferenceChange('liveUpdateIntervalMs', milliseconds),
    [onPreferenceChange]
  );
  const handleShowLiveFeedChange = React.useCallback(
    (show: boolean) => onPreferenceChange('showLiveFeed', show),
    [onPreferenceChange]
  );
  const handleHideBotsChange = React.useCallback(
    (hide: boolean) => onPreferenceChange('hideBots', hide),
    [onPreferenceChange]
  );

  const uniqueChatters = React.useMemo(
    () => new Set(messages.map((message) => message.chatter_login)).size,
    [messages]
  );
  const latestRate = React.useMemo(
    () => (volume.length > 0 ? volume[volume.length - 1].message_count : 0),
    [volume]
  );
  const peakMinute = React.useMemo(
    () => volume.reduce((max, point) => Math.max(max, point.message_count), 0),
    [volume]
  );
  const visibleTopChatters = React.useMemo(
    () =>
      hideBots ? topChatters.filter((item) => !KNOWN_BOTS.has(item.value.toLowerCase())) : topChatters,
    [topChatters, hideBots]
  );

  return (
    <div className="live-view">
      <header className="page-header">
        <h1>
          Twitch Analyze <span className="muted">live chat analytics</span>
        </h1>
      </header>

      <ChannelControls
        channels={channels}
        selectedChannel={activeChannel}
        volumeWindowMinutes={volumeWindowMinutes}
        liveUpdateIntervalMs={liveUpdateIntervalMs}
        showLiveFeed={showLiveFeed}
        isUpdating={dashboard.isUpdating}
        lastUpdatedAt={dashboard.lastUpdatedAt}
        onChannelChange={dashboard.selectChannel}
        onVolumeWindowChange={handleVolumeWindowChange}
        onLiveUpdateIntervalChange={handleLiveUpdateIntervalChange}
        onShowLiveFeedChange={handleShowLiveFeedChange}
        onRefresh={dashboard.reload}
      />

      {dashboard.error ? <div className="alert error" role="alert">{dashboard.error}</div> : null}

      <Metrics
        messageTotal={dashboard.messageTotal}
        uniqueChatters={uniqueChatters}
        latestRate={latestRate}
        peakMinute={peakMinute}
        channelLabel={activeChannel ? `#${activeChannel}` : 'all channels'}
        windowLabel={volumeWindowLabel}
      />

      <div className={`dashboard-layout${showLiveFeed ? ' with-feed' : ''}`}>
        <div className="dashboard-main">
          <section className="grid">
            <VolumeChart volume={volume} windowLabel={volumeWindowLabel} windowMinutes={volumeWindowMinutes} />
            <TopList title="Top chatters" items={visibleTopChatters} />
            <TopList title="Top emotes" items={dashboard.topEmotes} />
          </section>

          {!activeChannel ? (
            <ChannelVolumeCharts
              channels={channels}
              channelVolumes={dashboard.channelVolumes}
              windowLabel={volumeWindowLabel}
            />
          ) : null}
        </div>

        {showLiveFeed ? (
          <aside className="dashboard-side">
            <LiveFeed
              activeChannel={activeChannel}
              messages={messages}
              hideBots={hideBots}
              onHideBotsChange={handleHideBotsChange}
            />
          </aside>
        ) : null}
      </div>

      {canSummarize ? (
        <SummaryPanel
          activeChannel={activeChannel}
          summaries={dashboard.summaries}
          isLoading={dashboard.isSummaryGenerating}
          error={dashboard.summaryError}
          onGenerate={dashboard.generateSummary}
        />
      ) : null}

      {canTranscribe ? (
        <TranscriptionPanel
          defaultChannel={activeChannel}
          job={transcription.job}
          isStarting={transcription.isStarting}
          error={transcription.error}
          onStart={transcription.start}
        />
      ) : null}
    </div>
  );
}
