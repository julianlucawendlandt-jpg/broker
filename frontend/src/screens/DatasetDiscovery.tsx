// Feature discovery on a dataset (discovery spec 10.3, docs/DISCOVERY_SPEC_CHANGES.md; DS-24
// in docs/DATA_SPEC_CHANGES.md): a run's module, params and scheme, the run's progress, the
// dataset's runs, and a run's review with the selection that becomes a learned set. Nothing
// here shows a number computed on units a run did not consume (I-7).
import { useId, useMemo, useState, type FormEvent } from 'react';

import type {
  ApiError,
  Dataset,
  DiscoveryModuleInfo,
  DiscoveryRequest,
  LearnedSetInfo,
  RunSummary,
  SchemeType,
  Selection,
} from '../api/service';
import {
  allowedSchemes,
  candidateRecords,
  CANDIDATE_COLUMNS,
  consumptionText,
  initialValues,
  paramsFormModel,
  paramsOf,
  scoreText,
  selectionValid,
  UnsupportedSchema,
  weakCostText,
  weakSelected,
  type FieldModel,
  type FieldValue,
} from '../domain/discovery';
import { isJobTerminal } from '../domain/jobProgress';
import { parseNumber, toNumber } from '../domain/real';
import { problemHint } from '../domain/validation';
import {
  useCreateLearnedSet,
  useDiscoveryJob,
  useDiscoveryModules,
  useDiscoveryRun,
  useDiscoveryRuns,
  useStartDiscovery,
} from '../state/discovery-hooks';
import { DataTable } from '../ui/DataTable';
import { ProgressBar, Skeleton } from '../ui/feedback';
import { ProblemPanel } from '../ui/ProblemPanel';
import { StageList } from './problems';

export const NO_MODULES = 'The service offers no discovery module.';
export const JOB_RUNNING = 'A discovery job is already running on this dataset.';
export const NO_RUNS = 'No discovery run on this data yet.';

const SCHEME_TEXT: Partial<Record<string, string>> = {
  adaptive: 'Adaptive: uses only as many units as it needs',
  blind: 'Blind: reads sequences only, so it may use every unit',
};
const MAX_SEED = 2 ** 31 - 1;
const ignoreLocation = () => undefined;

export function DatasetDiscovery({ dataset }: { dataset: Dataset }) {
  const runs = useDiscoveryRuns(dataset.id);
  const modules = useDiscoveryModules();
  const start = useStartDiscovery();
  const jobId = start.data?.job_id ?? null;
  const progress = useDiscoveryJob(dataset.id, jobId);
  const [chosen, setChosen] = useState<string | null>(null);

  let body;
  if (runs.isPending || modules.isPending) body = <Skeleton height="1.5rem" lines={4} />;
  else if (runs.isError) body = <ProblemPanel error={runs.error} />;
  else if (modules.isError) body = <ProblemPanel error={modules.error} />;
  else {
    const busy = start.isPending || (progress !== null && !isJobTerminal(progress.status));
    // The run reviewed: the one chosen, else the newest.
    const shown =
      [chosen, runs.data[0]?.run_id].find(
        (r) => r != null && runs.data.some((x) => x.run_id === r),
      ) ?? null;
    body = (
      <>
        <RunForm
          modules={modules.data}
          busy={busy}
          onRun={(request) => start.mutate({ ...request, dataset: dataset.id })}
        />
        {start.isError ? <JobError error={start.error} /> : null}
        {progress === null ? null : (
          <StageList
            rows={progress.stages}
            problems={progress.error ? [progress.error] : []}
            onLocation={ignoreLocation}
          />
        )}
        <Runs runs={runs.data} shown={shown} onShow={setChosen} />
        {shown === null || busy ? null : <RunReview key={shown} runId={shown} />}
      </>
    );
  }
  return (
    <section className="section" aria-label="Discovery">
      <h2 style={{ marginTop: 0 }}>Discovery</h2>
      <p className="muted">
        Looks for candidate features on this dataset&apos;s data. A run&apos;s selection becomes a
        learned set, which a dataset build names; the units the run consumed are masked there.
      </p>
      {body}
    </section>
  );
}

/** A refused request: a job running is a note, anything else the problem. */
function JobError({ error }: { error: ApiError }) {
  if (error.code === 'JOB_ACTIVE') return <p className="note">{JOB_RUNNING}</p>;
  return <ProblemPanel error={error} hint={problemHint(error.code)} />;
}

function RunForm({
  modules,
  busy,
  onRun,
}: {
  modules: readonly DiscoveryModuleInfo[];
  busy: boolean;
  onRun: (request: Omit<DiscoveryRequest, 'dataset'>) => void;
}) {
  const ids = useId();
  const [name, setName] = useState(modules[0]?.name ?? '');
  const info = modules.find((m) => m.name === name);
  if (info === undefined) return <p className="muted">{NO_MODULES}</p>;
  return (
    <>
      <h3>Run discovery</h3>
      <div className="field">
        <label htmlFor={`${ids}-module`}>Discovery module</label>
        <select id={`${ids}-module`} value={name} onChange={(e) => setName(e.target.value)}>
          {modules.map((m) => (
            <option key={m.name} value={m.name}>
              {m.name} {m.version}
            </option>
          ))}
        </select>
        <small className="muted">{info.description}</small>
      </div>
      <RunSettings key={info.name} info={info} busy={busy} onRun={onRun} />
    </>
  );
}

type FormModel = { fields: FieldModel[] } | { problems: string[] };

function formModel(info: DiscoveryModuleInfo): FormModel {
  try {
    return { fields: paramsFormModel(info.params_schema, info.defaults) };
  } catch (e) {
    if (e instanceof UnsupportedSchema) return { problems: e.problems };
    throw e;
  }
}

/** The params, scheme and seed of one module's run. */
function RunSettings({
  info,
  busy,
  onRun,
}: {
  info: DiscoveryModuleInfo;
  busy: boolean;
  onRun: (request: Omit<DiscoveryRequest, 'dataset'>) => void;
}) {
  const ids = useId();
  const model = useMemo(() => formModel(info), [info]);
  const schemes = allowedSchemes(info);
  const [values, setValues] = useState<Record<string, FieldValue>>(() =>
    'fields' in model ? initialValues(model.fields) : {},
  );
  const [scheme, setScheme] = useState<SchemeType>(schemes[0] ?? 'adaptive');
  const [seed, setSeed] = useState('0');
  const [problems, setProblems] = useState<string[]>([]);

  if ('problems' in model) {
    return (
      <p className="field-error" role="alert">
        The parameters of {info.name} cannot be shown: {model.problems.join('; ')}
      </p>
    );
  }
  const { fields } = model;

  function submit(e: FormEvent) {
    e.preventDefault();
    const params = paramsOf(fields, values);
    const n = parseNumber(seed.trim());
    const seedOk = n !== null && Number.isInteger(n) && n >= 0 && n <= MAX_SEED;
    const found = [
      ...(params.ok ? [] : params.problems),
      ...(seedOk ? [] : [`Seed: an integer in 0 .. ${MAX_SEED}`]),
    ];
    setProblems(found);
    if (params.ok && seedOk)
      onRun({ module: info.name, params: params.params, scheme: { type: scheme, seed: n } });
  }

  const set = (field: string, value: FieldValue) => setValues((v) => ({ ...v, [field]: value }));
  return (
    <form onSubmit={submit} aria-label="Run discovery" noValidate>
      {fields.map((f) => (
        <ParamField
          key={f.name}
          field={f}
          value={values[f.name]}
          onChange={(v) => set(f.name, v)}
        />
      ))}
      <div className="field">
        <label htmlFor={`${ids}-scheme`}>Scheme</label>
        <select
          id={`${ids}-scheme`}
          value={scheme}
          onChange={(e) => setScheme(e.target.value as SchemeType)}
        >
          {schemes.map((s) => (
            <option key={s} value={s}>
              {SCHEME_TEXT[s] ?? s}
            </option>
          ))}
        </select>
      </div>
      <div className="field">
        <label htmlFor={`${ids}-seed`}>Seed</label>
        <input
          id={`${ids}-seed`}
          type="number"
          min={0}
          max={MAX_SEED}
          step={1}
          value={seed}
          onChange={(e) => setSeed(e.target.value)}
        />
      </div>
      {problems.length > 0 ? (
        <ul className="field-error" role="alert">
          {problems.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      ) : null}
      <button type="submit" className="primary" disabled={busy}>
        Run discovery
      </button>
    </form>
  );
}

function ParamField({
  field,
  value,
  onChange,
}: {
  field: FieldModel;
  value: FieldValue | undefined;
  onChange: (value: FieldValue) => void;
}) {
  const id = useId();
  const note = field.description ? <small className="muted">{field.description}</small> : null;
  if (field.kind === 'boolean') {
    return (
      <div className="field">
        <label className="row" style={{ gap: '0.35rem' }}>
          <input
            type="checkbox"
            checked={value === true}
            onChange={(e) => onChange(e.target.checked)}
          />
          {field.label}
        </label>
        {note}
      </div>
    );
  }
  return (
    <div className="field">
      <label htmlFor={id}>{field.label}</label>
      {field.kind === 'enum' ? (
        <select id={id} value={String(value ?? '')} onChange={(e) => onChange(e.target.value)}>
          {field.options.map((o) => (
            <option key={o} value={o}>
              {o}
            </option>
          ))}
        </select>
      ) : (
        <input
          id={id}
          type="number"
          step={field.kind === 'integer' ? 1 : 'any'}
          min={field.min ?? undefined}
          max={field.max ?? undefined}
          required={field.required}
          value={String(value ?? '')}
          onChange={(e) => onChange(e.target.value)}
        />
      )}
      {note}
    </div>
  );
}

/** The runs, newest first; one is reviewed below. */
function Runs({
  runs,
  shown,
  onShow,
}: {
  runs: readonly RunSummary[];
  shown: string | null;
  onShow: (runId: string) => void;
}) {
  if (runs.length === 0) return <p className="muted">{NO_RUNS}</p>;
  return (
    <>
      <h3>Runs</h3>
      <ul className="plain">
        {runs.map((r) => (
          <li key={r.run_id} className="row">
            <button
              type="button"
              className="link mono"
              title={r.run_id}
              aria-current={r.run_id === shown ? 'true' : undefined}
              onClick={() => onShow(r.run_id)}
            >
              {r.run_id.slice(0, 12)}
            </button>
            <span>
              {r.module.name} {r.module.version}: {r.n_strong} STRONG of {r.n_candidates}
            </span>
          </li>
        ))}
      </ul>
    </>
  );
}

type SelectionKind = Selection['kind'];

const SELECTION_KINDS: readonly { id: SelectionKind; title: string }[] = [
  { id: 'all_strong', title: 'All STRONG' },
  { id: 'top_n', title: 'Top N' },
  { id: 'keys', title: 'Checked rows' },
];

/** A run's review: how much data it used, its candidates, and the selection to keep. */
function RunReview({ runId }: { runId: string }) {
  const ids = useId();
  const run = useDiscoveryRun(runId);
  const modules = useDiscoveryModules();
  const apply = useCreateLearnedSet(runId);
  const [kind, setKind] = useState<SelectionKind>('all_strong');
  const [checked, setChecked] = useState<ReadonlySet<string>>(new Set());
  const [n, setN] = useState('5');
  const [includeWeak, setIncludeWeak] = useState(false);
  const [prefix, setPrefix] = useState('disc_');

  if (run.isPending) return <Skeleton height="1.5rem" lines={3} />;
  if (run.isError) return <ProblemPanel error={run.error} hint={problemHint(run.error.code)} />;
  const detail = run.data;
  const rows = detail.candidates;
  const dropped = new Set(rows.filter((r) => r.status === 'DROPPED').map((r) => r.key));
  const selection: Selection =
    kind === 'keys'
      ? { kind, keys: [...checked] }
      : kind === 'top_n'
        ? { kind, n: Number(n), include_weak: includeWeak }
        : { kind, include_weak: includeWeak };
  const check = selectionValid(rows, selection);
  const cost = check.ok ? weakCostText(weakSelected(rows, check.keys)) : null;
  const score = scoreText(modules.data ?? [], detail.module.name);

  function toggle(key: string) {
    setChecked((current) => {
      const next = new Set(current);
      if (!next.delete(key)) next.add(key);
      return next;
    });
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    apply.mutate({ selection, name_prefix: prefix.trim() });
  }

  return (
    <section aria-label={`Run ${runId}`}>
      <h3 className="row">
        Run <span className="mono">{runId.slice(0, 12)}</span>
      </h3>
      <p className="muted">
        {detail.module.name} {detail.module.version}, scheme {String(detail.scheme.type)}
        {detail.outcome_blind ? ' (never saw profiles)' : ''}
      </p>
      <ProgressBar
        value={toNumber(detail.consumption.fraction) ?? 0}
        label="Discovery units used"
      />
      <p className="note">{consumptionText(detail.consumption)}</p>
      {score === null ? null : <p className="note">{score}</p>}
      <DataTable
        columns={CANDIDATE_COLUMNS}
        rows={candidateRecords(rows)}
        caption="Candidates"
        select={
          kind === 'keys'
            ? {
                keyColumn: 'key',
                selected: checked,
                onToggle: toggle,
                enabled: (r) => !dropped.has(String(r.key)),
              }
            : undefined
        }
      />
      <form onSubmit={submit} aria-label="Make a learned set">
        <fieldset className="row">
          <legend>Select</legend>
          {SELECTION_KINDS.map((s) => (
            <label key={s.id} className="row" style={{ gap: '0.25rem' }}>
              <input
                type="radio"
                name={`${ids}-selection`}
                checked={kind === s.id}
                onChange={() => setKind(s.id)}
              />
              {s.title}
            </label>
          ))}
        </fieldset>
        {kind === 'top_n' ? (
          <div className="field">
            <label htmlFor={`${ids}-n`}>N</label>
            <input
              id={`${ids}-n`}
              type="number"
              min={1}
              step={1}
              value={n}
              onChange={(e) => setN(e.target.value)}
            />
          </div>
        ) : null}
        {kind === 'keys' ? null : (
          <label className="row" style={{ gap: '0.35rem' }}>
            <input
              type="checkbox"
              checked={includeWeak}
              onChange={(e) => setIncludeWeak(e.target.checked)}
            />
            Include WEAK candidates
          </label>
        )}
        {cost ? <p className="note">{cost}</p> : null}
        {check.ok ? null : (
          <p className="field-error" role="alert">
            {check.reason}
          </p>
        )}
        <div className="field">
          <label htmlFor={`${ids}-prefix`}>Feature name prefix</label>
          <input
            id={`${ids}-prefix`}
            type="text"
            value={prefix}
            onChange={(e) => setPrefix(e.target.value)}
          />
        </div>
        <button type="submit" className="primary" disabled={!check.ok || apply.isPending}>
          Make learned set
        </button>
        {apply.isError ? <JobError error={apply.error} /> : null}
        {apply.data === undefined ? null : <LearnedSetMade set={apply.data} />}
      </form>
    </section>
  );
}

/** The learned set made: what a dataset build names to use its features. */
function LearnedSetMade({ set }: { set: LearnedSetInfo }) {
  return (
    <p className="note" role="status">
      Learned set <code>{set.id}</code>: {set.features.length} features, {set.n_consumed} units
      consumed ({set.exclusion === 'MASK' ? 'masked' : 'dropped'} where a build uses it). Name it in
      the manifest&apos;s <code>learned_sets</code> to build with it.
    </p>
  );
}
