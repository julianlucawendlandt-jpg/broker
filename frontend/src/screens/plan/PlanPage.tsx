// /plan: plan an experiment (planning frontend spec). Inputs on the left, results on the right;
// the plan lives in the URL (F-5) and is answered as the inputs change (F-1).
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { useLocation, useNavigate } from 'react-router';

import type { PlanResponse } from '../../api/service';
import {
  browserProblems,
  choosePreset,
  fromQuery,
  placeProblem,
  toBody,
  toQuery,
  withPreset,
  type PlanState,
} from '../../domain/plan/planState';
import { planToml } from '../../domain/plan/planToml';
import { assumptionText } from '../../domain/plan/results';
import { parseCell } from '../../domain/real';
import { fmtValue } from '../../domain/plan/units';
import { stableJson } from '../../domain/settings';
import { usePlan, usePlanPresets } from '../../state/plan-hooks';
import { copyText } from '../../ui/clipboard';
import { downloadText } from '../../ui/download';
import { Skeleton } from '../../ui/feedback';
import { ProblemPanel } from '../../ui/ProblemPanel';
import { AssumptionsPanel } from './AssumptionsPanel';
import { CeilingNotice } from './CeilingNotice';
import { CostForm } from './CostForm';
import { DesignFrontier } from './DesignFrontier';
import { EffectInput } from './EffectInput';
import type { Messages } from './fields';
import { PlanHeadline } from './PlanHeadline';
import { PresetPicker } from './PresetPicker';
import { AdvancedFields, ScenarioForm } from './ScenarioForm';

export const PREVIOUS_INPUTS = 'For the previous inputs';
const FIX_INPUTS = 'The plan appears once the marked inputs are filled in.';
const ADVANCED = new Set(['baseline', 'nFolds', 'seed', 'alpha']);

/** The response's depth_p90_p10 as the unevenness line shows it ("13"). */
function spreadRatio(response: PlanResponse | null): string | null {
  const text = response === null ? null : assumptionText(response, 'depth_p90_p10');
  const ratio = text === null ? null : parseCell(text);
  return typeof ratio === 'number' ? fmtValue(ratio, 2) : null;
}

export function PlanPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const [initial] = useState(() => fromQuery(location.search));
  const [stored, setStored] = useState<PlanState>(initial.state);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [copied, setCopied] = useState<boolean | null>(null);
  const presets = usePlanPresets();
  const presetList = useMemo(() => presets.data ?? [], [presets.data]);

  // Without the presets, None is the only preset: its values are the person's to enter.
  const presetsFailed = presets.isError;
  const effective = useCallback(
    (s: PlanState) => (presetsFailed && s.preset !== null ? choosePreset(s, null, undefined) : s),
    [presetsFailed],
  );
  const state = effective(stored);
  const current = presetList.find((p) => p.name === state.preset);
  const shown = withPreset(state, current);
  const edit = useCallback(
    (change: (s: PlanState) => PlanState) => setStored((s) => change(effective(s))),
    [effective],
  );

  const problems = browserProblems(state);
  const body = problems.length === 0 ? toBody(state) : null;
  const key = body === null ? null : stableJson(body);
  const query = toQuery(state);
  const queryRef = useRef(query);
  useEffect(() => {
    queryRef.current = query;
  }, [query]);
  // After each answer the URL is the plan's (replaceState: typing does not fill Back).
  const onAnswered = useCallback(() => {
    const search = queryRef.current;
    void navigate({ search: search === '' ? '' : `?${search}` }, { replace: true });
  }, [navigate]);
  const answer = usePlan(body, onAnswered);

  const serviceError = answer.error !== null && answer.errorKey === key ? answer.error : null;
  const invalid = serviceError?.code === 'PLAN_INVALID' ? serviceError : null;
  const placed = (invalid?.problems ?? []).map(placeProblem);
  const messages: Messages = {};
  for (const p of placed) if (p.field !== null) messages[p.field] ??= p.message;
  for (const p of problems) messages[p.field] = p.message;
  const unplaced = placed.filter((p) => p.field === null).map((p) => p.message);
  const advancedError = Object.keys(messages).some((f) => ADVANCED.has(f));

  const response = answer.response;
  const stale = response !== null && answer.responseKey !== key;
  const previous = stale && (problems.length > 0 || serviceError !== null);
  const form = { state: shown, messages, edit };

  const link = () => {
    const url = new URL(
      `${location.pathname}${query === '' ? '' : `?${query}`}`,
      window.location.href,
    );
    void copyText(url.toString()).then(setCopied);
  };

  return (
    <section>
      <h1>Plan an experiment</h1>
      {initial.notice ? <p className="banner">{initial.notice}</p> : null}
      <div className="plan-layout">
        <form className="plan-inputs" onSubmit={(e) => e.preventDefault()} aria-label="Plan inputs">
          <PresetPicker
            presets={presetList}
            value={state.preset}
            failed={presets.isError}
            error={messages.preset}
            onChange={(name) => edit((s) => choosePreset(s, name, current))}
          />
          <ScenarioForm {...form} spreadRatio={spreadRatio(response)} />
          <EffectInput {...form} />
          <CostForm {...form} />
          <details
            open={advancedOpen || advancedError}
            onToggle={(e) => setAdvancedOpen(e.currentTarget.open)}
          >
            <summary>More settings</summary>
            <AdvancedFields {...form} />
          </details>
        </form>

        <div className="plan-results">
          <p role="status" aria-live="polite" className="note">
            {answer.updating ? 'Updating…' : ''}
          </p>
          {serviceError !== null && invalid === null ? (
            <>
              <ProblemPanel error={serviceError} />
              {serviceError.status === 0 || serviceError.status >= 500 ? (
                <button type="button" onClick={answer.retry}>
                  Retry
                </button>
              ) : null}
            </>
          ) : null}
          {invalid !== null && unplaced.length > 0 ? (
            <ProblemPanel error={{ ...invalid, detail: null, problems: unplaced }} />
          ) : null}
          {response === null ? (
            problems.length > 0 ? (
              <p className="note">{FIX_INPUTS}</p>
            ) : serviceError === null ? (
              <Skeleton height="8rem" lines={3} />
            ) : null
          ) : (
            <div className={stale ? 'dimmed' : undefined} aria-busy={answer.updating}>
              {previous ? <p className="note">{PREVIOUS_INPUTS}</p> : null}
              <PlanHeadline response={response} />
              <CeilingNotice response={response} presets={presetList} />
              <AssumptionsPanel response={response} presets={presetList} />
              <DesignFrontier response={response} />
              <div className="row">
                <button type="button" onClick={link}>
                  Copy link
                </button>
                <button
                  type="button"
                  disabled={answer.responseBody === null}
                  onClick={() =>
                    answer.responseBody &&
                    downloadText('plan.toml', planToml(answer.responseBody), 'application/toml')
                  }
                >
                  Download plan.toml
                </button>
                {copied === null ? null : (
                  <small className="note">{copied ? 'Copied' : 'Copy failed'}</small>
                )}
              </div>
              <p className="note">
                Plan id <span className="mono">{response.plan_id}</span>
              </p>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
