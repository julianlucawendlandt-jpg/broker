// Every design of the grid: the cost/power chart and a table of the same rows (planning frontend
// spec 5.3, F-6).
import type { PlanResponse } from '../../api/service';
import { planFrontier } from '../../domain/charts/planFrontier';
import { toNumber } from '../../domain/real';
import {
  choiceText,
  designRows,
  isPriced,
  REPLICATE_FRONTIER_NOTE,
  UNPRICED_NOTE,
} from '../../domain/plan/results';
import { fmtCost, fmtPower, fmtValue } from '../../domain/plan/units';
import { Chart } from '../../ui/Chart';

const CHECK = '✓';

export function DesignFrontier({ response }: { response: PlanResponse }) {
  const rows = designRows(response.designs);
  const priced = isPriced(response.designs);
  const target = toNumber(response.summary.power_target) ?? NaN;
  const chart = planFrontier(rows, target, priced);
  return (
    <section className="section" aria-labelledby="plan-designs">
      <h2 id="plan-designs">Designs</h2>
      <p>{choiceText(response)}</p>
      <Chart spec={chart.spec} note={chart.note} />
      {priced ? null : <p className="note">{UNPRICED_NOTE}</p>}
      <p className="note">{REPLICATE_FRONTIER_NOTE}</p>
      <div className="table-wrap">
        <table>
          <caption className="visually-hidden">Every design, by cost, then power</caption>
          <thead>
            <tr>
              <th scope="col" className="num">
                Replicates
              </th>
              <th scope="col" className="num">
                Depth ×
              </th>
              <th scope="col" className="num">
                Cost
              </th>
              <th scope="col" className="num">
                Power
              </th>
              <th scope="col">Reaches target</th>
              <th scope="col">Chosen</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={`${r.R}-${r.m}`} aria-current={r.chosen ? 'true' : undefined}>
                <td className="num">{r.R}</td>
                <td className="num">{fmtValue(r.m)}</td>
                <td className="num">{fmtCost(r.cost)}</td>
                <td className="num">{fmtPower(r.power)}</td>
                <td>{r.reachesTarget ? CHECK : ''}</td>
                <td>{r.chosen ? CHECK : ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
