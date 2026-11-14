// /adapters/new (builder spec 7.3): a draft from the template, as the next version of a stored
// adapter (`?base=<name>` preselects it), or from an exported zip.
import { useId, useState, type FormEvent } from 'react';
import { useNavigate, useSearchParams } from 'react-router';

import type { AdapterInfo, AdapterRef } from '../../api/service';
import { adapterNameError } from '../../domain/drafts';
import { compareVersions, nextPatch, parseVersion } from '../../domain/semver';
import { useAdapterVersions, useCreateDraft } from '../../state/builder-hooks';
import { useAdapters } from '../../state/hooks';
import { Skeleton } from '../../ui/feedback';
import { ProblemPanel } from '../../ui/ProblemPanel';
import { Tabs } from '../../ui/Tabs';
import { draftPath } from '../common';
import { ImportZip } from './ImportZip';

type Mode = 'blank' | 'version' | 'import';

const MODES: readonly { id: Mode; title: string }[] = [
  { id: 'blank', title: 'Blank' },
  { id: 'version', title: 'New version of' },
  { id: 'import', title: 'Import zip' },
];

export const FIRST_VERSION = '1.0.0';
export const VERSION_RULE = 'Use the form 1.0.0';

export function NewDraft() {
  const base = useSearchParams()[0].get('base');
  const [mode, setMode] = useState<Mode>(base === null ? 'blank' : 'version');
  return (
    <>
      <h1>New adapter</h1>
      <Tabs label="How to start the draft" tabs={MODES} selected={mode} onSelect={setMode} />
      <div role="tabpanel" aria-label={MODES.find((m) => m.id === mode)?.title}>
        {mode === 'blank' ? <DraftForm initialVersion={FIRST_VERSION} /> : null}
        {mode === 'version' ? <VersionOf initial={base} /> : null}
        {mode === 'import' ? (
          <section className="section">
            <p>An adapter exported as a zip becomes a new draft with its files and fixture.</p>
            <ImportZip />
          </section>
        ) : null}
      </div>
    </>
  );
}

/** The stored adapters to start from; built-ins have no stored definition to copy. */
function VersionOf({ initial }: { initial: string | null }) {
  const adapters = useAdapters();
  const [chosen, setChosen] = useState(initial);
  if (adapters.isPending) return <Skeleton height="2rem" lines={2} />;
  if (adapters.isError) return <ProblemPanel error={adapters.error} />;
  const stored = adapters.data.filter((a) => a.kind === 'stored');
  const name = stored.find((a) => a.name === chosen)?.name ?? stored[0]?.name;
  if (name === undefined) {
    return (
      <section className="section">
        <p className="muted">No adapter is published from a draft yet.</p>
      </section>
    );
  }
  return (
    <section className="section">
      <div className="field">
        <label htmlFor="base-adapter">Adapter</label>
        <select id="base-adapter" value={name} onChange={(e) => setChosen(e.target.value)}>
          {stored.map((a) => (
            <option key={a.name} value={a.name}>
              {a.name}
            </option>
          ))}
        </select>
      </div>
      <BaseVersions key={name} name={name} />
    </section>
  );
}

function BaseVersions({ name }: { name: string }) {
  const versions = useAdapterVersions(name);
  if (versions.isPending) return <Skeleton height="2rem" />;
  if (versions.isError) return <ProblemPanel error={versions.error} />;
  const known = versions.data.map((v) => v.version);
  const latest = [...known].sort(compareVersions).at(-1);
  if (latest === undefined) return null;
  return (
    <DraftForm
      fixedName={name}
      base={{ name, version: latest }}
      known={known}
      initialVersion={nextPatch(known)}
    />
  );
}

interface DraftFormProps {
  /** The name of a new version (the base's); a blank draft asks for one. */
  fixedName?: string;
  base?: AdapterRef;
  /** Published versions of the name, for the next free one after a 409. */
  known?: readonly string[];
  initialVersion: string;
}

function DraftForm({ fixedName, base, known, initialVersion }: DraftFormProps) {
  const create = useCreateDraft();
  const navigate = useNavigate();
  const adapters = useAdapters();
  const ids = useId();
  const [typedName, setTypedName] = useState('');
  const [version, setVersion] = useState(initialVersion);
  const name = fixedName ?? typedName;

  const nameError = fixedName === undefined && name !== '' ? adapterNameError(name) : null;
  const versionError = version !== '' && parseVersion(version) === null ? VERSION_RULE : null;
  const valid = adapterNameError(name) === null && parseVersion(version) !== null;
  const exists = create.error?.code === 'ADAPTER_EXISTS' ? create.error : null;
  const published: AdapterInfo | undefined = adapters.data?.find((a) => a.name === name);
  const next = nextPatch([version, ...(known ?? (published ? [published.version] : []))]);

  function submit(e: FormEvent) {
    e.preventDefault();
    create.mutate(
      { name, version, base: base ?? null },
      { onSuccess: (draft) => void navigate(draftPath(draft.id)) },
    );
  }

  function changeVersion(value: string) {
    create.reset();
    setVersion(value);
  }

  return (
    <form className={fixedName === undefined ? 'section' : undefined} onSubmit={submit}>
      {base ? (
        <p className="note">
          Copies {base.name} {base.version} with its logic and fixture.
        </p>
      ) : null}
      {fixedName === undefined ? (
        <div className="field">
          <label htmlFor={`${ids}-name`}>Name</label>
          <input
            id={`${ids}-name`}
            type="text"
            value={typedName}
            aria-invalid={nameError !== null}
            aria-describedby={nameError ? `${ids}-name-error` : undefined}
            onChange={(e) => {
              create.reset();
              setTypedName(e.target.value);
            }}
          />
          {nameError ? (
            <p id={`${ids}-name-error`} className="field-error">
              {nameError}
            </p>
          ) : null}
        </div>
      ) : null}
      <div className="field">
        <label htmlFor={`${ids}-version`}>Version</label>
        <input
          id={`${ids}-version`}
          type="text"
          value={version}
          aria-invalid={versionError !== null || exists !== null}
          aria-describedby={versionError || exists ? `${ids}-version-error` : undefined}
          onChange={(e) => changeVersion(e.target.value)}
        />
        {versionError ? (
          <p id={`${ids}-version-error`} className="field-error">
            {versionError}
          </p>
        ) : null}
        {exists ? (
          <div id={`${ids}-version-error`} className="field-error row" role="alert">
            <span>{exists.detail ?? exists.title}</span>
            {published?.kind === 'builtin' ? null : (
              <button type="button" onClick={() => changeVersion(next)}>
                Use {next}
              </button>
            )}
          </div>
        ) : null}
      </div>
      <button type="submit" className="primary" disabled={!valid || create.isPending}>
        {create.isPending ? 'Creating…' : 'Create draft'}
      </button>
      {create.isError && exists === null ? <ProblemPanel error={create.error} /> : null}
    </form>
  );
}
