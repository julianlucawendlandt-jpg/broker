// /datasets/:id/run (spec 7.5): the settings form, the spec preview, and Start run.
import { zodResolver } from '@hookform/resolvers/zod';
import { useMemo } from 'react';
import { Controller, useForm, useWatch, type Control, type Resolver } from 'react-hook-form';
import { Link, useNavigate, useParams } from 'react-router';
import type { z } from 'zod';

import type { AdapterInfo, AnalysisSettings, Dataset, SettingInfo } from '../api/service';
import {
  describeChange,
  diffSettings,
  formatValue,
  HYPOTHESES,
  initialSettings,
  readOnlyKeys,
  settingsSchema,
  stableJson,
  toFormValues,
  type FormValues,
  type SettingsValues,
} from '../domain/settings';
import { useAdapters, useCreateRun, useDataset, useSpecPreview } from '../state/hooks';
import { Skeleton, Spinner } from '../ui/feedback';
import { ProblemPanel } from '../ui/ProblemPanel';
import { LoadFailure } from './common';

/** Fieldsets of the form, in order; settings in none of them go to "Other". */
const GROUPS: readonly { title: string; names: readonly string[] }[] = [
  { title: 'Hypotheses', names: [HYPOTHESES] },
  { title: 'Baseline and strata', names: ['baseline_covariates', 'strata'] },
  {
    title: 'Statistics',
    names: ['alpha', 'delta_star', 'power_target', 'agreement_threshold', 'prior_sd', 'se_max'],
  },
  { title: 'Resampling', names: ['n_perm', 'n_boot', 'n_sim', 'seed'] },
  { title: 'Resolution', names: ['bin_widths', 'depth_fractions'] },
  { title: 'Design', names: ['design_space', 'prices'] },
];

function grouped(settings: readonly SettingInfo[]) {
  const placed = new Set(GROUPS.flatMap((g) => g.names));
  const pick = (names: readonly string[]) => settings.filter((s) => names.includes(s.name));
  return [
    ...GROUPS.map((g) => ({ title: g.title, settings: pick(g.names) })),
    { title: 'Other', settings: settings.filter((s) => !placed.has(s.name)) },
  ].filter((g) => g.settings.length > 0);
}

export function RunSetup() {
  const id = useParams().id ?? '';
  const dataset = useDataset(id);
  const adapters = useAdapters();
  if (dataset.isError) return <LoadFailure error={dataset.error} />;
  if (adapters.isError) return <ProblemPanel error={adapters.error} />;
  if (dataset.isPending || adapters.isPending) return <Skeleton height="2rem" lines={6} />;
  const ds = dataset.data;
  const adapter = adapters.data.find((a) => a.name === ds.adapter.name);
  if (adapter === undefined) {
    return (
      <ProblemPanel
        error={{
          status: 0,
          code: 'UNKNOWN_ADAPTER',
          title: 'Adapter not available',
          detail: `The server has no adapter ${ds.adapter.name}.`,
        }}
      />
    );
  }
  return <SetupForm key={ds.id} ds={ds} adapter={adapter} />;
}

type Schema = ReturnType<typeof settingsSchema>;

/** Each field parsed on its own: the values that parse, and whether all did. */
function parseFields(schema: Schema, values: FormValues) {
  const shape = schema.shape as Record<string, z.ZodType>;
  const parsed: SettingsValues = {};
  let valid = true;
  for (const [name, field] of Object.entries(shape)) {
    const result = field.safeParse(values[name]);
    if (result.success) parsed[name] = result.data;
    else valid = false;
  }
  return { parsed, valid };
}

function SetupForm({ ds, adapter }: { ds: Dataset; adapter: AdapterInfo }) {
  const navigate = useNavigate();
  const create = useCreateRun();
  const initial = useMemo(() => initialSettings(adapter, ds), [adapter, ds]);
  const initialForm = useMemo(() => toFormValues(adapter, initial), [adapter, initial]);
  const schema = useMemo(() => settingsSchema(adapter, ds), [adapter, ds]);
  const form = useForm<FormValues>({
    defaultValues: initialForm,
    mode: 'onChange',
    // The schema takes any input (it preprocesses the text of each field); the form gives it
    // FormValues, which its resolver type cannot express.
    resolver: zodResolver(schema) as unknown as Resolver<FormValues>,
  });
  const values = useWatch({ control: form.control }) as FormValues;
  const { parsed, valid } = useMemo(() => parseFields(schema, values), [schema, values]);
  const diff: AnalysisSettings = useMemo(() => diffSettings(initial, parsed), [initial, parsed]);
  const { query: preview, settling } = useSpecPreview(ds.id, diff, valid);
  const readOnly = readOnlyKeys(adapter, initial);
  const errors = form.formState.errors;
  // Changed: a value that parses and differs from the manifest's, or text that does not parse
  // and differs from the manifest's text (an invalid edit can be reset too).
  const isChanged = (name: string) =>
    Object.hasOwn(parsed, name)
      ? Object.hasOwn(diff, name)
      : stableJson(values[name]) !== stableJson(initialForm[name]);

  function start() {
    create.mutate(
      { datasetId: ds.id, settings: diff },
      { onSuccess: (run) => void navigate(`/runs/${encodeURIComponent(run.id)}`) },
    );
  }

  return (
    <>
      <h1>
        New run of <Link to={`/datasets/${encodeURIComponent(ds.id)}`}>{ds.dataset_id}</Link>
      </h1>
      <div className="grid-2">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            start();
          }}
          noValidate
        >
          {grouped(adapter.settings).map((group) => (
            <fieldset key={group.title}>
              <legend>{group.title}</legend>
              {group.settings.map((s) => (
                <Field
                  key={s.name}
                  setting={s}
                  ds={ds}
                  control={form.control}
                  register={form.register}
                  changed={isChanged(s.name)}
                  error={errors[s.name]?.message}
                  onReset={() =>
                    form.setValue(s.name, initialForm[s.name] ?? '', {
                      shouldValidate: true,
                      shouldDirty: true,
                    })
                  }
                />
              ))}
            </fieldset>
          ))}
          {readOnly.length > 0 ? (
            <fieldset>
              <legend>From the manifest (not editable here)</legend>
              <dl className="facts">
                {readOnly.map((k) => (
                  <div key={k} style={{ display: 'contents' }}>
                    <dt>{k}</dt>
                    <dd>
                      <code>{formatValue(initial[k])}</code>
                    </dd>
                  </div>
                ))}
              </dl>
            </fieldset>
          ) : null}
          <Changes initial={initial} diff={diff} />
          <div className="row">
            <button
              type="submit"
              className="primary"
              disabled={!valid || preview.isError || create.isPending}
            >
              {create.isPending ? 'Starting…' : 'Start run'}
            </button>
          </div>
          {create.isError ? <ProblemPanel error={create.error} /> : null}
        </form>
        <Preview preview={preview} settling={settling} valid={valid} />
      </div>
    </>
  );
}

function Changes({ initial, diff }: { initial: SettingsValues; diff: AnalysisSettings }) {
  const keys = Object.keys(diff);
  return (
    <section className="section" aria-label="Changed settings">
      <h3 style={{ marginTop: 0 }}>Changed settings</h3>
      {keys.length === 0 ? (
        <p className="muted">None: the run uses the manifest's settings.</p>
      ) : (
        <ul>
          {keys.map((k) => (
            <li key={k}>
              <code>{describeChange(k, initial[k], (diff as Record<string, unknown>)[k])}</code>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

interface FieldProps {
  setting: SettingInfo;
  ds: Dataset;
  control: Control<FormValues>;
  register: ReturnType<typeof useForm<FormValues>>['register'];
  changed: boolean;
  error: string | undefined;
  onReset: () => void;
}

function Field({ setting, ds, control, register, changed, error, onReset }: FieldProps) {
  const id = `setting-${setting.name}`;
  const errorId = `${id}-error`;
  const reset = changed ? (
    <button type="button" className="link" onClick={onReset} aria-label={`Reset ${setting.name}`}>
      Reset
    </button>
  ) : null;
  const message = error ? (
    <span id={errorId} className="field-error" role="alert">
      {error}
    </span>
  ) : null;

  if (setting.name === HYPOTHESES) {
    return (
      <div className={changed ? 'field changed' : 'field'}>
        <Controller
          control={control}
          name={HYPOTHESES}
          render={({ field }) => {
            const checked = Array.isArray(field.value) ? field.value : [];
            return (
              <div
                role="group"
                aria-label="Hypotheses"
                aria-describedby={error ? errorId : undefined}
              >
                {ds.hypotheses.map((h) => (
                  <label key={h.name} className="row" style={{ gap: '0.4rem' }}>
                    <input
                      type="checkbox"
                      checked={checked.includes(h.name)}
                      onChange={(e) =>
                        field.onChange(
                          e.target.checked
                            ? ds.hypotheses
                                .map((x) => x.name)
                                .filter((n) => n === h.name || checked.includes(n))
                            : checked.filter((n) => n !== h.name),
                        )
                      }
                    />
                    <span>
                      <strong>{h.name}</strong> <span className="muted">{h.description}</span>
                    </span>
                  </label>
                ))}
              </div>
            );
          }}
        />
        {reset}
        {message}
      </div>
    );
  }

  const object = setting.type === 'object';
  const hint = setting.type === 'list' ? ' (comma-separated)' : object ? ' (JSON)' : '';
  const props = {
    id,
    ...register(setting.name),
    'aria-invalid': error ? true : undefined,
    'aria-describedby': error ? errorId : undefined,
  };
  return (
    <div className={changed ? 'field changed' : 'field'}>
      <label htmlFor={id}>
        {setting.name}
        <span className="muted">{hint}</span>
      </label>
      {object ? <textarea rows={2} {...props} /> : <input type="text" {...props} />}
      {reset}
      {message}
    </div>
  );
}

function Preview({
  preview,
  settling,
  valid,
}: {
  preview: ReturnType<typeof useSpecPreview>['query'];
  settling: boolean;
  valid: boolean;
}) {
  const stale = settling || preview.isFetching || preview.isPlaceholderData || !valid;
  return (
    <section className="section" aria-label="Preview" aria-busy={stale}>
      <h2 style={{ marginTop: 0 }}>
        Preview {preview.isFetching ? <Spinner label="Updating preview" /> : null}
      </h2>
      {preview.isError ? <ProblemPanel error={preview.error} /> : null}
      {!valid ? <p className="note">Fix the marked settings to update the preview.</p> : null}
      {preview.data === undefined ? (
        preview.isError ? null : (
          <Skeleton height="1.5rem" lines={3} />
        )
      ) : (
        <div className={stale ? 'dimmed' : undefined}>
          <p>
            <strong>{preview.data.specs.length}</strong>{' '}
            {preview.data.specs.length === 1 ? 'spec' : 'specs'},{' '}
            <strong>{preview.data.n_tasks}</strong> tasks
          </p>
          <div className="cards">
            {preview.data.specs.map((s) => (
              <div key={s.spec_id} className="card">
                <dl className="facts">
                  <dt>Spec</dt>
                  <dd>
                    <code>{s.spec_id}</code>
                  </dd>
                  <dt>Hypotheses</dt>
                  <dd>{s.hypotheses.join(', ')}</dd>
                  <dt>Bundles</dt>
                  <dd>
                    {Object.entries(s.bundles)
                      .map(([k, v]) => `${k}: ${v.join(', ')}`)
                      .join('; ') || '—'}
                  </dd>
                  <dt>Strata</dt>
                  <dd>{s.strata ?? '—'}</dd>
                  <dt>Tasks</dt>
                  <dd>{s.n_tasks}</dd>
                </dl>
              </div>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
