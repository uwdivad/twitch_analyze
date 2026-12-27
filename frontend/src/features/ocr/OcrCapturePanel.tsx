import React from 'react';

import { downloadCaptureLog } from '../../api/ocr';
import type {
  OcrCapture,
  OcrCaptureAnalysis,
  OcrCaptureLogEntry,
  OcrNameLookup
} from '../../types';
import { clipDownloadUrl } from '../../api/clips';
import { CaptureLiveView } from './CaptureLiveView';
import { CheckChip } from './CheckChip';
import { isCaptureActive, type UseOcrCaptures } from './useOcrCaptures';

// Rows shown per table; a long capture finds hundreds of lines.
const TABLE_ROWS = 100;

const STATUS_LABELS: Record<string, string> = {
  starting: 'connecting',
  waiting: 'waiting for a match',
  reading: 'reading',
  completed: 'finished',
  stopped: 'stopped',
  failed: 'failed'
};

function clock(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? ''
    : new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }).format(date);
}

function dayAndClock(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? ''
    : new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }).format(date);
}

function StatusPill({ capture }: { capture: OcrCapture }) {
  const tone = capture.status === 'reading' ? 'is-watching' : capture.status === 'failed' ? 'is-error' : capture.status === 'waiting' ? 'is-offline' : '';
  return (
    <span className={`pill pill-sm ocr-status ${tone}`}>
      {capture.status === 'reading' ? <span className="ocr-status-dot" aria-hidden="true" /> : null}
      {STATUS_LABELS[capture.status] ?? capture.status}
    </span>
  );
}

function captureMeta(capture: OcrCapture): string {
  const parts = [
    dayAndClock(capture.started_at),
    `${capture.minutes} min, every ${capture.interval_seconds}s`,
    `${capture.sample_count.toLocaleString()} samples`
  ];
  if (capture.gate) {
    parts.push(`${capture.skipped_frames.toLocaleString()} frames skipped outside a match`);
  }
  if (capture.names_looked_up > 0) {
    parts.push(`${capture.names_looked_up} names looked up, ${capture.live_found} live`);
  }
  if (capture.auto_clip) {
    parts.push(`${capture.clips_started} clipped`);
  }
  return parts.filter(Boolean).join(' · ');
}

type CaptureRowProps = {
  capture: OcrCapture;
  isOpen: boolean;
  isBusy: boolean;
  onOpen: (captureId: string | null) => void;
  onStop: (captureId: string) => void;
  onDelete: (captureId: string) => void;
};

function CaptureRow({ capture, isOpen, isBusy, onOpen, onStop, onDelete }: CaptureRowProps) {
  const active = isCaptureActive(capture);
  return (
    <li className={`ocr-row${isOpen ? ' is-active' : ''}`}>
      <div className="ocr-row-main">
        <div className="ocr-row-head">
          <span className="ocr-row-channel">{capture.channel_login}</span>
          <StatusPill capture={capture} />
          <span className="muted ocr-small">{captureMeta(capture)}</span>
        </div>
        {capture.status === 'failed' && capture.error ? (
          <p className="ocr-row-error" role="alert">
            {capture.error}
          </p>
        ) : !active && capture.detail && capture.status !== 'completed' ? (
          <p className="muted ocr-small ocr-row-line">{capture.detail}</p>
        ) : null}
      </div>
      <div className="ocr-row-actions">
        <button type="button" className="btn btn-sm" onClick={() => onOpen(isOpen ? null : capture.capture_id)}>
          {isOpen ? 'Close' : 'Open'}
        </button>
        {active ? (
          <button type="button" className="btn btn-sm" onClick={() => onStop(capture.capture_id)} disabled={isBusy}>
            Stop
          </button>
        ) : null}
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => onDelete(capture.capture_id)} disabled={isBusy}>
          Delete
        </button>
      </div>
    </li>
  );
}

function LookupRow({ lookup }: { lookup: OcrNameLookup }) {
  const note = [lookup.order, lookup.source === 'search' ? 'search step' : 'while capturing', clock(lookup.at)].filter(Boolean).join(' · ');
  return (
    <li className="ocr-reading">
      <div className="ocr-reading-head">
        <span className="ocr-row-channel ocr-mono">{lookup.name}</span>
        <span className="muted ocr-small">{note}</span>
      </div>
      {lookup.line ? <p className="muted ocr-small ocr-row-line ocr-mono">{lookup.line}</p> : null}
      <div className="ocr-chips">
        {lookup.accounts.map((account) => (
          <CheckChip
            key={`${account.platform}:${account.status.handle}`}
            check={account.status}
            note={account.how === 'search' && account.status.found ? 'via search' : undefined}
          />
        ))}
      </div>
      {lookup.accounts
        .filter((account) => account.clip_note)
        .map((account) => (
          <p key={`clip:${account.platform}:${account.status.handle}`} className="muted ocr-small">
            {account.status.display_name || account.status.handle} {account.clip_note}
            {account.clip_job_id ? (
              <>
                {' · '}
                <a href={clipDownloadUrl(account.clip_job_id)}>download clip</a> (also listed under Clips)
              </>
            ) : null}
          </p>
        ))}
    </li>
  );
}

function hasLive(lookup: OcrNameLookup): boolean {
  return lookup.accounts.some((account) => account.status.is_live);
}

function hasChannel(lookup: OcrNameLookup): boolean {
  return lookup.accounts.some((account) => account.status.found);
}

function LogRows({ log }: { log: OcrCaptureLogEntry[] }) {
  if (log.length === 0) {
    return <p className="ocr-empty muted">Nothing logged yet.</p>;
  }
  return (
    <pre className="ocr-text ocr-log" aria-label="Newest capture log rows">
      {[...log].reverse().map((entry, index) =>
        entry.kind === 'note' ? (
          <span key={index} className="ocr-log-note">{`# ${clock(entry.at)} ${entry.text}\n`}</span>
        ) : (
          <span key={index}>
            {`${clock(entry.at)} #${entry.n} ocr=${entry.ocr_seconds.toFixed(2)}s conf=${entry.confidence.toFixed(2)} | ${entry.lines.join(' / ')}\n`}
          </span>
        )
      )}
    </pre>
  );
}

function Shown({ total }: { total: number }) {
  return total > TABLE_ROWS ? (
    <p className="muted ocr-small ocr-row-line">
      Showing the first {TABLE_ROWS} of {total}.
    </p>
  ) : null;
}

function AnalysisTables({ analysis }: { analysis: OcrCaptureAnalysis }) {
  return (
    <>
      <section className="ocr-section">
        <h4>Names on the streamer's line</h4>
        <p className="muted ocr-small ocr-row-line">
          Names read on the same feed line as the streamer. In a kill feed the killer is on the left, so "streamer
          first" is most likely the streamer's kill and "name first" the player who killed the streamer.
        </p>
        {analysis.same_line.length === 0 ? (
          <p className="ocr-empty muted">None yet. A pairing must be read in two samples.</p>
        ) : (
          <div className="ocr-table-wrap">
            <table className="ocr-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th className="is-number">Seen</th>
                  <th>First</th>
                  <th>Order</th>
                  <th>Note</th>
                  <th>Example line</th>
                </tr>
              </thead>
              <tbody>
                {analysis.same_line.slice(0, TABLE_ROWS).map((row) => (
                  <tr key={row.name}>
                    <td className="ocr-mono">{row.name}</td>
                    <td className="is-number">{row.samples}</td>
                    <td>{clock(row.first_seen)}</td>
                    <td>{row.order}</td>
                    <td className="muted">{row.game_word ? 'game word?' : row.kind === 'on screen' ? 'squad mate?' : ''}</td>
                    <td className="ocr-mono">{row.line}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <Shown total={analysis.same_line.length} />
      </section>

      <section className="ocr-section">
        <h4>All names</h4>
        <p className="muted ocr-small ocr-row-line">
          Every name-like word read in three or more samples, near-identical spellings merged. Names read with a [clan]
          tag come first; common game words are marked and listed last.
          {analysis.streamer_spellings.length > 0 ? ` Left out the streamer: ${analysis.streamer_spellings.join(', ')}.` : ''}
        </p>
        {analysis.names.length === 0 ? (
          <p className="ocr-empty muted">None yet.</p>
        ) : (
          <div className="ocr-table-wrap">
            <table className="ocr-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Tag</th>
                  <th className="is-number">Seen</th>
                  <th>First</th>
                  <th>Kind</th>
                  <th>Note</th>
                  <th>Other spellings</th>
                </tr>
              </thead>
              <tbody>
                {analysis.names.slice(0, TABLE_ROWS).map((row) => (
                  <tr key={row.name}>
                    <td className="ocr-mono">{row.name}</td>
                    <td className="ocr-mono">{row.tag}</td>
                    <td className="is-number">{row.samples}</td>
                    <td>{clock(row.first_seen)}</td>
                    <td>{row.kind}</td>
                    <td className="muted">{row.game_word ? 'game word?' : ''}</td>
                    <td className="ocr-mono muted">{row.spellings.slice(1).join(', ')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <Shown total={analysis.names.length} />
      </section>

      <section className="ocr-section">
        <h4>Lines over time</h4>
        <p className="muted ocr-small ocr-row-line">
          Each distinct line with when it first showed and in how many samples. Lines read once, and lines on screen
          most of the time (such as a squad list), are hidden.
        </p>
        {analysis.lines.length === 0 ? (
          <p className="ocr-empty muted">None yet.</p>
        ) : (
          <div className="ocr-table-wrap">
            <table className="ocr-table">
              <thead>
                <tr>
                  <th>First seen</th>
                  <th className="is-number">Seen</th>
                  <th>Text</th>
                </tr>
              </thead>
              <tbody>
                {analysis.lines.slice(0, TABLE_ROWS).map((row, index) => (
                  <tr key={`${row.first_seen}:${index}`}>
                    <td>{clock(row.first_seen)}</td>
                    <td className="is-number">{row.samples}</td>
                    <td className="ocr-mono">{row.text}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <Shown total={analysis.lines.length} />
      </section>
    </>
  );
}

type CaptureDetailProps = {
  capture: OcrCapture;
  captures: UseOcrCaptures;
  canWatch: boolean;
};

function CaptureDetail({ capture, captures, canWatch }: CaptureDetailProps) {
  const [onlySameLine, setOnlySameLine] = React.useState(true);
  const [downloadError, setDownloadError] = React.useState('');
  const isBusy = captures.busyIds.has(capture.capture_id);
  const { analysis } = captures;

  const lookups = React.useMemo(
    () =>
      [...capture.lookups].sort(
        (a, b) => Number(hasLive(b)) - Number(hasLive(a)) || Number(hasChannel(b)) - Number(hasChannel(a))
      ),
    [capture.lookups]
  );

  const handleDownload = async () => {
    setDownloadError('');
    try {
      const { blob, fileName } = await downloadCaptureLog(capture.capture_id);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = fileName;
      link.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setDownloadError(err instanceof Error && err.message ? err.message : 'Failed to download the log');
    }
  };

  const summary = [
    `${capture.sample_count.toLocaleString()} samples`,
    capture.gate ? `${capture.gate_checks.toLocaleString()} match-number checks` : 'reading every frame',
    capture.gate && capture.match_id ? `match ${capture.match_id}` : '',
    `streamer name: ${capture.streamer_name || capture.channel_login}`
  ]
    .filter(Boolean)
    .join(' · ');

  return (
    <div className="ocr-list card">
      <div className="ocr-card-heading card-heading">
        <h3>
          {capture.channel_login} <StatusPill capture={capture} />
        </h3>
        <span className="muted">{summary}</span>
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
          disabled={!canWatch || isBusy || capture.search_running || capture.sample_count === 0}
          aria-busy={capture.search_running}
          title="Look up the names found so far on Twitch, Kick and YouTube (up to 25 new names per run)"
        >
          {capture.search_running ? 'Searching…' : 'Search for accounts'}
        </button>
        <button
          type="button"
          className={`btn btn-sm${capture.agent_status === 'pending' ? ' is-busy' : ''}`}
          onClick={() => void captures.askAgent(capture.capture_id)}
          disabled={!canWatch || isBusy || capture.agent_status === 'pending' || capture.sample_count === 0}
          aria-busy={capture.agent_status === 'pending'}
          title="Send the recurring lines to the AI lookup agent (uses OpenAI)"
        >
          {capture.agent_status === 'pending' ? 'Agent working…' : 'Let the agent decide'}
        </button>
        <span className="ocr-form-spacer" />
        <button type="button" className="btn btn-ghost btn-sm" onClick={captures.refreshAnalysis} disabled={captures.isAnalyzing}>
          {captures.isAnalyzing ? 'Analyzing…' : 'Refresh analysis'}
        </button>
        <button type="button" className="btn btn-ghost btn-sm" onClick={handleDownload} disabled={capture.sample_count === 0}>
          Download log
        </button>
      </div>
      {downloadError ? (
        <div className="ocr-error" role="alert">
          {downloadError}
        </div>
      ) : null}

      <CaptureLiveView capture={capture} />

      {capture.agent_status && capture.agent_status !== 'pending' ? (
        <section className="ocr-section">
          <h4>Agent</h4>
          <p className={`ocr-small ocr-row-line${capture.agent_status === 'failed' ? ' ocr-row-error' : ''}`}>
            {capture.agent_status === 'failed'
              ? `The agent failed${capture.agent_error ? ` (${capture.agent_error})` : ''}.`
              : capture.agent_summary}
          </p>
          {capture.agent_checks.length > 0 ? (
            <div className="ocr-chips">
              {capture.agent_checks.map((check) => (
                <CheckChip key={`${check.platform}:${check.handle}`} check={check} />
              ))}
            </div>
          ) : null}
        </section>
      ) : null}

      <section className="ocr-section">
        <h4>
          Account lookups <span className="muted ocr-small">{lookups.length} names, live first</span>
        </h4>
        <p className="muted ocr-small ocr-row-line">
          An in-game name is not a channel name: a hit means a channel with that name exists, not that it belongs to
          the player.
        </p>
        {lookups.length === 0 ? (
          <p className="ocr-empty muted">
            {capture.live_search === 'off'
              ? 'Lookups while capturing are off for this capture. Use "Search for accounts".'
              : 'No names looked up yet. A name is looked up once it has been read in two samples.'}
          </p>
        ) : (
          <ul className="ocr-rows ocr-scroll">
            {lookups.map((lookup) => (
              <LookupRow key={`${lookup.source}:${lookup.name}:${lookup.at}`} lookup={lookup} />
            ))}
          </ul>
        )}
      </section>

      {analysis ? (
        <AnalysisTables analysis={analysis} />
      ) : (
        <p className="ocr-empty muted">{captures.isAnalyzing ? 'Analyzing the capture…' : 'No analysis loaded.'}</p>
      )}
      {analysis && analysis.sample_count !== capture.sample_count ? (
        <p className="muted ocr-small ocr-row-line">
          The tables above cover the first {analysis.sample_count.toLocaleString()} samples. Refresh the analysis to
          include the newer ones.
        </p>
      ) : null}

      <section className="ocr-section">
        <h4>
          Log <span className="muted ocr-small">newest first</span>
        </h4>
        <LogRows log={captures.log} />
      </section>
    </div>
  );
}

type OcrCapturePanelProps = {
  captures: UseOcrCaptures;
  canWatch: boolean;
};

export function OcrCapturePanel({ captures, canWatch }: OcrCapturePanelProps) {
  const handleStop = React.useCallback((captureId: string) => void captures.stop(captureId), [captures.stop]);
  const handleDelete = React.useCallback((captureId: string) => void captures.remove(captureId), [captures.remove]);

  return (
    <>
      {captures.error ? (
        <div className="ocr-error" role="alert">
          {captures.error}
        </div>
      ) : null}

      <div className="ocr-list card">
        <div className="ocr-card-heading card-heading">
          <h3>Captures</h3>
          <span className="muted">{captures.captures.length} total</span>
        </div>
        {captures.captures.length === 0 ? (
          <p className="ocr-empty muted">No captures yet.</p>
        ) : (
          <ul className="ocr-rows">
            {captures.captures.map((capture) => (
              <CaptureRow
                key={capture.capture_id}
                capture={capture}
                isOpen={captures.selected?.capture_id === capture.capture_id}
                isBusy={captures.busyIds.has(capture.capture_id)}
                onOpen={captures.select}
                onStop={handleStop}
                onDelete={handleDelete}
              />
            ))}
          </ul>
        )}
      </div>

      {captures.selected ? <CaptureDetail capture={captures.selected} captures={captures} canWatch={canWatch} /> : null}
    </>
  );
}
