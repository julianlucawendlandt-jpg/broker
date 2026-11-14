// The quality control block (spec 7.4) of a dataset and of a validated draft's fixture
// (builder spec 7.7).
import { useMemo } from 'react';

import type { QcInfo, ReadsInfo } from '../api/service';
import { readAccounting } from '../domain/charts/readAccounting';
import { dropsByReason, keptShare, readBuckets } from '../domain/qc';
import { fmtNum, toNumber } from '../domain/real';
import type { TableRecord } from '../domain/tables';
import { Chart } from '../ui/Chart';
import { DataTable } from '../ui/DataTable';

const READ_COLUMNS = [
  'replicate',
  'channel',
  'total',
  'assigned',
  'assigned_share',
  'out_of_window',
  'unknown_unit',
  'dropped_unit',
  'median_reads',
  'mean_reads',
] as const;

function readRecord(r: ReadsInfo): TableRecord {
  const assigned = readBuckets(r).find((b) => b.bucket === 'assigned');
  return {
    replicate: r.replicate,
    channel: r.channel,
    total: r.total,
    assigned: r.assigned,
    assigned_share: assigned?.share ?? null,
    out_of_window: r.out_of_window,
    unknown_unit: r.unknown_unit,
    dropped_unit: r.dropped_unit,
    median_reads: toNumber(r.median_reads),
    mean_reads: toNumber(r.mean_reads),
  };
}

const SHOWN_IDS = 20; // unit ids listed per drop reason

/** The quality control of a dataset: units kept, the drops, the read accounting. */
export function QcBlock({ qc }: { qc: QcInfo }) {
  const share = keptShare(qc);
  const drops = useMemo(() => dropsByReason(qc), [qc]);
  const chart = useMemo(() => readAccounting(qc.reads), [qc.reads]);
  const reads = useMemo(() => qc.reads.map(readRecord), [qc.reads]);
  return (
    <section className="section">
      <h2 style={{ marginTop: 0 }}>Quality control</h2>
      <p>
        Units kept: <strong>{qc.units_kept}</strong> of {qc.units_annotated}
        {share === null ? '' : ` (${fmtNum(share * 100)} %)`}
      </p>
      <h3>Dropped units</h3>
      {drops.length === 0 ? (
        <p className="muted">No unit was dropped.</p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Reason</th>
                <th className="num">Units</th>
                <th>Unit ids</th>
              </tr>
            </thead>
            <tbody>
              {drops.map((d) => (
                <tr key={d.reason}>
                  <td>{d.reason}</td>
                  <td className="num">{d.count}</td>
                  <td>
                    {d.units.slice(0, SHOWN_IDS).join(', ')}
                    {d.count > SHOWN_IDS ? `, … and ${d.count - SHOWN_IDS} more` : ''}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <h3>Reads</h3>
      <Chart spec={chart.spec} note={chart.note} />
      <DataTable columns={READ_COLUMNS} rows={reads} caption="Reads per replicate and channel" />
    </section>
  );
}
