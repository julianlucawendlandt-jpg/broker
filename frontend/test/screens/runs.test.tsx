import { act, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { WAITING } from '../../src/screens/run/ProgressView';
import { FakeAnalysisService } from '../fake-service';
import { renderApp } from '../render';
import { failedLog, tiny } from '../tiny-ribo';

const DS = tiny.dataset.id;
const NEW_RUN = 'run_000000000101'; // the fake's first new id

/** The preview's summary line, e.g. "1 spec, 18 tasks". */
const summary = (text: string) => (_: string, el: Element | null) =>
  el?.tagName === 'P' && el.textContent === text;

/** A new QUEUED run, shown at /runs/<id> with its event stream open. */
async function showNewRun(fake: FakeAnalysisService) {
  const run = await fake.createRun(DS);
  const view = renderApp(fake, `/runs/${run.id}`);
  await waitFor(() => expect(fake.openSubscriptions).toBe(1));
  return { ...view, id: run.id };
}

describe('RunSetup', () => {
  it('SC-05 previews, validates, and starts a run with only the changed keys', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    const { user, router } = renderApp(fake, `/datasets/${DS}/run`);
    expect(await screen.findByText(summary('1 spec, 18 tasks'))).toBeInTheDocument();
    expect(screen.getByText(/None: the run uses the manifest's settings/)).toBeInTheDocument();

    await user.click(screen.getByRole('checkbox', { name: /^SW/ }));
    expect(await screen.findByText(summary('1 spec, 11 tasks'))).toBeInTheDocument();
    expect(screen.getByText('hypotheses: AUG, SW → AUG')).toBeInTheDocument();

    const alpha = screen.getByLabelText('alpha');
    await user.clear(alpha);
    await user.type(alpha, '2');
    expect(await screen.findByText('between 0 and 1')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Start run' })).toBeDisabled();

    await user.click(screen.getByRole('button', { name: 'Reset alpha' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Start run' })).toBeEnabled());
    expect(alpha).toHaveValue('0.05');

    await user.click(screen.getByRole('button', { name: 'Start run' }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/runs/${NEW_RUN}`));
    expect(fake.callsOf('createRun')).toEqual([[DS, { hypotheses: ['AUG'] }]]);
  });

  it('an INVALID_SPEC preview shows its problems and disables Start run', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    fake.failNext('previewSpecs', {
      type: 'about:blank',
      title: 'Invalid spec',
      status: 422,
      code: 'INVALID_SPEC',
      detail: 'no hypothesis can be tested',
      problems: ['stratum dist is unknown'],
    });
    renderApp(fake, `/datasets/${DS}/run`);
    const preview = await screen.findByRole('region', { name: 'Preview' });
    expect(await within(preview).findByText('stratum dist is unknown')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Start run' })).toBeDisabled();
  });
});

describe('RunView', () => {
  it('SC-06 waits, shows progress, then the verdicts without a reload', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    const { id } = await showNewRun(fake);
    expect(await screen.findByText(WAITING)).toBeInTheDocument();

    act(() => fake.advance(id, 10)); // QUEUED, RUNNING, 8 tasks
    expect(await screen.findByText('8 / 18 tasks · 0 / 1 specs')).toBeInTheDocument();
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '44');
    expect(screen.queryByText(WAITING)).toBeNull();

    act(() => fake.advance(id, tiny.events.length));
    expect(await screen.findAllByRole('article')).toHaveLength(2);
    expect(screen.getByRole('tab', { name: 'Verdicts' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByText('Run status: SUCCEEDED')).toBeInTheDocument();
  });

  it('SC-07 cancelling asks first, then shows CANCELLED and Run again', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    const { user, id } = await showNewRun(fake);
    act(() => fake.advance(id, 3));
    await user.click(await screen.findByRole('button', { name: 'Cancel' }));
    await user.click(screen.getByRole('button', { name: 'Cancel run' }));
    expect(fake.callsOf('cancelRun')).toEqual([[id]]);
    expect(await screen.findByText('CANCELLED', { selector: '.chip' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Run again' })).toHaveAttribute(
      'href',
      `/datasets/${DS}/run`,
    );
    expect(screen.queryByRole('button', { name: 'Cancel' })).toBeNull();
  });

  it('SC-08 a failed run shows its problem above the task list', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    fake.scriptNextRun(failedLog());
    const { id } = await showNewRun(fake);
    act(() => fake.advance(id, failedLog().length));
    const panel = await screen.findByRole('alert');
    expect(panel).toHaveTextContent('RuntimeError: planner broke');
    const tasks = screen.getByRole('table', { name: 'Finished tasks' });
    expect(panel.compareDocumentPosition(tasks) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(tasks).getAllByRole('row')).toHaveLength(1 + 8);
  });

  it('SC-09 the tables tab loads page 1 with limit 50 and links the TSV', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    const run = fake.finishedRunId;
    const { user } = renderApp(fake, `/runs/${run}?tab=tables`);
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Table' }), 'transfer');
    expect(await screen.findByRole('table', { name: 'Table transfer' })).toBeInTheDocument();
    expect(fake.callsOf('getTablePage')).toContainEqual([run, 'transfer', 0, 50]);
    expect(screen.getByRole('link', { name: 'Download TSV' })).toHaveAttribute(
      'href',
      fake.tableTsvUrl(run, 'transfer'),
    );
    expect(screen.getByText('Rows 1–10 of 10')).toBeInTheDocument();
  });

  it('an empty table says why when its task was skipped', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    renderApp(fake, `/runs/${fake.finishedRunId}?tab=tables&table=identifiability`);
    expect(await screen.findByText('This table has no rows for this run.')).toBeInTheDocument();
    expect(await screen.findByText(/no mechanistic reference model/)).toBeInTheDocument();
  });

  it('a verdict card links to its rows in the tables tab', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    const { user } = renderApp(fake, `/runs/${fake.finishedRunId}`);
    const card = (await screen.findAllByRole('article'))[0] as HTMLElement;
    const hypothesis = within(card).getByRole('heading').textContent ?? '';
    await user.click(within(card).getByRole('link', { name: 'Transfer rows' }));
    expect(await screen.findByRole('searchbox', { name: 'Filter rows' })).toHaveValue(hypothesis);
  });

  it('the plots tab draws four charts; the record tab shows run.json', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    const { user } = renderApp(fake, `/runs/${fake.finishedRunId}?tab=plots`);
    await waitFor(() => expect(screen.getAllByTestId('vega')).toHaveLength(4));
    await user.click(screen.getByRole('tab', { name: 'Record' }));
    expect(await screen.findByRole('button', { name: 'Download run.json' })).toBeInTheDocument();
    expect(screen.getByText('run')).toBeInTheDocument();
  });
});
