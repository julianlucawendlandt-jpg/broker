import { OUTCOME_BLURB, OUTCOME_ORDER } from '../domain/findings';
import { GLOSSARY } from '../domain/glossary';
import { useAtLeast } from '../ui/level';
import { OutcomeChip } from '../ui/parts';

export function Guide() {
  const exact = useAtLeast('detailed');
  return (
    <>
      <h1>How to read the results</h1>
      <p className="muted" style={{ maxWidth: 720 }}>
        The analysis asks one question per marker: if a model knows whether a run has this
        marker, does it predict the run’s outcome better on cases it has never seen, by more
        than chance allows? The answer is one of the outcomes below.
      </p>

      <div className="panel">
        <h2>The outcomes</h2>
        <ul className="list">
          {OUTCOME_ORDER.map((o) => (
            <li key={o} style={{ alignItems: 'flex-start' }}>
              <div style={{ width: 210, flex: 'none' }}>
                <OutcomeChip outcome={o} />
              </div>
              <div className="small">{OUTCOME_BLURB[o]}</div>
            </li>
          ))}
        </ul>
      </div>

      <div className="panel">
        <h2>How the test works</h2>
        <ol className="small" style={{ paddingLeft: 18 }}>
          <li>
            <strong>Find.</strong> On request (<em>Find step patterns</em> on a workflow’s page),
            step patterns are searched for automatically on a share of the cases. An analysis that
            tests them leaves the runs of those cases out.
          </li>
          <li>
            <strong>Predict.</strong> The remaining runs are split by case into five groups. A
            model learns from four groups and predicts the fifth, once with and once without the
            marker. The difference is the prediction improvement.
          </li>
          <li>
            <strong>Shuffle.</strong> The marker is shuffled between runs hundreds of times and the
            prediction repeated. If the real marker beats nearly all shuffled versions, the link is
            not chance.
          </li>
          <li>
            <strong>Correct.</strong> With many markers, some would pass by luck. The bar is raised
            with the number of markers tested.
          </li>
          <li>
            <strong>Check power.</strong> For markers that do not pass, simulations show whether a
            link of the target size would have been found. If yes, the marker is ruled out; if
            not, the result is inconclusive.
          </li>
        </ol>
      </div>

      <div className="panel">
        <h2>Terms</h2>
        <dl className="facts">
          {Object.values(GLOSSARY).map((t) => (
            <div key={t.term} style={{ display: 'contents' }}>
              <dt style={{ fontWeight: 600, color: 'var(--ink)' }}>{t.term}</dt>
              <dd className="small" style={{ marginBottom: 10 }}>
                {t.plain}
                {exact && t.exact ? (
                  <div className="muted" style={{ marginTop: 4 }}>
                    <em>{t.exact}</em>
                  </div>
                ) : null}
              </dd>
            </div>
          ))}
        </dl>
        {!exact ? (
          <p className="muted small">Switch to “Detailed” at the top for the exact definitions.</p>
        ) : null}
      </div>

      <div className="panel">
        <h2>What this does not tell you (yet)</h2>
        <ul className="small" style={{ paddingLeft: 18 }}>
          <li>
            <strong>Cause or consequence.</strong> A retry branch is linked to failure because it
            reacts to a wrong answer, not because it causes one. Check where the marker sits in
            the run.
          </li>
          <li>
            <strong>Direction and rates.</strong> Whether runs with a marker fail more or less
            often, and how often, is not reported by the service yet.
          </li>
          <li>
            <strong>Markers that overlap.</strong> Several markers can describe the same thing
            (a path and the value it records). They are tested one at a time.
          </li>
        </ul>
      </div>
    </>
  );
}
