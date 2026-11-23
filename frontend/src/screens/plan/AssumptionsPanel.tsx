// Every assumption of the plan with its source, never collapsed (planning frontend spec 5.4,
// F-4, W-3).
import type { PlanResponse, PresetInfo } from '../../api/service';
import { assumptionRows } from '../../domain/plan/results';
import { GuessChip, SourceChip } from '../../ui/chips';

export function AssumptionsPanel({
  response,
  presets,
}: {
  response: PlanResponse;
  presets: readonly PresetInfo[];
}) {
  const rows = assumptionRows(response.assumptions, presets);
  return (
    <section className="section" aria-labelledby="plan-assumptions">
      <h2 id="plan-assumptions">Assumptions</h2>
      <div className="table-wrap">
        <table>
          <caption className="visually-hidden">
            What the plan rests on, and where each value comes from
          </caption>
          <thead>
            <tr>
              <th scope="col">Assumption</th>
              <th scope="col">Value</th>
              <th scope="col">Source</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.name} data-assumption={row.name}>
                {row.value === null ? (
                  <td colSpan={2}>{row.label}</td>
                ) : (
                  <>
                    <td>{row.label}</td>
                    <td>{row.value}</td>
                  </>
                )}
                <td>
                  <span className="row tight">
                    <SourceChip text={row.badge} />
                    {row.preset === null ? null : <small className="note">{row.preset}</small>}
                    {row.guess ? <GuessChip /> : null}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
