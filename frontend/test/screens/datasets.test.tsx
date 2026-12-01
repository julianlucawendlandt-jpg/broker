import { screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { NO_MANIFEST } from '../../src/screens/AddDataset';
import { STILL_ACTIVE } from '../../src/screens/DatasetList';
import { FakeAnalysisService, problem } from '../fake-service';
import { renderApp } from '../render';
import { tiny } from '../tiny-ribo';

const NEW_DATASET = 'ds_000000000101'; // the fake's first new id

/** A File whose folder-picker path is `path` (jsdom leaves webkitRelativePath empty). */
function pickedFile(path: string, text = 'x'): File {
  const file = new File([text], path.split('/').at(-1) ?? path);
  Object.defineProperty(file, 'webkitRelativePath', { value: path });
  return file;
}

describe('DatasetList', () => {
  it('SC-01 an empty service shows the empty state', async () => {
    renderApp(FakeAnalysisService.empty(), '/');
    expect(await screen.findByText('No datasets yet')).toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: 'Add dataset' })[0]).toHaveAttribute(
      'href',
      '/datasets/new',
    );
  });

  it('SC-01 TinyRibo is one row with 2 / 6 units', async () => {
    renderApp(FakeAnalysisService.tinyRibo(), '/datasets');
    const link = await screen.findByRole('link', { name: 'tiny_ribo' });
    const row = link.closest('tr');
    expect(row).not.toBeNull();
    expect(within(row as HTMLElement).getByText('2 / 6')).toBeInTheDocument();
    expect(within(row as HTMLElement).getByText('SUCCEEDED')).toBeInTheDocument();
    expect(screen.getAllByRole('row')).toHaveLength(2); // header and TinyRibo
  });

  it('deleting asks first, and a 409 leaves the row with a toast', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    const { user } = renderApp(fake, '/datasets');
    await user.click(await screen.findByRole('button', { name: 'Delete tiny_ribo' }));
    expect(screen.getByRole('dialog', { name: 'Delete dataset' })).toHaveTextContent('tiny_ribo');

    fake.failNext('deleteDataset', problem(409, 'CONFLICT', 'active runs'));
    await user.click(screen.getByRole('button', { name: 'Delete' }));
    expect(await screen.findByText(STILL_ACTIVE)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'tiny_ribo' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Delete tiny_ribo' }));
    await user.click(screen.getByRole('button', { name: 'Delete' }));
    expect(await screen.findByText('No datasets yet')).toBeInTheDocument();
  });
});

describe('AddDataset', () => {
  it('SC-02 registering stored data opens the new dataset', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    const { user, router } = renderApp(fake, '/datasets/new');
    await user.click(screen.getByRole('tab', { name: 'Stored data' }));
    await user.click(await screen.findByRole('button', { name: 'Register tiny_ribo' }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/datasets/${NEW_DATASET}`));
    expect(fake.callsOf('registerDataset')).toEqual([[tiny.dataset.snapshot.id]]);
  });

  it('SC-02 a refused registration shows its problems and stays', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    fake.failNext('registerDataset', tiny.problemManifestInvalid);
    const { user, router } = renderApp(fake, '/datasets/new');
    await user.click(screen.getByRole('tab', { name: 'Stored data' }));
    await user.click(await screen.findByRole('button', { name: 'Register tiny_ribo' }));
    const panel = await screen.findByRole('alert');
    for (const line of tiny.problemManifestInvalid.problems ?? []) {
      expect(within(panel).getByText(line, { selector: 'li' })).toBeInTheDocument();
    }
    expect(router.state.location.pathname).toBe('/datasets/new');
  });

  it('stored data is deleted after asking, and not while a dataset is built from it', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    const { user } = renderApp(fake, '/datasets/new');
    await user.click(screen.getByRole('tab', { name: 'Stored data' }));
    await user.click(await screen.findByRole('button', { name: 'Delete tiny_ribo' }));
    expect(screen.getByRole('dialog', { name: 'Delete stored data' })).toHaveTextContent(
      tiny.dataset.snapshot.id,
    );
    await user.click(screen.getByRole('button', { name: 'Delete' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(tiny.dataset.id);
    expect(screen.getByRole('button', { name: 'Register tiny_ribo' })).toBeInTheDocument();

    await fake.deleteDataset(tiny.dataset.id);
    await user.click(screen.getByRole('button', { name: 'Delete tiny_ribo' }));
    await user.click(screen.getByRole('button', { name: 'Delete' }));
    expect(await screen.findByText(/No stored data yet/)).toBeInTheDocument();
    expect(fake.callsOf('deleteSnapshot')).toEqual([
      [tiny.dataset.snapshot.id],
      [tiny.dataset.snapshot.id],
    ]);
  });

  it('SC-03 a folder without manifest.toml is refused before any call', async () => {
    const fake = FakeAnalysisService.empty();
    const { user } = renderApp(fake, '/datasets/new');
    await user.click(screen.getByRole('tab', { name: 'Upload folder' }));
    await user.upload(screen.getByLabelText('Dataset folder'), [
      pickedFile('tiny/counts/r1.tsv'),
      pickedFile('tiny/sub/manifest.toml'),
    ]);
    expect(screen.getByRole('alert')).toHaveTextContent(NO_MANIFEST);
    expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();
    expect(fake.calls).toEqual([expect.objectContaining({ method: 'health' })]);
  });

  it('uploading a folder sends paths relative to it and opens the dataset', async () => {
    const fake = FakeAnalysisService.empty();
    const { user, router } = renderApp(fake, '/datasets/new');
    await user.click(screen.getByRole('tab', { name: 'Upload folder' }));
    await user.upload(screen.getByLabelText('Dataset folder'), [
      pickedFile('tiny/manifest.toml', '[dataset]'),
      pickedFile('tiny/counts/r1.tsv', 'a\tb'),
    ]);
    await user.click(screen.getByRole('button', { name: 'Upload' }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/datasets/${NEW_DATASET}`));
    const [files] = fake.callsOf('uploadDataset')[0] as [{ path: string }[]];
    expect(files.map((f) => f.path)).toEqual(['manifest.toml', 'counts/r1.tsv']);
  });
});

describe('DatasetDetail', () => {
  it('SC-04 shows the 4 drops and a read accounting chart with 2 bars', async () => {
    renderApp(FakeAnalysisService.tinyRibo(), `/datasets/${tiny.dataset.id}`);
    expect(await screen.findByRole('heading', { name: /tiny_ribo/ })).toBeInTheDocument();
    for (const reason of ['SHORT_LEADER', 'EXCLUDED_GROUP', 'BAD_START', 'NO_READS']) {
      expect(screen.getByRole('cell', { name: reason })).toBeInTheDocument();
    }
    const chart = screen.getByRole('img', { name: 'Read accounting per replicate and channel' });
    const spec = JSON.parse(chart.getAttribute('data-spec') ?? '{}') as {
      data: { values: { row: string }[] };
    };
    expect(new Set(spec.data.values.map((v) => v.row)).size).toBe(2);
    expect(screen.getByRole('link', { name: 'New run' })).toHaveAttribute(
      'href',
      `/datasets/${tiny.dataset.id}/run`,
    );
    expect(await screen.findByRole('link', { name: tiny.runFinished.id })).toBeInTheDocument();
  });

  it('lists at most 20 unit ids per drop reason (FC-17)', async () => {
    const drops = Array.from({ length: 25 }, (_, k) => ({
      unit_id: `u${String(k).padStart(2, '0')}`,
      reason: 'SUBSAMPLED',
    }));
    const ds = { ...tiny.dataset, qc: { ...tiny.dataset.qc, drops } };
    renderApp(FakeAnalysisService.withDatasets(ds), `/datasets/${ds.id}`);
    const row = (await screen.findByRole('cell', { name: 'SUBSAMPLED' })).closest('tr');
    const cells = within(row as HTMLElement).getAllByRole('cell');
    expect(cells[1]).toHaveTextContent('25');
    expect(cells[2]).toHaveTextContent(/^u00, u01, .*, u19, … and 5 more$/);
    expect(cells[2]).not.toHaveTextContent('u20');
  });
});

describe('NotFound', () => {
  it.each(['/datasets/ds_missing', '/datasets/ds_missing/run', '/runs/run_missing', '/nowhere'])(
    'SC-10 %s shows NotFound',
    async (path) => {
      renderApp(FakeAnalysisService.tinyRibo(), path);
      expect(await screen.findByRole('heading', { name: 'Not found' })).toBeInTheDocument();
      expect(screen.getByRole('link', { name: 'Back to datasets' })).toHaveAttribute(
        'href',
        '/datasets',
      );
    },
  );
});
