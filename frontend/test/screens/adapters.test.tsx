// SC-11 to SC-15 (builder spec 9.4): the adapter list, a new draft, and an adapter's page.
import { screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { ADAPTER_NAME_RULE } from '../../src/domain/drafts';
import { FakeAnalysisService, problem } from '../fake-service';
import { renderApp } from '../render';
import { builder } from '../tiny-builder';
import { tiny } from '../tiny-ribo';

const STORED = builder.published.name; // mpra_polysome_stored
const NEW_DRAFT = 'draft_000000000101'; // the fake's first new id

/** TinyRibo with the imported draft and the stored adapter published at `versions`. */
function withStored(...versions: string[]): FakeAnalysisService {
  const fake = FakeAnalysisService.tinyBuilder();
  for (const version of versions) fake.addStored({ ...builder.published, version });
  return fake;
}

/** The section headed `name`. */
function section(name: RegExp): HTMLElement {
  const found = screen.getByRole('heading', { name }).closest('section');
  if (found === null) throw new Error(`no section ${String(name)}`);
  return found;
}

describe('AdapterList', () => {
  it('SC-11 shows built-in and stored adapters and the drafts with their publish state', async () => {
    const fake = withStored('1.0.0');
    fake.addDraft(builder.draftFailed, builder.files);
    fake.addDraft(builder.draftNew, builder.draftNewFiles);
    const { user } = renderApp(fake, '/datasets');
    await user.click(screen.getByRole('link', { name: 'Adapters' }));

    await screen.findByRole('link', { name: STORED });
    const published = section(/Published adapters/);
    for (const { name } of tiny.adapters) {
      expect(within(published).getByRole('link', { name })).toHaveAttribute(
        'href',
        `/adapters/${name}`,
      );
    }
    const storedRow = within(published).getByRole('link', { name: STORED }).closest('tr');
    expect(within(storedRow as HTMLElement).getByText('stored')).toHaveClass('chip');

    const drafts = section(/Drafts/);
    await within(drafts).findByText('Not validated');
    const chips = within(drafts)
      .getAllByRole('row')
      .slice(1)
      .map((row) => [within(row).getAllByRole('cell')[1]?.textContent, row.textContent]);
    expect(chips).toEqual([
      ['1.0.0', expect.stringContaining('Not validated')],
      ['1.0.1', expect.stringContaining('Validation failed')],
      ['0.1.0', expect.stringContaining('Has problems')],
    ]);
  });

  it('SC-11 deleting a draft asks first; a 409 shows the server detail as a toast', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { user } = renderApp(fake, '/adapters');
    const name = `Delete draft ${builder.draft.name} ${builder.draft.version}`;
    await user.click(await screen.findByRole('button', { name }));
    expect(screen.getByRole('dialog', { name: 'Delete draft' })).toHaveTextContent(
      `${builder.draft.name} ${builder.draft.version}`,
    );
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(fake.callsOf('deleteDraft')).toEqual([]);

    fake.failNext('deleteDraft', problem(409, 'CONFLICT', 'the draft has a running job'));
    await user.click(screen.getByRole('button', { name }));
    await user.click(screen.getByRole('button', { name: 'Delete' }));
    expect(await screen.findByText('the draft has a running job')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name }));
    await user.click(screen.getByRole('button', { name: 'Delete' }));
    expect(await screen.findByText('No drafts')).toBeInTheDocument();
    expect(fake.callsOf('deleteDraft')).toEqual([[builder.draft.id], [builder.draft.id]]);
  });

  it('SC-14 Import zip opens the imported draft; a refused zip shows its problems', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { user, router } = renderApp(fake, '/adapters');
    const zip = new File(['PK'], 'adapter.zip', { type: 'application/zip' });
    const refusal = Object.assign(problem(422, 'UPLOAD_INVALID', 'not an adapter zip'), {
      problems: ['adapter.yaml is missing'],
    });
    fake.failNext('importAdapter', refusal);
    await user.upload(await screen.findByLabelText('Import zip'), zip);
    expect(await screen.findByText('adapter.yaml is missing')).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/adapters');

    await user.upload(screen.getByLabelText('Import zip'), zip);
    await waitFor(() => expect(router.state.location.pathname).toBe(`/drafts/${NEW_DRAFT}`));
    expect(fake.callsOf('importAdapter')).toEqual([[zip], [zip]]);
  });
});

describe('NewDraft', () => {
  it('SC-12 Blank creates a draft and opens it; the name is checked as typed', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { user, router } = renderApp(fake, '/adapters/new');
    const create = await screen.findByRole('button', { name: 'Create draft' });
    await user.type(screen.getByLabelText('Name'), 'Tiny');
    expect(screen.getByText(ADAPTER_NAME_RULE)).toBeInTheDocument();
    expect(create).toBeDisabled();

    await user.clear(screen.getByLabelText('Name'));
    await user.type(screen.getByLabelText('Name'), 'tiny_assay');
    expect(screen.queryByText(ADAPTER_NAME_RULE)).toBeNull();
    expect(screen.getByLabelText('Version')).toHaveValue('1.0.0');
    await user.click(create);
    await waitFor(() => expect(router.state.location.pathname).toBe(`/drafts/${NEW_DRAFT}`));
    expect(fake.callsOf('createDraft')).toEqual([
      [{ name: 'tiny_assay', version: '1.0.0', base: null }],
    ]);
  });

  it('SC-12 a taken version shows the 409 under the field with Use 1.0.1', async () => {
    const fake = withStored('1.0.0');
    const { user, router } = renderApp(fake, '/adapters/new');
    await user.type(await screen.findByLabelText('Name'), STORED);
    await user.click(screen.getByRole('button', { name: 'Create draft' }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(`adapter ${STORED} 1.0.0 already exists`);
    expect(screen.getByLabelText('Version')).toHaveAttribute('aria-invalid', 'true');

    await user.click(within(alert).getByRole('button', { name: 'Use 1.0.1' }));
    expect(screen.getByLabelText('Version')).toHaveValue('1.0.1');
    expect(screen.queryByRole('alert')).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Create draft' }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/drafts/${NEW_DRAFT}`));
  });

  it('SC-13 New version of prefills the next patch of the base and sends it as base', async () => {
    const fake = withStored('1.0.0', '1.2.0');
    const { user, router } = renderApp(fake, `/adapters/new?base=${STORED}`);
    expect(await screen.findByRole('tab', { name: 'New version of' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(await screen.findByLabelText('Adapter')).toHaveValue(STORED);
    expect(await screen.findByLabelText('Version')).toHaveValue('1.2.1');
    expect(screen.queryByLabelText('Name')).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Create draft' }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/drafts/${NEW_DRAFT}`));
    expect(fake.callsOf('createDraft')).toEqual([
      [{ name: STORED, version: '1.2.1', base: { name: STORED, version: '1.2.0' } }],
    ]);
  });

  it('New version of without any stored adapter says so', async () => {
    const { user } = renderApp(FakeAnalysisService.tinyBuilder(), '/adapters/new');
    await user.click(await screen.findByRole('tab', { name: 'New version of' }));
    expect(
      await screen.findByText('No adapter is published from a draft yet.'),
    ).toBeInTheDocument();
  });
});

describe('AdapterDetail', () => {
  it('SC-15 shows params, settings and catalog; the version select loads another version', async () => {
    const fake = withStored('1.0.0', '1.1.0');
    const { user, router } = renderApp(fake, `/adapters/${STORED}`);
    const version = await screen.findByLabelText('Version');
    expect(version).toHaveValue('1.1.0');
    for (const p of builder.published.params) {
      expect(within(section(/Parameters/)).getByRole('cell', { name: p.name })).toBeVisible();
    }
    expect(
      within(section(/Analysis settings/)).getByRole('cell', { name: 'strata' }),
    ).toBeVisible();
    // The catalog of its default features (DS-24).
    for (const h of builder.featureSpec.catalog) {
      expect(await within(section(/Catalog/)).findByRole('cell', { name: h.name })).toBeVisible();
    }
    expect(screen.getByRole('link', { name: 'Export zip' })).toHaveAttribute(
      'href',
      fake.adapterExportUrl(STORED, '1.1.0'),
    );
    expect(screen.getByRole('link', { name: 'New version' })).toHaveAttribute(
      'href',
      `/adapters/new?base=${STORED}`,
    );

    await user.selectOptions(version, '1.0.0');
    expect(router.state.location.search).toBe('?version=1.0.0');
    expect(screen.getByRole('link', { name: 'Export zip' })).toHaveAttribute(
      'href',
      fake.adapterExportUrl(STORED, '1.0.0'),
    );
  });

  it('SC-15 deleting a version: a 409 shows a toast, a success returns to the list', async () => {
    const fake = withStored('1.0.0');
    const { user, router } = renderApp(fake, `/adapters/${STORED}?version=1.0.0`);
    fake.failNext('deleteAdapter', problem(409, 'CONFLICT', 'used by registered datasets: ds_1'));
    await user.click(await screen.findByRole('button', { name: 'Delete this version' }));
    await user.click(screen.getByRole('button', { name: 'Delete' }));
    expect(await screen.findByText('used by registered datasets: ds_1')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Delete this version' }));
    await user.click(screen.getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/adapters'));
    expect(await screen.findByText(`Deleted ${STORED} 1.0.0`)).toBeInTheDocument();
    expect(fake.callsOf('deleteAdapter')).toEqual([
      [STORED, '1.0.0'],
      [STORED, '1.0.0'],
    ]);
  });

  it('a built-in adapter has no stored actions; an unknown version is not found', async () => {
    renderApp(FakeAnalysisService.tinyBuilder(), '/adapters/ribo');
    expect(await screen.findByRole('heading', { name: /ribo/ })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Export zip' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Delete this version' })).toBeNull();
  });

  it.each(['/adapters/nope', '/adapters/ribo?version=9.9.9'])('%s shows NotFound', async (path) => {
    renderApp(FakeAnalysisService.tinyBuilder(), path);
    expect(await screen.findByRole('heading', { name: 'Not found' })).toBeInTheDocument();
  });

  it("DatasetDetail's adapter links to that adapter version", async () => {
    renderApp(FakeAnalysisService.tinyRibo(), `/datasets/${tiny.dataset.id}`);
    const { name, version } = tiny.dataset.adapter;
    expect(await screen.findByRole('link', { name: `${name} ${version}` })).toHaveAttribute(
      'href',
      `/adapters/${name}?version=${version}`,
    );
  });
});
