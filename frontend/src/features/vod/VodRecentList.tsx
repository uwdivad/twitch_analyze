import React from 'react';

import type { VodAnalysis } from '../../types';
import { formatDay } from '../shared/format';
import { vodChannelName, vodTitle } from './vodFormat';

type VodRecentListProps = {
  recent: VodAnalysis[];
  // The VOD that is open, highlighted in the list.
  activeId: string | null;
  onOpen: (videoId: string) => Promise<void>;
};

// Memoized: VodView re-renders on every playhead tick.
export const VodRecentList = React.memo(function VodRecentList({ recent, activeId, onOpen }: VodRecentListProps) {
  return (
    <div className="vod-recent">
      <h3 className="vod-stat-label">Recent analyses</h3>
      {recent.length === 0 ? (
        <p className="muted vod-small">No VODs analyzed yet.</p>
      ) : (
        <ul>
          {recent.map((item) => (
            <li key={item.video_id}>
              <button
                type="button"
                className={`vod-recent-row${item.video_id === activeId ? ' is-active' : ''}`}
                onClick={() => void onOpen(item.video_id)}
              >
                <span className="vod-recent-title">{vodTitle(item)}</span>
                <span className="muted vod-small">
                  {vodChannelName(item)}
                  {item.video_created_at ? ` · ${formatDay(item.video_created_at)}` : ''}
                  {` · ${(item.peaks?.length ?? 0).toLocaleString()} peaks`}
                  {item.status !== 'completed' ? ` · ${item.status}` : ''}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
});
