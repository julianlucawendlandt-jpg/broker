// SC-25 to SC-28 (discovery spec 10.4; DS-24: discovery runs on datasets): the dataset page's
// Discovery panel over the fake service on the captured demo dataset; and the hypotheses mode
// and read-only discovered entries of a v1 draft written by discovery on drafts. SC-24 (the
// draft's discovery data), SC-29 (clearing) and SC-30 (the stale banner) went with discovery
// on drafts.
import { EditorView } from '@codemirror/view';
import { act, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { DiscoveryModuleInfo, RunDetail } from '../../src/api/service';
import { weakCostText } from '../../src/domain/discovery';
import { JOB_RUNNING, NO_RUNS } from '../../src/screens/DatasetDiscovery';
import { FakeAnalysisService } from '../fake-service';
import { renderApp } from '../render';
import { builder } from '../tiny-builder';
import { discovery } from '../tiny-discovery';
import { copy } from '../tiny-ribo';

const DATASET = discovery.dataset.id;
const RUN = discovery.runDetail.run_id;
const FIXED = discovery.modules.find((m) => m.name === 'test_fixed') as DiscoveryModuleInfo;

/** The dataset page and its Discovery panel. */
async function openPanel(fake: FakeAnalysisService) {
  const view = renderApp(fake, `/datasets/${DATASET}`);
  const panel = await screen.findByRole('region', { name: 'Discovery' });
  expect(panel).toBeInTheDocument();
  return { ...view, panel: () => screen.getByRole('region', { name: 'Discovery' }) };
}

const lastJob = (fake: FakeAnalysisService) => fake.latestJob;

/** Run discovery from the panel and send the whole scripted job. */
async function runAll(fake: FakeAnalysisService, user: ReturnType<typeof renderApp>['user']) {
  await user.click(await screen.findByRole('button', { name: 'Run discovery' }));
  await waitFor(() => expect(fake.openSubscriptions).toBe(1));
  act(() => fake.advanceJob(lastJob(fake), 100));
  await screen.findByRole('region', { name: `Run ${RUN}` });
}

describe('Discovery panel', () => {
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
    expect(within(panel()).getByText(NO_RUNS)).toBeInTheDocument();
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
    expect(fake.callsOf('startDiscovery')[0]?.[0]).toEqual({
      dataset: DATASET,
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
    expect(fake.callsOf('startDiscovery')[0]?.[0]).toEqual({
      dataset: DATASET,
      module: 'test_fixed',
      params: {},
      scheme: { type: 'adaptive', seed: 0 },
    });
    expect(within(panel()).getByRole('button', { name: 'Run discovery' })).toBeDisabled();
    const job = lastJob(fake);
    act(() => fake.advanceJob(job, 3)); // check, build_data
    expect(
      await within(panel()).findByRole('listitem', { name: 'Stage build_data' }),
    ).toBeInTheDocument();
    act(() => fake.advanceJob(job, 100));
    for (const stage of ['check', 'build_data', 'run_id', 'step_0', 'write']) {
      expect(
        await within(panel()).findByRole('listitem', { name: `Stage ${stage}` }),
      ).toBeInTheDocument();
    }
    const review = await within(panel()).findByRole('region', { name: `Run ${RUN}` });
    expect(within(panel()).getByRole('button', { name: RUN.slice(0, 12) })).toBeInTheDocument();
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

  it('a second run while one runs is refused with JOB_ACTIVE', async () => {
    const fake = FakeAnalysisService.discoveryDemo();
    await fake.startDiscovery({
      dataset: DATASET,
      module: 'test_fixed',
      scheme: { type: 'adaptive', seed: 1 },
    });
    const { user, panel } = await openPanel(fake);
    await user.click(await within(panel()).findByRole('button', { name: 'Run discovery' }));
    expect(await within(panel()).findByText(JOB_RUNNING)).toBeInTheDocument();
  });

  it('SC-28 all STRONG becomes a learned set', async () => {
    const fake = FakeAnalysisService.discoveryDemo();
    const { user, panel } = await openPanel(fake);
    await runAll(fake, user);
    const review = within(panel()).getByRole('region', { name: `Run ${RUN}` });
    await user.click(within(review).getByRole('button', { name: 'Make learned set' }));
    await waitFor(() => expect(fake.callsOf('createLearnedSet')).toHaveLength(1));
    expect(fake.callsOf('createLearnedSet')[0]).toEqual([
      RUN,
      { selection: { kind: 'all_strong', include_weak: false }, name_prefix: 'disc_' },
    ]);
    const made = await within(review).findByRole('status');
    expect(made).toHaveTextContent(discovery.learnedSet.id);
    expect(made).toHaveTextContent('3 features, 1360 units consumed (masked');
  });

  it('SC-28 a selection with WEAK candidates states its cost; checked rows select by key', async () => {
    const fake = FakeAnalysisService.discoveryDemo();
    const detail: RunDetail = copy(discovery.runDetail);
    const weak = detail.candidates[2]!;
    weak.status = 'WEAK';
    weak.strength = 0.6;
    fake.scriptDiscoveryRun(detail);
    const { user, panel } = await openPanel(fake);
    await runAll(fake, user);
    const review = within(panel()).getByRole('region', { name: `Run ${RUN}` });
    await user.click(within(review).getByLabelText('Include WEAK candidates'));
    expect(within(review).getByText(weakCostText(1)!)).toBeInTheDocument();

    await user.click(within(review).getByLabelText('Checked rows'));
    expect(within(review).getByRole('alert')).toHaveTextContent('the selection holds no candidate');
    expect(within(review).getByRole('button', { name: 'Make learned set' })).toBeDisabled();
    await user.click(within(review).getByLabelText(`Select ${weak.key}`));
    expect(within(review).getByText(weakCostText(1)!)).toBeInTheDocument();
    await user.clear(within(review).getByLabelText('Feature name prefix'));
    await user.type(within(review).getByLabelText('Feature name prefix'), 'mot_');
    await user.click(within(review).getByRole('button', { name: 'Make learned set' }));
    await waitFor(() => expect(fake.callsOf('createLearnedSet')).toHaveLength(1));
    expect(fake.callsOf('createLearnedSet')[0]?.[1]).toEqual({
      selection: { kind: 'keys', keys: [weak.key] },
      name_prefix: 'mot_',
    });
  });
});

/** A v1 draft whose adapter.yaml discovery on drafts wrote (before DS-24). */
function legacyDraft(): { fake: FakeAnalysisService; id: string } {
  const fake = FakeAnalysisService.tinyRibo();
  const id = 'draft_legacy';
  fake.addDraft({ ...builder.draft, id }, { 'adapter.yaml': discovery.legacyApplied });
  return { fake, id };
}

async function specEditor(): Promise<EditorView> {
  const content = await screen.findByRole('textbox', { name: 'Editor for adapter.yaml' });
  const view = EditorView.findFromDOM(content);
  if (view === null) throw new Error('no editor');
  await waitFor(() => expect(view.state.readOnly).toBe(false));
  return view;
}

describe('A v1 draft with discovered entries', () => {
  it('badges them in the outline and keeps them read-only; the draft has no Discovery panel', async () => {
    const { fake, id } = legacyDraft();
    renderApp(fake, `/drafts/${id}`);
    const editor = await specEditor();
    const APPLIED = discovery.legacyApplied;
    const outline = screen.getByRole('navigation', { name: 'Outline' });
    expect(within(outline).queryAllByText('discovered')).toHaveLength(2);
    expect(screen.queryByRole('tab', { name: 'Discovery' })).toBeNull();

    // Typing inside a discovered entry is dropped; elsewhere it is kept.
    const inside = APPLIED.indexOf('disc_kmer_atgat') + 3;
    act(() => editor.dispatch({ changes: { from: inside, insert: 'x' } }));
    expect(editor.state.doc.toString()).toBe(APPLIED);
    act(() => editor.dispatch({ changes: { from: editor.state.doc.length, insert: '# end\n' } }));
    expect(editor.state.doc.toString()).toBe(`${APPLIED}# end\n`);
  });

  it('Manual hides discovered entries; Discovered shows only them', async () => {
    const { fake, id } = legacyDraft();
    const { user, router } = renderApp(fake, `/drafts/${id}`);
    await specEditor();
    const outline = screen.getByRole('navigation', { name: 'Outline' });
    const listed = () =>
      within(outline)
        .getAllByRole('button')
        .map((b) => b.textContent);
    await waitFor(() => expect(listed()).toContain('disc_kmer_atgat'));
    expect(listed()).toContain('fraction');

    await user.click(within(outline).getByLabelText('Manual'));
    expect(router.state.location.search).toContain('hypotheses=manual');
    expect(listed()).not.toContain('disc_kmer_atgat');
    expect(listed()).toContain('fraction');

    await user.click(within(outline).getByLabelText('Discovered'));
    expect(listed()).toContain('disc_kmer_atgat');
    expect(listed()).not.toContain('fraction');
  });
});
