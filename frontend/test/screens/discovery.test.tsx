// SC-24 to SC-30 (discovery spec 10.4): the Discovery panel, the hypotheses mode, discovered
// entries in the outline and the editor, and the stale banner, over the fake service on the
// captured demo draft.
import { EditorView } from '@codemirror/view';
import { act, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { DiscoveryModuleInfo, RunDetail } from '../../src/api/service';
import { rerunRequest, weakCostText } from '../../src/domain/discovery';
import { CLEAR_TITLE, STATUS_TEXT } from '../../src/screens/builder/DiscoveryPanel';
import { FakeAnalysisService } from '../fake-service';
import { renderApp } from '../render';
import { discovery } from '../tiny-discovery';
import { copy } from '../tiny-ribo';

const ID = discovery.draftData.id;
const RUN = discovery.runDetail.run_id;
const APPLIED = discovery.filesApplied['adapter.yaml'] ?? '';
const FIXED = discovery.modules.find((m) => m.name === 'test_fixed') as DiscoveryModuleInfo;

/** The editor of adapter.yaml once its text is loaded. */
async function specEditor(): Promise<EditorView> {
  const content = await screen.findByRole('textbox', { name: 'Editor for adapter.yaml' });
  const view = EditorView.findFromDOM(content);
  if (view === null) throw new Error('no editor');
  await waitFor(() => expect(view.state.readOnly).toBe(false));
  return view;
}

/** The editor on the Discovery panel. */
async function openPanel(fake: FakeAnalysisService, query = 'panel=discovery') {
  const view = renderApp(fake, `/drafts/${ID}?${query}`);
  const editor = await specEditor();
  return { ...view, editor, panel: () => screen.getByRole('tabpanel', { name: 'Discovery' }) };
}

const activeJob = async (fake: FakeAnalysisService) =>
  (await fake.getDraft(ID)).active_job?.job_id ?? '';

/** Run discovery from the panel and send the whole scripted job. */
async function runAll(fake: FakeAnalysisService, user: ReturnType<typeof renderApp>['user']) {
  await user.click(screen.getByRole('button', { name: 'Run discovery' }));
  await waitFor(() => expect(fake.openSubscriptions).toBe(1));
  const job = await activeJob(fake);
  act(() => fake.advanceJob(job, 100));
  await screen.findByText(STATUS_TEXT.PROPOSED);
}

/** The demo run made and applied (all STRONG) on the fake, before any screen. */
async function appliedFake(): Promise<FakeAnalysisService> {
  const fake = FakeAnalysisService.discoveryDemo();
  const { job_id: job } = await fake.startDiscovery(ID, {
    module: 'test_fixed',
    scheme: { type: 'adaptive', seed: 7 },
  });
  fake.advanceJob(job, 100);
  await fake.applyDiscoveryRun(ID, RUN, { selection: { kind: 'all_strong' } });
  return fake;
}

const picked = (path: string) => {
  const file = new File(['x,y'], path.split('/').at(-1) ?? path);
  Object.defineProperty(file, 'webkitRelativePath', { value: path });
  return file;
};

describe('Discovery panel', () => {
  it('SC-24 discovery data: upload with progress, then remove', async () => {
    const fake = FakeAnalysisService.discoveryDemo();
    await fake.deleteDiscoveryData(ID);
    const { user, panel } = await openPanel(fake);
    expect(await within(panel()).findByText(STATUS_TEXT.NONE)).toBeInTheDocument();
    expect(within(panel()).queryByRole('button', { name: 'Run discovery' })).toBeNull();

    const folder = within(panel()).getByLabelText('Discovery data folder');
    await user.upload(folder, [picked('d/manifest.toml'), picked('d/r1.csv')]);
    await user.click(within(panel()).getByRole('button', { name: 'Upload folder' }));
    expect(await within(panel()).findByRole('progressbar', { name: 'Upload' })).toHaveAttribute(
      'aria-valuenow',
      '100',
    );
    expect(await within(panel()).findByText('2 files, 6 bytes')).toBeInTheDocument();
    expect(within(panel()).getByText(STATUS_TEXT.READY)).toBeInTheDocument();
    const [, files] = fake.callsOf('putDiscoveryData')[0] as [string, { path: string }[]];
    expect(files.map((f) => f.path)).toEqual(['manifest.toml', 'r1.csv']);

    await user.click(within(panel()).getByRole('button', { name: 'Remove discovery data' }));
    expect(await within(panel()).findByText(STATUS_TEXT.NONE)).toBeInTheDocument();
  });

  it('SC-25 the params form follows params_schema; bad values are refused before any call', async () => {
    const fake = FakeAnalysisService.discoveryDemo();
    const kmer: DiscoveryModuleInfo = {
      ...FIXED,
      name: 'kmer_scan',
      description: 'Scans k-mers.',
      params_schema: {
        type: 'object',
        properties: {
          k: { type: 'integer', title: 'k-mer length', minimum: 3, maximum: 8 },
          strand: { type: 'string', enum: ['plus', 'both'] },
          gapped: { type: 'boolean', description: 'Allow one gap' },
        },
        required: ['k'],
        additionalProperties: false,
      },
      defaults: { k: 5, strand: 'both' },
    };
    const broken = { ...FIXED, name: 'broken', params_schema: { type: 'object', oneOf: [] } };
    fake.setDiscoveryModules([kmer, broken]);
    const { user, panel } = await openPanel(fake);
    const p = await within(panel()).findByRole('form', { name: 'Run discovery' });
    expect(within(p).getByLabelText('k-mer length')).toHaveValue(5);
    expect(within(p).getByLabelText('strand')).toHaveValue('both');
    expect(within(p).getByLabelText('gapped')).not.toBeChecked();

    await user.clear(within(p).getByLabelText('k-mer length'));
    await user.type(within(p).getByLabelText('k-mer length'), '12');
    await user.click(within(p).getByRole('button', { name: 'Run discovery' }));
    expect(within(p).getByRole('alert')).toHaveTextContent('k-mer length: in 3 .. 8');
    expect(fake.callsOf('startDiscovery')).toEqual([]);

    await user.clear(within(p).getByLabelText('k-mer length'));
    await user.type(within(p).getByLabelText('k-mer length'), '6');
    await user.click(within(p).getByLabelText('gapped'));
    await user.clear(within(p).getByLabelText('Seed'));
    await user.type(within(p).getByLabelText('Seed'), '42');
    await user.click(within(p).getByRole('button', { name: 'Run discovery' }));
    await waitFor(() => expect(fake.callsOf('startDiscovery')).toHaveLength(1));
    expect(fake.callsOf('startDiscovery')[0]?.[1]).toEqual({
      module: 'kmer_scan',
      params: { k: 6, strand: 'both', gapped: true },
      scheme: { type: 'adaptive', seed: 42 },
    });

    // A schema outside the subset is not shown as a form.
    await user.selectOptions(within(panel()).getByLabelText('Discovery module'), 'broken');
    expect(within(panel()).getByRole('alert')).toHaveTextContent('oneOf: unsupported keyword');
  });

  it('SC-26 the scheme select offers only allowed schemes, never insample', async () => {
    const fake = FakeAnalysisService.discoveryDemo();
    const blindOk = {
      ...FIXED,
      name: 'seq_only',
      uses_profiles: false,
      allowed_schemes: ['adaptive', 'blind', 'insample'],
    };
    fake.setDiscoveryModules([FIXED, blindOk]);
    const { user, panel } = await openPanel(fake);
    await within(panel()).findByLabelText('Scheme');
    const options = () =>
      within(within(panel()).getByLabelText('Scheme'))
        .getAllByRole('option')
        .map((o) => (o as HTMLOptionElement).value);
    expect(options()).toEqual(['adaptive']);
    await user.selectOptions(within(panel()).getByLabelText('Discovery module'), 'seq_only');
    expect(options()).toEqual(['adaptive', 'blind']);
  });

  it('SC-27 a run shows its stages live, then its review: consumption, score and candidates', async () => {
    const fake = FakeAnalysisService.discoveryDemo();
    const { user, panel } = await openPanel(fake);
    await user.click(await within(panel()).findByRole('button', { name: 'Run discovery' }));
    await waitFor(() => expect(fake.openSubscriptions).toBe(1));
    expect(fake.callsOf('startDiscovery')[0]?.[1]).toEqual({
      module: 'test_fixed',
      params: {},
      scheme: { type: 'adaptive', seed: 0 },
    });
    expect(within(panel()).getByText(STATUS_TEXT.RUNNING)).toBeInTheDocument();
    expect(within(panel()).getByRole('button', { name: 'Run discovery' })).toBeDisabled();
    const job = await activeJob(fake);
    act(() => fake.advanceJob(job, 3)); // check, build_data
    expect(
      await within(panel()).findByRole('listitem', { name: 'Stage build_data' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Validate' })).toBeDisabled(); // one job per draft
    act(() => fake.advanceJob(job, 100));
    expect(await within(panel()).findByText(STATUS_TEXT.PROPOSED)).toBeInTheDocument();
    for (const stage of ['check', 'build_data', 'run_id', 'step_0', 'write']) {
      expect(within(panel()).getByRole('listitem', { name: `Stage ${stage}` })).toBeInTheDocument();
    }
    const review = await within(panel()).findByRole('region', { name: `Run ${RUN}` });
    expect(
      within(review).getByRole('progressbar', { name: 'Discovery units used' }),
    ).toHaveAttribute('aria-valuenow', '80');
    expect(
      within(review).getByText(/^Used 80% of the discovery units \(1360\) in 1 step/),
    ).toBeInTheDocument();
    expect(
      await within(review).findByText('Score: The score given with each fixed candidate.'),
    ).toBeInTheDocument();
    const table = within(review).getByRole('table');
    expect(within(table).getAllByRole('row')).toHaveLength(1 + 3);
    expect(within(table).getByText('disc_kmer_atgat')).toBeInTheDocument();
  });

  it('SC-28 apply all STRONG: adapter.yaml reloads with discovered entries, badged and read-only', async () => {
    const fake = FakeAnalysisService.discoveryDemo();
    const { user, panel, editor } = await openPanel(fake);
    expect(editor.state.doc.toString()).toBe(discovery.spec);
    await runAll(fake, user);
    const review = await within(panel()).findByRole('region', { name: `Run ${RUN}` });
    await user.click(within(review).getByRole('button', { name: 'Apply' }));
    expect(await within(panel()).findByText(STATUS_TEXT.APPLIED)).toBeInTheDocument();
    expect(fake.callsOf('applyDiscoveryRun')[0]).toEqual([
      ID,
      RUN,
      { selection: { kind: 'all_strong', include_weak: false }, name_prefix: 'disc_' },
    ]);
    // The open buffer held nothing unsaved: it takes the rewritten file.
    await waitFor(() => expect(editor.state.doc.toString()).toBe(APPLIED));
    const outline = screen.getByRole('navigation', { name: 'Outline' });
    const badges = () => within(outline).queryAllByText('discovered');
    expect(badges()).toHaveLength(6); // three features, three catalog entries

    // Typing inside a discovered entry is dropped; elsewhere it is kept.
    const inside = APPLIED.indexOf('disc_kmer_atgat') + 3;
    act(() => editor.dispatch({ changes: { from: inside, insert: 'x' } }));
    expect(editor.state.doc.toString()).toBe(APPLIED);
    act(() => editor.dispatch({ changes: { from: editor.state.doc.length, insert: '# end\n' } }));
    expect(editor.state.doc.toString()).toBe(`${APPLIED}# end\n`);
  });

  it('SC-28 a selection with WEAK candidates states its cost; checked rows apply by key', async () => {
    const fake = FakeAnalysisService.discoveryDemo();
    const detail: RunDetail = copy(discovery.runDetail);
    const weak = detail.candidates[2]!;
    weak.status = 'WEAK';
    weak.strength = 0.6;
    fake.scriptDiscoveryRun(detail);
    const { user, panel } = await openPanel(fake);
    await runAll(fake, user);
    const review = await within(panel()).findByRole('region', { name: `Run ${RUN}` });
    await user.click(within(review).getByLabelText('Include WEAK candidates'));
    expect(within(review).getByText(weakCostText(1)!)).toBeInTheDocument();

    await user.click(within(review).getByLabelText('Checked rows'));
    expect(within(review).getByRole('alert')).toHaveTextContent('the selection holds no candidate');
    expect(within(review).getByRole('button', { name: 'Apply' })).toBeDisabled();
    await user.click(within(review).getByLabelText(`Select ${weak.key}`));
    expect(within(review).getByText(weakCostText(1)!)).toBeInTheDocument();
    await user.clear(within(review).getByLabelText('Feature name prefix'));
    await user.type(within(review).getByLabelText('Feature name prefix'), 'mot_');
    await user.click(within(review).getByRole('button', { name: 'Apply' }));
    await waitFor(() => expect(fake.callsOf('applyDiscoveryRun')).toHaveLength(1));
    expect(fake.callsOf('applyDiscoveryRun')[0]?.[2]).toEqual({
      selection: { kind: 'keys', keys: [weak.key] },
      name_prefix: 'mot_',
    });
  });

  it('SC-29 clear discovery asks first, then restores adapter.yaml; the runs stay', async () => {
    const fake = await appliedFake();
    const { user, panel, editor } = await openPanel(fake);
    expect(editor.state.doc.toString()).toBe(APPLIED);
    await user.click(await within(panel()).findByRole('button', { name: CLEAR_TITLE }));
    const dialog = screen.getByRole('dialog', { name: CLEAR_TITLE });
    await user.click(within(dialog).getByRole('button', { name: 'Clear' }));
    expect(await within(panel()).findByText(STATUS_TEXT.PROPOSED)).toBeInTheDocument();
    expect(fake.callsOf('clearDiscovery')).toEqual([[ID]]);
    await waitFor(() => expect(editor.state.doc.toString()).toBe(discovery.spec));
    expect(within(panel()).getByRole('button', { name: RUN.slice(0, 12) })).toBeInTheDocument();
    expect(within(panel()).queryByRole('button', { name: CLEAR_TITLE })).toBeNull();
  });

  it('SC-30 a stale applied run shows a banner whose Run again repeats it', async () => {
    const fake = await appliedFake();
    fake.makeDiscoveryStale(ID);
    const { user, router } = await openPanel(fake, 'panel=checks');
    const banner = await screen.findByRole('status', { name: 'Stale discovery' });
    expect(banner).toHaveTextContent(STATUS_TEXT.STALE);
    const again = within(banner).getByRole('button', { name: 'Run again' });
    await waitFor(() => expect(again).toBeEnabled());
    await user.click(again);
    await waitFor(() => expect(fake.callsOf('startDiscovery')).toHaveLength(2));
    expect(fake.callsOf('startDiscovery')[1]?.[1]).toEqual(rerunRequest(discovery.runDetail));
    await waitFor(() => expect(router.state.location.search).toContain('panel=discovery'));
  });
});

describe('Hypotheses mode', () => {
  it('Manual hides discovered entries and the Discovery panel; Discovered shows only them', async () => {
    const fake = await appliedFake();
    const { user, router } = await openPanel(fake);
    const outline = screen.getByRole('navigation', { name: 'Outline' });
    const listed = () =>
      within(outline)
        .getAllByRole('button')
        .map((b) => b.textContent);
    await waitFor(() => expect(listed()).toContain('disc_kmer_atgat'));
    expect(listed()).toContain('last3');

    await user.click(within(outline).getByLabelText('Manual'));
    expect(router.state.location.search).toContain('hypotheses=manual');
    expect(listed()).not.toContain('disc_kmer_atgat');
    expect(listed()).toContain('last3');
    expect(screen.queryByRole('tab', { name: 'Discovery' })).toBeNull();
    expect(screen.getByRole('tabpanel', { name: 'Checks' })).toBeInTheDocument();

    await user.click(within(outline).getByLabelText('Discovered'));
    expect(listed()).toContain('disc_kmer_atgat');
    expect(listed()).not.toContain('last3');
    expect(screen.getByRole('tab', { name: 'Discovery' })).toBeInTheDocument();
  });
});
