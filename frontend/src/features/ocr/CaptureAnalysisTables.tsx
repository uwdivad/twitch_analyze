import React from 'react';

import type { OcrCaptureAnalysis } from '../../types';
import { formatClock } from '../shared/format';

// Rows shown per table; a long capture finds hundreds of lines.
const TABLE_ROWS = 100;

type TableSectionProps = {
  title: string;
  intro: React.ReactNode;
  // Rows found in all; only the first TABLE_ROWS are rendered.
  total: number;
  emptyText: string;
  // The table's <thead> and <tbody>.
  children: React.ReactNode;
};

function TableSection({ title, intro, total, emptyText, children }: TableSectionProps) {
  return (
    <section className="ocr-section">
      <h4>{title}</h4>
      <p className="muted ocr-small ocr-row-line">{intro}</p>
      {total === 0 ? (
        <p className="ocr-empty muted">{emptyText}</p>
      ) : (
        <div className="ocr-table-wrap">
          <table className="ocr-table">{children}</table>
        </div>
      )}
      {total > TABLE_ROWS ? (
        <p className="muted ocr-small ocr-row-line">
          Showing the first {TABLE_ROWS} of {total}.
        </p>
      ) : null}
    </section>
  );
}

type CaptureAnalysisTablesProps = {
  analysis: OcrCaptureAnalysis;
};

// Memoized: the capture is polled every few seconds, the analysis only changes when
// it is reloaded.
export const CaptureAnalysisTables = React.memo(function CaptureAnalysisTables({ analysis }: CaptureAnalysisTablesProps) {
  return (
    <>
      <TableSection
        title="Names on the streamer's line"
        intro={
          <>
            Names read on the same feed line as the streamer. In a kill feed the killer is on the left, so "streamer
            first" is most likely the streamer's kill and "name first" the player who killed the streamer.
          </>
        }
        total={analysis.same_line.length}
        emptyText="None yet. A pairing must be read in two samples."
      >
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
              <td>{formatClock(row.first_seen)}</td>
              <td>{row.order}</td>
              <td className="muted">{row.game_word ? 'game word?' : row.kind === 'on screen' ? 'squad mate?' : ''}</td>
              <td className="ocr-mono">{row.line}</td>
            </tr>
          ))}
        </tbody>
      </TableSection>

      <TableSection
        title="All names"
        intro={
          <>
            Every name-like word read in three or more samples, near-identical spellings merged. Names read with a [clan]
            tag come first; common game words are marked and listed last.
            {analysis.streamer_spellings.length > 0 ? ` Left out the streamer: ${analysis.streamer_spellings.join(', ')}.` : ''}
          </>
        }
        total={analysis.names.length}
        emptyText="None yet."
      >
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
              <td>{formatClock(row.first_seen)}</td>
              <td>{row.kind}</td>
              <td className="muted">{row.game_word ? 'game word?' : ''}</td>
              <td className="ocr-mono muted">{row.spellings.slice(1).join(', ')}</td>
            </tr>
          ))}
        </tbody>
      </TableSection>

      <TableSection
        title="Lines over time"
        intro={
          <>
            Each distinct line with when it first showed and in how many samples. Lines read once, and lines on screen
            most of the time (such as a squad list), are hidden.
          </>
        }
        total={analysis.lines.length}
        emptyText="None yet."
      >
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
              <td>{formatClock(row.first_seen)}</td>
              <td className="is-number">{row.samples}</td>
              <td className="ocr-mono">{row.text}</td>
            </tr>
          ))}
        </tbody>
      </TableSection>
    </>
  );
});
