// SC-16 to SC-23 (builder spec 9.4): the draft editor over the fake service.
import { EditorView } from '@codemirror/view';
import { act, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { Problem } from '../../src/api/service';
import { LOGIC_NAME_RULE, PUBLISH_TEXT } from '../../src/domain/drafts';
import { NO_MANIFEST } from '../../src/domain/upload';
import { problemHint } from '../../src/domain/validation';
import { NO_PROBLEMS } from '../../src/screens/builder/ChecksPanel';
import { LEAVE_TITLE } from '../../src/screens/builder/DraftEditor';
import { PREVIEW_STALE } from '../../src/screens/builder/PreviewPanel';
import { STALE_TEXT } from '../../src/screens/builder/ValidationPanel';
import { FakeAnalysisService, problem } from '../fake-service';
import { renderApp } from '../render';
import { builder, crashedLog } from '../tiny-builder';

const ID = builder.draft.id;
const EDITOR = `/drafts/${ID}`;
const JOB = 'job_000000000101'; // the fake's first new id
const SPEC = builder.files['adapter.yaml'] ?? '';

/** The fake with its putDraftFile held until `release()`. */
function gated(fake: FakeAnalysisService) {
  const put = fake.putDraftFile.bind(fake);
  const gate = { release: (): void => undefined };
  fake.putDraftFile = async (...args) => {
    await new Promise<void>((resolve) => (gate.release = resolve));
    return put(...args);
  };
  return gate;
}

/** The editor of `path` once its text is loaded. */
async function editorOf(path: string): Promise<EditorView> {
  const content = await screen.findByRole('textbox', { name: `Editor for ${path}` });
  const view = EditorView.findFromDOM(content);
  if (view === null) throw new Error(`no editor for ${path}`);
  await waitFor(() => expect(view.state.readOnly).toBe(false));
  return view;
}

/** Replace the editor's text, as typing would. */
function typeText(view: EditorView, text: string): void {
  act(() => view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: text } }));
}

const saveStatus = () => document.querySelector('.save-status')?.textContent ?? '';
const puts = (fake: FakeAnalysisService) => fake.callsOf('putDraftFile').map((a) => a[2]);
const stage = (name: string) => screen.getByRole('listitem', { name: `Stage ${name}` });

/** Open the editor on a panel, its adapter.yaml loaded. */
async function openEditor(fake: FakeAnalysisService, panel?: string) {
  const view = renderApp(fake, panel ? `${EDITOR}?panel=${panel}` : EDITOR);
  const editor = await editorOf('adapter.yaml');
  return { ...view, editor };
}

/** Validate from the bar and send the whole scripted job. */
async function validateAll(fake: FakeAnalysisService, user: ReturnType<typeof renderApp>['user']) {
  await user.click(screen.getByRole('button', { name: 'Validate' }));
  await waitFor(() => expect(fake.openSubscriptions).toBe(1));
  act(() => fake.advanceJob(JOB, 100));
}

describe('DraftEditor: files and autosave', () => {
  it('SC-16 typing shows Unsaved, Saving, Saved; the fast checks appear in the Checks panel', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const gate = gated(fake);
    const { editor } = await openEditor(fake);
    expect(saveStatus()).toBe('Saved');
    expect(screen.getByText(NO_PROBLEMS)).toBeInTheDocument();
    const fastProblem = builder.draftNew.problems[0] as Problem;
    fake.setFastProblems(ID, [fastProblem]);

    typeText(editor, `${SPEC}# edited\n`);
    expect(saveStatus()).toBe('Unsaved');
    expect(screen.getByRole('button', { name: /adapter\.yaml.*unsaved/ })).toBeInTheDocument();
    await waitFor(() => expect(saveStatus()).toBe('Saving…'), { timeout: 2000 });
    act(() => gate.release());
    await waitFor(() => expect(saveStatus()).toBe('Saved'));
    expect(puts(fake)).toEqual([`${SPEC}# edited\n`]);
    expect(await screen.findByText(fastProblem.detail)).toBeInTheDocument();
    expect(screen.queryByText(NO_PROBLEMS)).toBeNull();
  });

  it('switching files saves first; a failed save keeps the file open with its error', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { user, router, editor } = await openEditor(fake);
    // Every save is refused until `refuse` is lifted (the autosave may come first, or not).
    let refuse = true;
    const put = fake.putDraftFile.bind(fake);
    fake.putDraftFile = (...args) => {
      if (refuse) fake.failNext('putDraftFile', problem(413, 'UPLOAD_TOO_LARGE', 'too large'));
      return put(...args);
    };
    typeText(editor, 'too: big\n');
    await user.click(screen.getByRole('button', { name: /^features\.star/ }));
    expect(await screen.findByText('too large', { selector: 'p' })).toBeVisible();
    expect(saveStatus()).toBe('Save failed');
    expect(router.state.location.search).toBe('');

    refuse = false;
    await user.click(screen.getByRole('button', { name: /^features\.star/ }));
    await editorOf('logic/features.star');
    expect(router.state.location.search).toBe('?file=logic%2Ffeatures.star');
    expect(new Set(puts(fake))).toEqual(new Set(['too: big\n']));
    expect((await fake.getDraftFile(ID, 'adapter.yaml')).text).toBe('too: big\n');
  });

  it('the outline moves the cursor to a line; a function opens its def', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { user, editor } = await openEditor(fake);
    const outline = screen.getByRole('navigation', { name: 'Outline' });
    await user.click(within(outline).getByRole('button', { name: 'n_groups' }));
    const cursorLine = (v: EditorView) => v.state.doc.lineAt(v.state.selection.main.head).number;
    expect(cursorLine(editor)).toBe(SPEC.split('\n').indexOf('  n_groups:') + 1);

    await user.click(within(outline).getByRole('button', { name: 'uaug_oof()' }));
    const star = await editorOf('logic/features.star');
    const def = (builder.files['logic/features.star'] ?? '').split('\n');
    await waitFor(() => expect(def[cursorLine(star) - 1]).toMatch(/^def uaug_oof\(/));
  });

  it('SC-17 New file helpers creates logic/helpers.star and opens it; Bad-Name is refused first', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { user, router } = await openEditor(fake);
    await user.click(screen.getByRole('button', { name: 'New file' }));
    await user.type(screen.getByLabelText('New logic file'), 'Bad-Name');
    await user.click(screen.getByRole('button', { name: 'Create' }));
    expect(screen.getByRole('alert')).toHaveTextContent(LOGIC_NAME_RULE);
    expect(fake.callsOf('putDraftFile')).toEqual([]);

    await user.clear(screen.getByLabelText('New logic file'));
    await user.type(screen.getByLabelText('New logic file'), 'helpers');
    await user.click(screen.getByRole('button', { name: 'Create' }));
    await editorOf('logic/helpers.star');
    expect(fake.callsOf('putDraftFile')).toEqual([[ID, 'logic/helpers.star', '']]);
    expect(router.state.location.search).toBe('?file=logic%2Fhelpers.star');
    expect(screen.getByRole('button', { name: /^helpers\.star/ })).toHaveAttribute(
      'aria-current',
      'true',
    );

    await user.click(screen.getByRole('button', { name: 'Delete logic/helpers.star' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }));
    await editorOf('adapter.yaml');
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: /^helpers\.star/ })).toBeNull(),
    );
    expect(fake.callsOf('deleteDraftFile')).toEqual([[ID, 'logic/helpers.star']]);
  });

  it('SC-22 leaving with unsaved text asks; Cancel stays, Leave navigates', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    gated(fake); // the save never ends: the text stays unsaved
    const { user, router, editor } = await openEditor(fake);
    typeText(editor, 'unsaved: true\n');
    await user.click(screen.getByRole('link', { name: 'Adapters' }));
    expect(screen.getByRole('dialog', { name: LEAVE_TITLE })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(router.state.location.pathname).toBe(EDITOR);

    await user.click(screen.getByRole('link', { name: 'Adapters' }));
    await user.click(screen.getByRole('button', { name: 'Leave' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/adapters'));
  });

  it('SC-23 a fixture folder without manifest.toml is refused before any call; a valid one uploads', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { user } = await openEditor(fake);
    const picked = (path: string) => {
      const file = new File(['x,y'], path.split('/').at(-1) ?? path);
      Object.defineProperty(file, 'webkitRelativePath', { value: path });
      return file;
    };
    const folder = screen.getByLabelText('Fixture folder');
    await user.upload(folder, [picked('fx/r1.csv'), picked('fx/sub/manifest.toml')]);
    expect(screen.getByRole('alert')).toHaveTextContent(NO_MANIFEST);
    expect(screen.getByRole('button', { name: 'Upload folder' })).toBeDisabled();
    expect(fake.callsOf('uploadFixture')).toEqual([]);

    await user.upload(folder, [picked('fx/manifest.toml'), picked('fx/r1.csv')]);
    await user.click(screen.getByRole('button', { name: 'Upload folder' }));
    expect(await screen.findByRole('progressbar', { name: 'Upload' })).toHaveAttribute(
      'aria-valuenow',
      '100',
    );
    expect(await screen.findByText('2 files, 6 bytes')).toBeInTheDocument();
    const [, files] = fake.callsOf('uploadFixture')[0] as [string, { path: string }[]];
    expect(files.map((f) => f.path)).toEqual(['manifest.toml', 'r1.csv']);
  });

  it('a draft that does not exist shows NotFound', async () => {
    renderApp(FakeAnalysisService.tinyBuilder(), '/drafts/draft_missing');
    expect(await screen.findByRole('heading', { name: 'Not found' })).toBeInTheDocument();
  });

  it('a path outside adapter.yaml and logic/ is replaced by adapter.yaml', async () => {
    const { router } = renderApp(
      FakeAnalysisService.tinyBuilder(),
      `${EDITOR}?file=fixture%2Fr1.csv`,
    );
    await editorOf('adapter.yaml');
    expect(router.state.location.search).toBe('');
  });

  it('the name in the header renames the draft: unsaved text is saved first, then adapter.yaml reloads with the new name', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { user, editor } = await openEditor(fake);
    typeText(editor, `${SPEC}# unsaved\n`);
    const name = screen.getByRole('textbox', { name: 'Adapter name' });
    await user.clear(name);
    await user.type(name, 'renamed_adapter{Enter}');
    await waitFor(() => expect(fake.callsOf('renameDraft')).toHaveLength(1));
    const order = fake.calls.map((c) => c.method).filter((m) => /putDraftFile|renameDraft/.test(m));
    expect(order).toEqual(['putDraftFile', 'renameDraft']);
    expect(fake.callsOf('renameDraft')[0]).toEqual([
      ID,
      { name: 'renamed_adapter', version: builder.draft.version },
    ]);
    await waitFor(() => expect(editor.state.doc.toString()).toContain('\nname: renamed_adapter\n'));
    expect(editor.state.doc.toString()).toContain('# unsaved');
    expect(screen.getByRole('textbox', { name: 'Adapter name' })).toHaveValue('renamed_adapter');
  });

  it('a taken name shows its problem and keeps what was typed; Escape restores the name', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { user } = await openEditor(fake);
    const name = screen.getByRole('textbox', { name: 'Adapter name' });
    await user.clear(name);
    await user.type(name, 'ribo{Enter}');
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'adapter ribo (built-in) already exists',
    );
    expect(name).toHaveValue('ribo');
    await user.type(name, '{Escape}');
    expect(name).toHaveValue(builder.draft.name);
  });
});

describe('DraftEditor: validation, preview and publish', () => {
  it('SC-18 Validate saves first, shows the stages as they finish, then the report; an edit makes it stale', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { user, editor } = await openEditor(fake);
    typeText(editor, `${SPEC}# before validating\n`);
    await user.click(screen.getByRole('button', { name: 'Validate' }));
    await waitFor(() => expect(fake.openSubscriptions).toBe(1));
    const order = fake.calls
      .map((c) => c.method)
      .filter((m) => /putDraftFile|validateDraft/.test(m));
    expect(order).toEqual(['putDraftFile', 'validateDraft']);
    // The URL (?panel=) updates asynchronously.
    await waitFor(() =>
      expect(screen.getByRole('tab', { name: 'Validation' })).toHaveAttribute(
        'aria-selected',
        'true',
      ),
    );
    expect(within(stage('spec')).getByText('Running')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Validating…' })).toBeDisabled();

    act(() => fake.advanceJob(JOB, 1));
    expect(within(stage('spec')).getByText('OK')).toBeInTheDocument();
    expect(within(stage('logic')).getByText('Running')).toBeInTheDocument();
    act(() => fake.advanceJob(JOB, 1));
    expect(within(stage('logic')).getByText('OK')).toBeInTheDocument();
    expect(saveStatus()).toBe('Saved · Validating: build');

    act(() => fake.advanceJob(JOB, 100));
    expect(await screen.findByText('Passed')).toBeInTheDocument();
    expect(screen.getByRole('table', { name: 'Conformance checks' })).toBeInTheDocument();
    for (const name of ['spec', 'logic', 'build', 'conformance']) {
      expect(within(stage(name)).getByText('OK')).toBeInTheDocument();
    }
    const publish = screen.getByRole('button', { name: 'Publish' });
    await waitFor(() => expect(publish).toBeEnabled());

    typeText(editor, `${SPEC}# after validating\n`);
    expect(await screen.findByText(STALE_TEXT, { selector: 'span' })).toBeInTheDocument();
    expect(publish).toBeDisabled();
    expect(publish).toHaveAccessibleDescription(PUBLISH_TEXT.STALE);
  });

  it('SC-19 a failing job shows STARLARK_RUNTIME with its hint at the build stage', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    fake.scriptNextJob(builder.jobFailed, builder.reportFailed);
    const { user, router } = await openEditor(fake, 'validation');
    await validateAll(fake, user);
    expect(await screen.findByText('Failed', { selector: 'strong' })).toBeInTheDocument();
    const build = stage('build');
    expect(within(build).getByText('STARLARK_RUNTIME')).toBeInTheDocument();
    expect(within(build).getByText(problemHint('STARLARK_RUNTIME') ?? '')).toBeInTheDocument();
    expect(within(stage('conformance')).getByText('Skipped')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Publish' })).toHaveAccessibleDescription(
      PUBLISH_TEXT.FAILED,
    );

    await user.click(within(build).getByRole('button', { name: 'logic/features.star:23:12' }));
    const star = await editorOf('logic/features.star');
    expect(router.state.location.search).toContain('file=logic%2Ffeatures.star');
    await waitFor(() =>
      expect(star.state.doc.lineAt(star.state.selection.main.head).number).toBe(23),
    );
    expect(document.querySelector('.cm-problem-line')).toHaveAttribute(
      'title',
      builder.reportFailed.problems[0]?.detail,
    );
  });

  it('a crashed job shows its LIMIT_EXCEEDED problem at the stage it stopped in', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const crash = crashedLog('LIMIT_EXCEEDED');
    const error = crash.find((e) => e.type === 'job.error')?.data as Problem;
    fake.scriptNextJob(crash, { ...builder.reportFailed, problems: [error], stages: [] });
    const { user } = await openEditor(fake, 'validation');
    await validateAll(fake, user);
    await screen.findByText('Failed', { selector: 'strong' });
    const build = stage('build');
    expect(within(build).getByText('Failed')).toBeInTheDocument();
    expect(within(build).getByText(problemHint('LIMIT_EXCEEDED') ?? '')).toBeInTheDocument();
    expect(within(stage('logic')).getByText('OK')).toBeInTheDocument();
  });

  it('SC-20 Preview shows the table and the distribution; after an edit it is stale', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { user, editor } = await openEditor(fake, 'preview');
    await user.selectOptions(screen.getByLabelText('Feature'), 'uaug_oof');
    await user.clear(screen.getByLabelText('Units'));
    await user.type(screen.getByLabelText('Units'), '5');
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    const table = await screen.findByRole('table', { name: 'Units of uaug_oof' });
    expect(within(table).getAllByRole('row')).toHaveLength(6);
    expect(screen.getByText('Missing')).toBeInTheDocument();
    expect(fake.callsOf('previewFeature')).toEqual([[ID, 'uaug_oof', 5]]);

    typeText(editor, `${SPEC}# changed\n`);
    expect(await screen.findByText('Stale')).toHaveAttribute('title', PREVIEW_STALE);
    await user.click(screen.getByRole('button', { name: 'Preview again' }));
    await waitFor(() => expect(screen.queryByText('Stale')).toBeNull());
    expect(fake.callsOf('previewFeature')).toHaveLength(2);

    await user.selectOptions(screen.getByLabelText('Feature'), 'uaug');
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByText(problemHint('SPEC_INVALID') ?? '')).toBeInTheDocument();
  });

  it('SC-21 Publish is disabled with its reason until a passing validation; publishing opens the adapter', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { user, router } = await openEditor(fake);
    const publish = screen.getByRole('button', { name: 'Publish' });
    expect(publish).toBeDisabled();
    expect(publish).toHaveAccessibleDescription(PUBLISH_TEXT.NEVER_VALIDATED);

    await validateAll(fake, user);
    await waitFor(() => expect(publish).toBeEnabled());
    expect(publish).toHaveAccessibleDescription(PUBLISH_TEXT.READY);
    await user.click(publish);
    const dialog = await screen.findByRole('dialog', { name: 'Publish adapter' });
    expect(dialog).toHaveTextContent('Published versions cannot be changed.');
    await user.click(within(dialog).getByRole('button', { name: 'Publish' }));

    const { name, version } = builder.draft;
    await waitFor(() =>
      expect(`${router.state.location.pathname}${router.state.location.search}`).toBe(
        `/adapters/${name}?version=${version}`,
      ),
    );
    expect(await screen.findByText(`Published ${name} ${version}`)).toBeInTheDocument();
  });

  it('deleting the draft asks, then returns to the adapter list', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { user, router } = await openEditor(fake);
    await user.click(screen.getByRole('button', { name: 'Delete draft' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/adapters'));
    expect(fake.callsOf('deleteDraft')).toEqual([[ID]]);
  });
});
