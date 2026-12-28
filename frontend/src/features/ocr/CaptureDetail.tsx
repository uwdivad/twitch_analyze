import React from 'react';

import { downloadCaptureLog } from '../../api/ocr';
import type { OcrCapture } from '../../types';
import { errorMessage } from '../shared/errors';
import { CaptureAnalysisTables } from './CaptureAnalysisTables';
import { CaptureLiveView } from './CaptureLiveView';
import { CaptureLog } from './CaptureLog';
import { CaptureLookups } from './CaptureLookups';
import { CaptureStatusPill } from './CaptureStatusPill';
import { CheckChip } from './CheckChip';
import type { UseOcrCaptures } from './useOcrCaptures';

// Fetched with the API key header, then handed to the browser as a file download.
async function saveCaptureLog(captureId: string): Promise<void> {
  const { blob, fileName } = await downloadCaptureLog(captureId);
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = fileName;
  link.click();
  URL.revokeObjectURL(url);
}

function captureSummary(capture: OcrCapture): string {
  return [
    `${capture.sample_count.toLocaleString()} samples`,
    capture.gate ? `${capture.gate_checks.toLocaleString()} match-number checks` : 'reading every frame',
    capture.gate && capture.match_id ? `match ${capture.match_id}` : '',
    `streamer name: ${capture.streamer_name || capture.channel_login}`
  ]
    .filter(Boolean)
    .join(' · ');
}

// What the lookup agent concluded, once it has run for this capture.
function AgentResult({ capture }: { capture: OcrCapture }) {
  if (!capture.agent_status || capture.agent_status === 'pending') {
    return null;
  }
  const failed = capture.agent_status === 'failed';
  return (
    <section className="ocr-section">
      <h4>Agent</h4>
      <p className={`ocr-small ocr-row-line${failed ? ' ocr-row-error' : ''}`}>
        {failed ? `The agent failed${capture.agent_error ? ` (${capture.agent_error})` : ''}.` : capture.agent_summary}
      </p>
      {capture.agent_checks.length > 0 ? (
        <div className="ocr-chips">
          {capture.agent_checks.map((check) => (
            <CheckChip key={`${check.platform}:${check.handle}`} check={check} />
          ))}
        </div>
      ) : null}
    </section>
  );
}

type CaptureDetailProps = {
  capture: OcrCapture;
  captures: UseOcrCaptures;
  canWatch: boolean;
};

// The open capture: actions, the live view, lookups, the analysis tables and the log.
export function CaptureDetail({ capture, captures, canWatch }: CaptureDetailProps) {
  const [onlySameLine, setOnlySameLine] = React.useState(true);
  const [downloadError, setDownloadError] = React.useState('');
  const { analysis } = captures;
  const isBusy = captures.busyIds.has(capture.capture_id);
  const hasSamples = capture.sample_count > 0;
  const agentPending = capture.agent_status === 'pending';

  const handleDownload = async () => {
    setDownloadError('');
    try {
      await saveCaptureLog(capture.capture_id);
    } catch (err) {
      setDownloadError(errorMessage(err, 'Failed to download the log'));
    }
  };

  return (
    <div className="ocr-list card">
      <div className="ocr-card-heading card-heading">
        <h3>
          {capture.channel_login} <CaptureStatusPill capture={capture} />
        </h3>
        <span className="muted">{captureSummary(capture)}</span>
      </div>

      <div className="ocr-form-row ocr-form-row-center">
        <label className="check">
          <input type="checkbox" checked={onlySameLine} onChange={(event) => setOnlySameLine(event.target.checked)} />
          Only names on the streamer's line
        </label>
        <button
          type="button"
          className={`btn btn-sm${capture.search_running ? ' is-busy' : ''}`}
          onClick={() => void captures.search(capture.capture_id, onlySameLine)}
          disabled={!canWatch || isBusy || capture.search_running || !hasSamples}
          aria-busy={capture.search_running}
          title="Look up the names found so far on Twitch, Kick and YouTube (up to 25 new names per run)"
        >
          {capture.search_running ? 'Searching…' : 'Search for accounts'}
        </button>
        <button
          type="button"
          className={`btn btn-sm${agentPending ? ' is-busy' : ''}`}
          onClick={() => void captures.askAgent(capture.capture_id)}
          disabled={!canWatch || isBusy || agentPending || !hasSamples}
          aria-busy={agentPending}
          title="Send the recurring lines to the AI lookup agent (uses OpenAI)"
        >
          {agentPending ? 'Agent working…' : 'Let the agent decide'}
        </button>
        <span className="ocr-form-spacer" />
        <button type="button" className="btn btn-ghost btn-sm" onClick={captures.refreshAnalysis} disabled={captures.isAnalyzing}>
          {captures.isAnalyzing ? 'Analyzing…' : 'Refresh analysis'}
        </button>
        <button type="button" className="btn btn-ghost btn-sm" onClick={handleDownload} disabled={!hasSamples}>
          Download log
        </button>
      </div>
      {downloadError ? (
        <div className="ocr-error" role="alert">
          {downloadError}
        </div>
      ) : null}

      <CaptureLiveView capture={capture} />
      <AgentResult capture={capture} />
      <CaptureLookups capture={capture} />

      {analysis ? (
        <CaptureAnalysisTables analysis={analysis} />
      ) : (
        <p className="ocr-empty muted">{captures.isAnalyzing ? 'Analyzing the capture…' : 'No analysis loaded.'}</p>
      )}
      {analysis && analysis.sample_count !== capture.sample_count ? (
        <p className="muted ocr-small ocr-row-line">
          The tables above cover the first {analysis.sample_count.toLocaleString()} samples. Refresh the analysis to
          include the newer ones.
        </p>
      ) : null}

      <CaptureLog log={captures.log} />
    </div>
  );
}
