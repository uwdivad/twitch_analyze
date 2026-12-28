import React from 'react';

import { clipDownloadUrl } from '../../api/clips';
import type { OcrCapture, OcrNameLookup } from '../../types';
import { formatClock } from '../shared/format';
import { CheckChip } from './CheckChip';

function hasLive(lookup: OcrNameLookup): boolean {
  return lookup.accounts.some((account) => account.status.is_live);
}

function hasChannel(lookup: OcrNameLookup): boolean {
  return lookup.accounts.some((account) => account.status.found);
}

// Live accounts first, then names with any channel at all; otherwise the backend's order.
function byRelevance(a: OcrNameLookup, b: OcrNameLookup): number {
  return Number(hasLive(b)) - Number(hasLive(a)) || Number(hasChannel(b)) - Number(hasChannel(a));
}

function LookupRow({ lookup }: { lookup: OcrNameLookup }) {
  const note = [lookup.order, lookup.source === 'search' ? 'search step' : 'while capturing', formatClock(lookup.at)]
    .filter(Boolean)
    .join(' · ');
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

type CaptureLookupsProps = {
  capture: OcrCapture;
};

// The accounts found for the names a capture read, live ones first.
export function CaptureLookups({ capture }: CaptureLookupsProps) {
  const lookups = React.useMemo(() => [...capture.lookups].sort(byRelevance), [capture.lookups]);

  return (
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
  );
}
