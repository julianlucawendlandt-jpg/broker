// The Discovery panel (discovery spec 10.3, docs/DISCOVERY_SPEC_CHANGES.md): the draft's
// discovery data, a run's module, params and scheme, the run's progress, its review with the
// selection to apply, and clearing what discovery wrote. Nothing here shows a number computed
// on units a run did not consume (I-7). Also the editor's banner for a stale applied run.
import { useId, useMemo, useState, type FormEvent } from 'react';

import type {
  ApiError,
  DiscoveryModuleInfo,
  DiscoveryRequest,
  DraftInfo,
  RunSummary,
  SchemeType,
  Selection,
} from '../../api/service';
import {
  allowedSchemes,
  candidateRecords,
  CANDIDATE_COLUMNS,
  consumptionText,
  discoveryStatus,
  initialValues,
  paramsFormModel,
  paramsOf,
  rerunRequest,
  scoreText,
  selectionValid,
  UnsupportedSchema,
  weakCostText,
  weakSelected,
  type DiscoveryStatus,
  type FieldModel,
  type FieldValue,
} from '../../domain/discovery';
import { isJobTerminal } from '../../domain/jobProgress';
import { parseNumber, toNumber } from '../../domain/real';
import { problemHint } from '../../domain/validation';
import {
  useApplyDiscovery,
  useClearDiscovery,
  useDeleteDiscoveryData,
  useDiscovery,
  useDiscoveryModules,
  useDiscoveryRun,
  useJobProgress,
  useStartDiscovery,
  useUploadDiscoveryData,
} from '../../state/builder-hooks';
import { InfoChip, StaleChip } from '../../ui/chips';
import { ConfirmDialog } from '../../ui/ConfirmDialog';
import { DataTable } from '../../ui/DataTable';
import { ProgressBar, Skeleton } from '../../ui/feedback';
import { ProblemPanel } from '../../ui/ProblemPanel';
import { FolderUpload } from './FolderUpload';
import { StageList, type OnLocation } from './problems';

export const STATUS_TEXT: Record<DiscoveryStatus, string> = {
  NONE: 'Upload discovery data to look for candidate features.',
  NO_DATA: 'No discovery data: review the runs, or upload data to run again.',
  READY: 'Ready to run discovery.',
  RUNNING: 'Discovery is running.',
  PROPOSED: 'A run waits for review: select candidates and apply them.',
  APPLIED: 'Discovered features are applied.',
  STALE: 'The data stages changed since this run; run discovery again.',
};
export const NO_MODULES = 'The service offers no discovery module.';
export const JOB_RUNNING = 'A validation or discovery job is already running on this draft.';
export const CLEAR_TITLE = 'Clear discovery';

const SCHEME_TEXT: Partial<Record<string, string>> = {
  adaptive: 'Adaptive: uses only as many units as it needs',
  blind: 'Blind: reads sequences only, so it may use every unit',
};
const MAX_SEED = 2 ** 31 - 1;

export interface DiscoveryPanelProps {
  draft: DraftInfo;
  onLocation: OnLocation;
}

export function DiscoveryPanel({ draft, onLocation }: DiscoveryPanelProps) {
  const state = useDiscovery(draft.id, draft.content_hash);
  const modules = useDiscoveryModules();
  const start = useStartDiscovery(draft.id);
  const active = draft.active_job;
  const jobId = active?.kind === 'discover' ? active.job_id : (start.data?.job_id ?? null);
  const progress = useJobProgress(draft.id, jobId, 'discover');
  const [chosen, setChosen] = useState<string | null>(null);

  if (state.isPending || modules.isPending) return <Skeleton height="1.5rem" lines={4} />;
  if (state.isError) return <ProblemPanel error={state.error} />;
  if (modules.isError) return <ProblemPanel error={modules.error} />;
  const { runs, applied } = state.data;
  const busy =
    active !== null || start.isPending || (progress !== null && !isJobTerminal(progress.status));
  // The run reviewed: the one chosen, else the applied one, else the newest.
  const shown =
    [chosen, applied?.run, runs[0]?.run_id].find(
      (r) => r != null && runs.some((x) => x.run_id === r),
    ) ?? null;

  return (
    <>
      <p>
        <strong>{STATUS_TEXT[discoveryStatus(draft, state.data)]}</strong>
      </p>
      <DiscoveryData draft={draft} busy={busy} />
      {draft.discovery_data === null ? null : (
        <RunForm modules={modules.data} busy={busy} onRun={(request) => start.mutate(request)} />
      )}
      {start.isError ? <JobError error={start.error} /> : null}
      {progress === null ? null : (
        <StageList
          rows={progress.stages}
          problems={progress.error ? [progress.error] : []}
          onLocation={onLocation}
        />
      )}
      <Runs runs={runs} shown={shown} onShow={setChosen} />
      {shown === null || busy ? null : <RunReview key={shown} draft={draft} runId={shown} />}
      {draft.discovery === null ? null : <ClearDiscovery draft={draft} busy={busy} />}
    </>
  );
}

/** A refused request: a job running is a note, anything else the problem. */
function JobError({ error }: { error: ApiError }) {
  if (error.code === 'JOB_ACTIVE') return <p className="note">{JOB_RUNNING}</p>;
  return <ProblemPanel error={error} hint={problemHint(error.code)} />;
}

function DiscoveryData({ draft, busy }: { draft: DraftInfo; busy: boolean }) {
  const upload = useUploadDiscoveryData(draft.id);
  const remove = useDeleteDiscoveryData(draft.id);
  const data = draft.discovery_data;
  return (
    <>
      <h3>Discovery data</h3>
      <p className="note">
        {data === null ? 'None uploaded.' : `${data.n_files} files, ${data.bytes} bytes`}
      </p>
      <FolderUpload
        label="Discovery data folder"
        prompt="Drop the discovery data folder (manifest.toml at its root) here, or choose it:"
        pending={upload.isPending}
        disabled={busy}
        error={upload.error}
        onChoose={upload.reset}
        onUpload={(files, onProgress, done) =>
          upload.mutate({ files, onProgress }, { onSuccess: done })
        }
      />
      {data === null ? null : (
        <button type="button" disabled={busy || remove.isPending} onClick={() => remove.mutate()}>
          Remove discovery data
        </button>
      )}
      {remove.isError ? <JobError error={remove.error} /> : null}
    </>
  );
}

function RunForm({
  modules,
  busy,
  onRun,
}: {
  modules: readonly DiscoveryModuleInfo[];
  busy: boolean;
  onRun: (request: DiscoveryRequest) => void;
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
  onRun: (request: DiscoveryRequest) => void;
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
  if (runs.length === 0) return null;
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
            {r.applied ? (
              <InfoChip text="applied" title="Its selection is in adapter.yaml" />
            ) : null}
            {r.stale ? <StaleChip title={STATUS_TEXT.STALE} /> : null}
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

/** A run's review: how much data it used, its candidates, and the selection to apply. */
function RunReview({ draft, runId }: { draft: DraftInfo; runId: string }) {
  const ids = useId();
  const run = useDiscoveryRun(draft.id, runId, draft.content_hash);
  const modules = useDiscoveryModules();
  const apply = useApplyDiscovery(draft.id);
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
    apply.mutate({ runId, body: { selection, name_prefix: prefix.trim() } });
  }

  return (
    <section aria-label={`Run ${runId}`}>
      <h3 className="row">
        Run <span className="mono">{runId.slice(0, 12)}</span>
        {detail.applied ? (
          <InfoChip text="applied" title="Its selection is in adapter.yaml" />
        ) : null}
        {detail.stale ? <StaleChip title={STATUS_TEXT.STALE} /> : null}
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
      {detail.stale ? <p className="note">{STATUS_TEXT.STALE}</p> : null}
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
      <form onSubmit={submit} aria-label="Apply candidates">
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
        <button
          type="submit"
          className="primary"
          disabled={!check.ok || detail.stale || apply.isPending}
        >
          Apply
        </button>
        {apply.isError ? <JobError error={apply.error} /> : null}
      </form>
    </section>
  );
}

/** Removes every discovered entry, the discovery block and learned/ (data and runs stay). */
function ClearDiscovery({ draft, busy }: { draft: DraftInfo; busy: boolean }) {
  const clear = useClearDiscovery(draft.id);
  const [asking, setAsking] = useState(false);
  return (
    <>
      <button type="button" disabled={busy || clear.isPending} onClick={() => setAsking(true)}>
        {CLEAR_TITLE}
      </button>
      {clear.isError ? <JobError error={clear.error} /> : null}
      {asking ? (
        <ConfirmDialog
          title={CLEAR_TITLE}
          body={
            <p>
              Remove the discovered features and catalog entries from <code>adapter.yaml</code> and
              their files under <code>learned/</code>? The discovery data and the runs stay.
            </p>
          }
          confirmLabel="Clear"
          danger
          onConfirm={() => {
            setAsking(false);
            clear.mutate();
          }}
          onCancel={() => setAsking(false)}
        />
      ) : null}
    </>
  );
}

/**
 * Above the editor while the applied run is stale: its data stages changed. Run again repeats
 * the run's module, params and scheme on the current data stages.
 */
export function StaleBanner({ draft, onRerun }: { draft: DraftInfo; onRerun: () => void }) {
  const runId = draft.discovery?.run ?? null;
  const run = useDiscoveryRun(draft.id, runId, draft.content_hash);
  const start = useStartDiscovery(draft.id);
  const ready =
    run.data !== undefined && draft.discovery_data !== null && draft.active_job === null;
  return (
    <div className="banner" role="status" aria-label="Stale discovery">
      <span className="row">
        <StaleChip title={STATUS_TEXT.STALE} />
        <span>{STATUS_TEXT.STALE}</span>
        <button
          type="button"
          disabled={!ready || start.isPending}
          title={draft.discovery_data === null ? 'Upload discovery data first' : undefined}
          onClick={() => {
            if (run.data === undefined) return;
            start.mutate(rerunRequest(run.data), { onSuccess: onRerun });
          }}
        >
          Run again
        </button>
      </span>
      {start.isError ? <JobError error={start.error} /> : null}
    </div>
  );
}
