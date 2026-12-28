import React from 'react';

import { formatOffset } from '../../utils/format';
import { formatDay } from '../shared/format';
import { VodActivityBar } from './VodActivityBar';
import { VodForm } from './VodForm';
import { VodJobStatus } from './VodJobStatus';
import { VodPeakList } from './VodPeakList';
import { VodPlayer, type VodPlayerHandle } from './VodPlayer';
import { VodRecentList } from './VodRecentList';
import { VodSidePanel } from './VodSidePanel';
import { isActiveVodStatus, useVodAnalysis } from './useVodAnalysis';
import { vodChannelName, vodTitle } from './vodFormat';
import './vod.css';

type VodViewProps = {
  // Feature flags from Settings; the backend rejects the actions when off.
  canAnalyze: boolean;
  canLabel: boolean;
};

// Memoized: App re-renders on every live-feed flush; the props are plain booleans.
export const VodView = React.memo(function VodView({ canAnalyze, canLabel }: VodViewProps) {
  const vod = useVodAnalysis();
  const { job, analysis, activity } = vod;
  const playerRef = React.useRef<VodPlayerHandle | null>(null);
  // The player's position, reported by VodPlayer twice a second while it plays.
  const [currentTime, setCurrentTime] = React.useState(0);

  const handleSeek = React.useCallback((seconds: number) => {
    // Before the player is READY the seek is dropped, so leave the playhead
    // where the player actually is instead of jumping it.
    if (playerRef.current?.seek(seconds)) {
      setCurrentTime(seconds);
    }
  }, []);

  const handleAnalyze = React.useCallback(
    (video: string, force: boolean) => {
      void vod.analyze(video, force);
    },
    [vod.analyze]
  );

  const videoId = analysis?.video_id ?? null;
  React.useEffect(() => {
    setCurrentTime(0);
  }, [videoId]);

  const jobIsActive = isActiveVodStatus(job?.status);
  const jobError = job?.status === 'failed' ? job.error || job.detail || 'VOD analysis failed' : '';
  const analysisFailed = analysis?.status === 'failed';
  // Prefer what the backend actually returned: it may clamp the requested size.
  const selectedBucket = activity?.bucket_seconds ?? vod.bucketSeconds ?? analysis?.bucket_seconds ?? 0;

  return (
    <section className="vod-view">
      <header className="vod-hero">
        <h1>
          VOD analysis <span className="muted">find the moments chat went wild</span>
        </h1>
      </header>

      {canAnalyze ? (
        <VodForm isStarting={vod.isStarting} onAnalyze={handleAnalyze} />
      ) : (
        <p className="muted vod-small">
          VOD analysis is turned off in <a href="#settings">Settings</a>. Stored analyses stay viewable.
        </p>
      )}

      {job && jobIsActive ? <VodJobStatus job={job} /> : null}

      {vod.error ? (
        <div className="vod-error" role="alert">
          {vod.error}
        </div>
      ) : null}
      {jobError ? (
        <div className="vod-error" role="alert">
          Import failed: {jobError}
        </div>
      ) : null}
      {analysisFailed && analysis ? (
        <div className="vod-error" role="alert">
          Analysis failed: {analysis.error || 'unknown error'}
        </div>
      ) : null}

      {analysis && !analysisFailed ? (
        <>
          <div className="vod-meta">
            <h2 className="vod-title">{vodTitle(analysis)}</h2>
            <p className="muted">
              {vodChannelName(analysis)}
              {analysis.video_created_at ? ` · ${formatDay(analysis.video_created_at)}` : ''}
              {analysis.duration_seconds ? ` · ${formatOffset(analysis.duration_seconds)}` : ''}
            </p>
          </div>

          <div className="vod-stage card">
            <VodPlayer ref={playerRef} videoId={analysis.video_id} onTimeUpdate={setCurrentTime} />
            <VodActivityBar
              activity={activity}
              peaks={analysis.peaks}
              currentTime={currentTime}
              durationSeconds={analysis.duration_seconds}
              onSeek={handleSeek}
            />
          </div>

          <div className="vod-columns">
            <div className="vod-peaks card">
              <div className="vod-card-heading card-heading">
                <h3>Chat peaks</h3>
                <span className="muted">{analysis.peaks.length} found</span>
              </div>
              {analysis.peaks.length > 0 ? (
                <VodPeakList peaks={analysis.peaks} currentTime={currentTime} onSeek={handleSeek} />
              ) : (
                <p className="vod-empty muted">
                  {analysis.status === 'completed'
                    ? 'No chat peaks were detected in this VOD. Chat stayed close to its baseline the whole time.'
                    : 'Peaks appear here once the analysis finishes.'}
                </p>
              )}
            </div>

            <VodSidePanel
              analysis={analysis}
              selectedBucket={selectedBucket}
              canLabel={canLabel}
              isLabeling={vod.isLabeling}
              recent={vod.recent}
              onBucketChange={vod.setBucketSeconds}
              onLabel={vod.label}
              onOpen={vod.open}
            />
          </div>
        </>
      ) : (
        <div className="vod-idle">
          <VodRecentList recent={vod.recent} activeId={null} onOpen={vod.open} />
        </div>
      )}
    </section>
  );
});
