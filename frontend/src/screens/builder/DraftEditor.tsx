// /drafts/:id (builder spec 7.5): the files, the editor of the open file, and the Checks,
// Validation, Preview and Discovery panels of one draft. `?file=` opens a file (default
// adapter.yaml), `?panel=` a side panel, `?hypotheses=` the hypotheses mode (discovery spec
// 10.3; default both).
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Navigate,
  useBlocker,
  useNavigate,
  useParams,
  useSearchParams,
  type BlockerFunction,
} from 'react-router';

import type { DraftInfo, Problem, SourceLocation } from '../../api/service';
import { outline } from '../../domain/adapterYaml';
import { isHypothesesMode, OWNED_TEXT, type HypothesesMode } from '../../domain/discovery';
import { fileGroups, isEditable, SPEC_FILE } from '../../domain/drafts';
import type { BufferStatus } from '../../domain/editorBuffer';
import { isJobTerminal } from '../../domain/jobProgress';
import { problemHint } from '../../domain/validation';
import {
  useDraft,
  useDraftTexts,
  useEditorBuffer,
  useJobProgress,
  useValidateDraft,
  useValidation,
} from '../../state/builder-hooks';
import { CodeEditor, type Jump, type Marker } from '../../ui/CodeEditor';
import { ConfirmDialog } from '../../ui/ConfirmDialog';
import { Skeleton } from '../../ui/feedback';
import { ProblemPanel } from '../../ui/ProblemPanel';
import { Tabs } from '../../ui/Tabs';
import { draftPath, LoadFailure } from '../common';
import { ChecksPanel } from './ChecksPanel';
import { DiscoveryPanel, StaleBanner } from './DiscoveryPanel';
import { FilePanel } from './FilePanel';
import { Outline } from './Outline';
import { PreviewPanel } from './PreviewPanel';
import { PublishBar } from './PublishBar';
import { ValidationPanel } from './ValidationPanel';

type Panel = 'checks' | 'validation' | 'preview' | 'discovery';

const PANELS: readonly { id: Panel; title: string }[] = [
  { id: 'checks', title: 'Checks' },
  { id: 'validation', title: 'Validation' },
  { id: 'preview', title: 'Preview' },
  { id: 'discovery', title: 'Discovery' },
];

/** The panels of a hypotheses mode: Manual hides the Discovery panel. */
const panelsOf = (mode: HypothesesMode) =>
  mode === 'manual' ? PANELS.filter((p) => p.id !== 'discovery') : PANELS;

/** Statuses whose text the server may not have. */
const UNSAVED: ReadonlySet<BufferStatus> = new Set(['UNSAVED', 'SAVING', 'ERROR']);

export const LEAVE_TITLE = 'Leave with unsaved changes?';
export const ALREADY_RUNNING = 'A validation or discovery job is already running.';

/** The lines of the open file that problems point at. */
function markersOf(path: string, problems: readonly Problem[]): Marker[] {
  return problems.flatMap(({ location, detail }) =>
    location?.path === path && location.line !== null
      ? [{ line: location.line, message: detail }]
      : [],
  );
}

export function DraftEditor() {
  const id = useParams().id ?? '';
  const path = useSearchParams()[0].get('file') ?? SPEC_FILE;
  const draft = useDraft(id);
  if (!isEditable(path)) return <Navigate to={draftPath(id)} replace />;
  if (draft.isPending) return <Skeleton height="6rem" lines={3} />;
  if (draft.isError) return <LoadFailure error={draft.error} />;
  return <Editor draft={draft.data} path={path} />;
}

function Editor({ draft, path }: { draft: DraftInfo; path: string }) {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const requestedMode = params.get('hypotheses');
  const mode: HypothesesMode = isHypothesesMode(requestedMode) ? requestedMode : 'both';
  const panels = panelsOf(mode);
  const panel = panels.find((p) => p.id === params.get('panel'))?.id ?? 'checks';
  const buffer = useEditorBuffer(draft.id, path);
  const validation = useValidation(draft.id);
  const validate = useValidateDraft(draft.id);
  // The validation followed here; a discovery job's progress shows in its panel.
  const active = draft.active_job;
  const jobId = active?.kind === 'validate' ? active.job_id : (validate.data?.job_id ?? null);
  const progress = useJobProgress(draft.id, jobId);
  const [jump, setJump] = useState<(Jump & { path: string }) | null>(null);
  const { flush } = buffer;
  const unsaved = UNSAVED.has(buffer.status);
  const running =
    draft.active_job !== null ||
    validate.isPending ||
    (progress !== null && !isJobTerminal(progress.status));

  const setParam = useCallback(
    (key: string, value: string) =>
      setParams((current) => {
        const next = new URLSearchParams(current);
        next.set(key, value);
        return next;
      }),
    [setParams],
  );

  /** Show a file (at a line) without saving the open one. */
  const show = useCallback(
    (target: string, line?: number) => {
      if (target !== path) setParam('file', target);
      if (line !== undefined) setJump((j) => ({ path: target, line, seq: (j?.seq ?? 0) + 1 }));
    },
    [path, setParam],
  );

  /** Open a file (at a line): the open file is saved first; if that fails, nothing changes. */
  const open = useCallback(
    async (target: string, line?: number) => {
      if (target !== path) {
        try {
          await flush();
        } catch {
          return; // the save error stays under the editor
        }
      }
      show(target, line);
    },
    [path, flush, show],
  );

  const goTo = useCallback(
    ({ path: target, line }: SourceLocation) => {
      if (isEditable(target)) void open(target, line ?? undefined);
    },
    [open],
  );

  const save = useCallback(() => void flush().catch(() => undefined), [flush]);

  async function startValidation() {
    try {
      await flush();
    } catch {
      return;
    }
    setParam('panel', 'validation');
    validate.mutate();
  }

  // The outline and Go to definition read the open text, and the saved text of the others.
  const logicPaths = useMemo(() => fileGroups(draft.files).logic.map((f) => f.path), [draft.files]);
  const paths = useMemo(() => [SPEC_FILE, ...logicPaths], [logicPaths]);
  const saved = useDraftTexts(draft.id, paths);
  const live = buffer.status === 'LOADING' ? null : buffer.text;
  const texts = useMemo(
    () => saved.map((f) => (f.path === path && live !== null ? { path, text: live } : f)),
    [saved, path, live],
  );
  const specText = texts.find((f) => f.path === SPEC_FILE)?.text ?? '';
  const specOutline = useMemo(() => outline(specText), [specText]);
  const report = validation.data ?? null;
  const features =
    report?.dataset?.features.map((f) => f.name) ?? specOutline.features.map((f) => f.name);
  const markers = useMemo(
    () => markersOf(path, [...draft.problems, ...(report?.problems ?? [])]),
    [path, draft.problems, report],
  );
  // Discovered entries of adapter.yaml cannot be typed in.
  const locked = useMemo(
    () =>
      path === SPEC_FILE
        ? specOutline.owned.map(({ line, end }) => ({ line, end, title: OWNED_TEXT }))
        : [],
    [path, specOutline],
  );

  // Leaving with unsaved text asks first: a route change here, closing the tab in the browser.
  const leaving = useRef(false);
  const shouldBlock = useCallback<BlockerFunction>(
    ({ currentLocation, nextLocation }) =>
      !leaving.current && unsaved && currentLocation.pathname !== nextLocation.pathname,
    [unsaved],
  );
  const blocker = useBlocker(shouldBlock);
  const leave = useCallback(
    (to: string) => {
      leaving.current = true;
      void navigate(to);
    },
    [navigate],
  );
  useEffect(() => {
    if (!unsaved) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [unsaved]);

  return (
    <>
      <PublishBar
        draft={draft}
        status={buffer.status}
        progress={progress}
        running={running}
        flush={flush}
        onValidate={() => void startValidation()}
        onLeave={leave}
      />
      {validate.isError ? (
        validate.error.code === 'CONFLICT' ? (
          <p className="note">{ALREADY_RUNNING}</p>
        ) : (
          <ProblemPanel error={validate.error} />
        )
      ) : null}
      {draft.discovery?.stale === true ? (
        <StaleBanner draft={draft} onRerun={() => setParam('panel', 'discovery')} />
      ) : null}
      <div className="builder">
        <div className="builder-files">
          <FilePanel
            draft={draft}
            openPath={path}
            unsaved={unsaved}
            onOpen={(target) => void open(target)}
            onDeleteOpen={async () => {
              await flush().catch(() => undefined);
              show(SPEC_FILE);
            }}
          />
          <Outline
            outline={specOutline}
            logic={texts.filter((f) => f.path !== SPEC_FILE)}
            mode={mode}
            onMode={(next) => setParam('hypotheses', next)}
            onGo={(target, line) => void open(target, line)}
          />
        </div>
        <section className="builder-editor" aria-label={`File ${path}`}>
          <h2 className="mono" style={{ marginTop: 0 }}>
            {path}
          </h2>
          {buffer.loadError ? (
            <ProblemPanel error={buffer.loadError} />
          ) : (
            <CodeEditor
              path={path}
              text={buffer.text}
              readOnly={buffer.status === 'LOADING'}
              onChange={buffer.edit}
              onSave={save}
              markers={markers}
              locked={locked}
              jump={jump?.path === path ? jump : null}
            />
          )}
          {buffer.error ? (
            <ProblemPanel error={buffer.error} hint={problemHint(buffer.error.code)} />
          ) : null}
        </section>
        <section className="builder-side" aria-label="Draft panels">
          <Tabs
            label="Draft panels"
            tabs={panels}
            selected={panel}
            onSelect={(next) => setParam('panel', next)}
          />
          <div role="tabpanel" aria-label={panels.find((p) => p.id === panel)?.title}>
            {panel === 'checks' ? (
              <ChecksPanel problems={draft.problems} unsaved={unsaved} onLocation={goTo} />
            ) : null}
            {panel === 'validation' ? (
              <ValidationPanel draft={draft} progress={progress} onLocation={goTo} />
            ) : null}
            {panel === 'preview' ? (
              <PreviewPanel draft={draft} features={features} flush={flush} onLocation={goTo} />
            ) : null}
            {panel === 'discovery' ? <DiscoveryPanel draft={draft} onLocation={goTo} /> : null}
          </div>
        </section>
      </div>
      {blocker.state === 'blocked' ? (
        <ConfirmDialog
          title={LEAVE_TITLE}
          body={
            <p>
              The last edits of <code>{path}</code> are not saved and will be lost.
            </p>
          }
          confirmLabel="Leave"
          danger
          onConfirm={() => blocker.proceed()}
          onCancel={() => blocker.reset()}
        />
      ) : null}
    </>
  );
}
