import React from 'react';

import { generateSummary, loadDashboardData, loadSummaries } from '../../api/client';
import { MAX_LIVE_MESSAGES_PER_FLUSH, MIN_DASHBOARD_RELOAD_INTERVAL_MS } from '../../config';
import { useLiveMessages } from '../../hooks/useLiveMessages';
import type {
  ChannelInfo,
  ChannelVolumeSeries,
  ChatMessage,
  ChatSummary,
  SocketState,
  TopItem,
  VolumePoint
} from '../../types';
import {
  buildTopChattersFromMessages,
  buildTopEmotesFromMessages,
  buildVolumeFromMessages,
  countChattersAndEmotes,
  incrementTopItemsByCounts,
  mergeMessages,
  mergeVolumeSeries
} from '../../utils/analytics';

type UseLiveDashboardArgs = {
  volumeWindowMinutes: number;
  liveUpdateIntervalMs: number;
  showLiveFeed: boolean;
};

export type LiveDashboard = {
  socketState: SocketState;
  channels: ChannelInfo[];
  // '' means all channels.
  selectedChannel: string;
  selectChannel: (channel: string) => void;
  messages: ChatMessage[];
  messageTotal: number;
  volume: VolumePoint[];
  channelVolumes: ChannelVolumeSeries;
  topChatters: TopItem[];
  topEmotes: TopItem[];
  lastUpdatedAt: number | null;
  isUpdating: boolean;
  error: string;
  reload: () => void;
  summaries: ChatSummary[];
  isSummaryGenerating: boolean;
  summaryError: string;
  generateSummary: (windowMinutes: number) => void;
};

// Live messages per channel that the last ClickHouse load did not cover yet.
type LiveMessageCache = Map<string, ChatMessage[]>;

function liveMessagesInView(cache: LiveMessageCache, channel: string): ChatMessage[] {
  return channel ? cache.get(channel) ?? [] : [...cache.values()].flat();
}

// All state behind the Live dashboard. Two sources feed it:
//  - ClickHouse, reloaded in full on an interval (loadDashboard), and
//  - the SSE stream, queued per message and applied in batches at the display
//    cadence the user picked (flushPendingLiveMessages).
// Call it from App, not from LiveView: the stream, the polling and the selected
// channel have to survive switching to another view.
export function useLiveDashboard({
  volumeWindowMinutes,
  liveUpdateIntervalMs,
  showLiveFeed
}: UseLiveDashboardArgs): LiveDashboard {
  const [channels, setChannels] = React.useState<ChannelInfo[]>([]);
  const [selectedChannel, setSelectedChannel] = React.useState<string>('');
  const [messages, setMessages] = React.useState<ChatMessage[]>([]);
  const [messageTotal, setMessageTotal] = React.useState<number>(0);
  const [volume, setVolume] = React.useState<VolumePoint[]>([]);
  const [channelVolumes, setChannelVolumes] = React.useState<ChannelVolumeSeries>({});
  const [topChatters, setTopChatters] = React.useState<TopItem[]>([]);
  const [topEmotes, setTopEmotes] = React.useState<TopItem[]>([]);
  const [summaries, setSummaries] = React.useState<ChatSummary[]>([]);
  const [lastUpdatedAt, setLastUpdatedAt] = React.useState<number | null>(null);
  const [isUpdating, setIsUpdating] = React.useState<boolean>(false);
  const [isSummaryGenerating, setIsSummaryGenerating] = React.useState<boolean>(false);
  const [error, setError] = React.useState<string>('');
  const [summaryError, setSummaryError] = React.useState<string>('');
  const liveMessagesByChannel = React.useRef<LiveMessageCache>(new Map());
  const pendingLiveMessages = React.useRef<ChatMessage[]>([]);
  // Last server-side (ClickHouse) volume series for the current view; live
  // volume is re-derived from the live message cache and merged on top.
  const dbVolume = React.useRef<VolumePoint[]>([]);
  const dbChannelVolumes = React.useRef<ChannelVolumeSeries>({});
  // Monotonically increasing id for dashboard loads: a response is applied only
  // if no newer load has started, so a channel switch can never be clobbered by
  // a stale in-flight response.
  const dashboardRequestId = React.useRef(0);

  const activeChannel = selectedChannel;

  // Rebuild the displayed volume series from the full deduped live cache merged
  // over the last ClickHouse series. Deriving from the cache (not per-flush
  // deltas) means a minute spanning several flushes counts every message rather
  // than just the largest flush. Overlapping boundary minutes take the
  // per-bucket max (see mergeVolumeSeries for why max, not sum).
  const recomputeVolumes = React.useCallback(() => {
    const nextChannelVolumes: ChannelVolumeSeries = { ...dbChannelVolumes.current };
    for (const [channel, channelMessages] of liveMessagesByChannel.current) {
      nextChannelVolumes[channel] = mergeVolumeSeries(
        [dbChannelVolumes.current[channel] ?? [], buildVolumeFromMessages(channelMessages, volumeWindowMinutes)],
        volumeWindowMinutes
      );
    }
    setChannelVolumes(nextChannelVolumes);

    const viewMessages = liveMessagesInView(liveMessagesByChannel.current, activeChannel);
    setVolume(
      mergeVolumeSeries(
        [dbVolume.current, buildVolumeFromMessages(viewMessages, volumeWindowMinutes)],
        volumeWindowMinutes
      )
    );
  }, [activeChannel, volumeWindowMinutes]);

  // --- Live stream: enqueue per message, apply in batches ---

  const applyVisibleMessages = React.useCallback((incoming: ChatMessage[]) => {
    if (incoming.length === 0) {
      return;
    }

    setMessageTotal((current) => current + incoming.length);
    setMessages((current) => mergeMessages(current, incoming));
    const { chatterCounts, emoteCounts } = countChattersAndEmotes(incoming);
    setTopChatters((current) => incrementTopItemsByCounts(current, chatterCounts));
    setTopEmotes((current) => incrementTopItemsByCounts(current, emoteCounts));
  }, []);

  const handleLiveMessage = React.useCallback(
    (message: ChatMessage) => {
      const pending = pendingLiveMessages.current;
      pending.push(message);
      // Cap the queue at enqueue time (keep the most recent entries) so it
      // cannot grow unbounded between flushes during high-volume chat.
      if (pending.length > MAX_LIVE_MESSAGES_PER_FLUSH) {
        pending.shift();
      }
    },
    []
  );

  const flushPendingLiveMessages = React.useCallback(() => {
    // Already capped at MAX_LIVE_MESSAGES_PER_FLUSH at enqueue time.
    const incoming = pendingLiveMessages.current;
    if (incoming.length === 0) {
      return;
    }
    pendingLiveMessages.current = [];

    const byChannel = new Map<string, ChatMessage[]>();
    for (const message of incoming) {
      const channelMessages = byChannel.get(message.channel_login) ?? [];
      channelMessages.push(message);
      byChannel.set(message.channel_login, channelMessages);
    }

    for (const [channel, channelIncoming] of byChannel) {
      const channelMessages = liveMessagesByChannel.current.get(channel) ?? [];
      liveMessagesByChannel.current.set(channel, mergeMessages(channelMessages, channelIncoming));
    }

    recomputeVolumes();
    applyVisibleMessages(
      activeChannel
        ? incoming.filter((message) => message.channel_login === activeChannel)
        : incoming
    );
  }, [activeChannel, applyVisibleMessages, recomputeVolumes]);

  React.useEffect(() => {
    if (!showLiveFeed) {
      return;
    }
    const interval = window.setInterval(flushPendingLiveMessages, liveUpdateIntervalMs);
    return () => {
      window.clearInterval(interval);
    };
  }, [flushPendingLiveMessages, liveUpdateIntervalMs, showLiveFeed]);

  // The stream is not filtered by channel: every channel's messages feed the
  // per-channel volume cache, and the flush filters what the view shows.
  const socketState = useLiveMessages({
    activeChannel: '',
    enabled: showLiveFeed,
    onMessage: handleLiveMessage
  });

  // --- ClickHouse: full reload on an interval ---

  const loadDashboard = React.useCallback(async () => {
    // Capture a fresh request id; any load that started earlier becomes stale
    // and its response is discarded below instead of clobbering newer state.
    const requestId = ++dashboardRequestId.current;
    setIsUpdating(true);
    try {
      setError('');
      const dashboard = await loadDashboardData(activeChannel, volumeWindowMinutes);
      const nextSummaries = activeChannel ? await loadSummaries(activeChannel) : [];
      if (requestId !== dashboardRequestId.current) {
        return;
      }

      // Clean up in-memory live messages that are already durable in ClickHouse:
      // evict a message if its message_id appears in the DB response, or if it is
      // strictly older than the latest DB timestamp. Equal-timestamp messages are
      // kept unless their id was seen — they may not be inserted yet.
      const dbMessageIds = new Set(dashboard.messages.map((m) => m.message_id));
      const latestDbTimestamp = dashboard.messages.length > 0
        ? Math.max(...dashboard.messages.map((m) => new Date(m.event_ts).getTime()))
        : 0;

      for (const [channel, channelMsgs] of liveMessagesByChannel.current) {
        liveMessagesByChannel.current.set(
          channel,
          channelMsgs.filter(
            (m) => !dbMessageIds.has(m.message_id) && new Date(m.event_ts).getTime() >= latestDbTimestamp
          )
        );
      }

      const liveMessages = liveMessagesInView(liveMessagesByChannel.current, activeChannel);

      setChannels(dashboard.channels);
      setMessages(mergeMessages(dashboard.messages, liveMessages));
      setMessageTotal(dashboard.messageTotal + liveMessages.length);

      dbVolume.current = dashboard.volume;
      dbChannelVolumes.current = dashboard.channelVolumes;
      recomputeVolumes();

      // Combine ClickHouse top lists with counts from the active live messages in memory
      const { chatterCounts, emoteCounts } = countChattersAndEmotes(liveMessages);
      setTopChatters(incrementTopItemsByCounts(
        dashboard.topChatters.length > 0 ? dashboard.topChatters : buildTopChattersFromMessages(dashboard.messages),
        chatterCounts
      ));
      setTopEmotes(incrementTopItemsByCounts(
        dashboard.topEmotes.length > 0 ? dashboard.topEmotes : buildTopEmotesFromMessages(dashboard.messages),
        emoteCounts
      ));

      setSummaries(nextSummaries);
      setLastUpdatedAt(Date.now());
    } catch (err) {
      if (requestId === dashboardRequestId.current) {
        setError(err instanceof Error ? err.message : 'Failed to load dashboard');
      }
    } finally {
      // Always clear the in-flight indicator (unless a newer load owns it now),
      // so one hung/failed request can never freeze future reloads.
      if (requestId === dashboardRequestId.current) {
        setIsUpdating(false);
      }
    }
  }, [activeChannel, volumeWindowMinutes, recomputeVolumes]);

  const dashboardReloadIntervalMs = Math.max(liveUpdateIntervalMs, MIN_DASHBOARD_RELOAD_INTERVAL_MS);

  React.useEffect(() => {
    loadDashboard();
    const interval = window.setInterval(loadDashboard, dashboardReloadIntervalMs);
    return () => window.clearInterval(interval);
  }, [loadDashboard, dashboardReloadIntervalMs]);

  // --- Summaries (loaded with the dashboard, generated on demand) ---

  const handleGenerateSummary = React.useCallback(async (windowMinutes: number) => {
    if (!activeChannel || isSummaryGenerating) {
      return;
    }

    setIsSummaryGenerating(true);
    try {
      setSummaryError('');
      const summary = await generateSummary(activeChannel, windowMinutes);
      setSummaries((current) => [summary, ...current.filter((item) => item.summary_id !== summary.summary_id)]);
    } catch (err) {
      setSummaryError(err instanceof Error ? err.message : 'Failed to generate summary');
    } finally {
      setIsSummaryGenerating(false);
    }
  }, [activeChannel, isSummaryGenerating]);

  return {
    socketState,
    channels,
    selectedChannel,
    selectChannel: setSelectedChannel,
    messages,
    messageTotal,
    volume,
    channelVolumes,
    topChatters,
    topEmotes,
    lastUpdatedAt,
    isUpdating,
    error,
    reload: loadDashboard,
    summaries,
    isSummaryGenerating,
    summaryError,
    generateSummary: handleGenerateSummary
  };
}
