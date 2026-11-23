// FE-07 to FE-11 and FE-13 (planning frontend spec 8): the result components rendered from the
// captured responses, and the Plan page's result states over the fake service.
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import {
  BETA_GUESS_NOTE,
  CEILING_TITLE,
  REPLICATE_FRONTIER_NOTE,
} from '../../src/domain/plan/results';
import { TEXT_FIELDS } from '../../src/domain/plan/planState';
import { AssumptionsPanel } from '../../src/screens/plan/AssumptionsPanel';
import { CeilingNotice } from '../../src/screens/plan/CeilingNotice';
import { DesignFrontier } from '../../src/screens/plan/DesignFrontier';
import { PlanHeadline } from '../../src/screens/plan/PlanHeadline';
import { PREVIOUS_INPUTS } from '../../src/screens/plan/PlanPage';
import { NONE_LABEL, PRESETS_FAILED } from '../../src/screens/plan/PresetPicker';
import { FakeAnalysisService, problem } from '../fake-service';
import { PLAN_FIXTURES, plans } from '../plan-fixtures';
import { renderApp } from '../render';
import { copy } from '../tiny-ribo';

const BINS = 'Bins per variant (sort bins or polysome fractions)';

/** The headline's sentence. */
const sentence = () =>
  within(screen.getByRole('region', { name: 'Answer' })).getAllByRole('paragraph')[0];

/** The Vega-Lite spec the chart was given (react-vega is a stand-in in jsdom). */
function chartSpec(): { layer: { encoding?: { x?: { field: string } } }[] } {
  return JSON.parse(screen.getByTestId('vega').getAttribute('data-spec') ?? '{}') as {
    layer: { encoding?: { x?: { field: string } } }[];
  };
}

describe('FE-07 headline', () => {
  it.each([
    ['defaults', 'This design detects a 1.50× effect with 99% power.'],
    [
      'short',
      'This design detects a 1.50× effect with 51% power. Reaching 80% needs about 2,000 variants, or one of the designs below.',
    ],
    [
      'ceiling',
      'This design detects a 1.50× effect with 33% power. Reaching 80% needs about 6,300 variants.',
    ],
    ['unreachable', 'No effect up to 22,000× reaches 80% power with this design.'],
  ])('%s', (name, text) => {
    render(<PlanHeadline response={PLAN_FIXTURES[name]!.response} />);
    expect(sentence()).toHaveTextContent(text);
    expect(screen.getByText(/^Smallest effect detectable at 80% power: /)).toBeInTheDocument();
    expect(screen.getByText(/^Variants needed for 80% power: /)).toBeInTheDocument();
  });

  it('power 0.796 at a target of 0.8 is the short case, shown as 79% (W-2)', () => {
    const response = copy(plans.defaults.response);
    response.summary.power = 0.796;
    render(<PlanHeadline response={response} />);
    expect(sentence()).toHaveTextContent(/with 79% power\. Reaching 80% needs/);
  });
});

describe('FE-08 ceiling notice', () => {
  it.each(Object.entries(PLAN_FIXTURES))('%s: shown iff depth cannot reach the target', (_, p) => {
    const { container } = render(<CeilingNotice response={p.response} presets={plans.presets} />);
    expect(container.textContent?.includes(CEILING_TITLE)).toBe(
      !p.response.summary.depth_can_reach_target,
    );
  });

  it('its numbers are the response fields', () => {
    render(<CeilingNotice response={plans.ceiling.response} presets={plans.presets} />);
    const notice = screen.getByRole('region', { name: 'Ceiling' });
    expect(notice).toHaveTextContent('power stops at 33%'); // saturated_power 0.333
    expect(notice).toHaveTextContent('(β = 5)'); // the beta assumption
    expect(notice).toHaveTextContent('use about 6,300 variants instead of 2,000'); // 6231, n_units
    expect(notice).not.toHaveTextContent(BETA_GUESS_NOTE); // beta is the person's
  });

  it('the guess note appears when beta comes from a placeholder preset', () => {
    render(<CeilingNotice response={plans.ceilingGuess.response} presets={plans.presets} />);
    expect(screen.getByRole('region', { name: 'Ceiling' })).toHaveTextContent(BETA_GUESS_NOTE);
  });
});

/** The table's rows as [replicates, depth, cost, power, reaches, chosen] texts. */
function tableRows(): string[][] {
  const table = screen.getByRole('table', { name: /Every design/ });
  return within(table)
    .getAllByRole('row')
    .slice(1)
    .map((row) =>
      within(row)
        .getAllByRole('cell')
        .map((c) => c.textContent ?? ''),
    );
}

describe('FE-09 frontier', () => {
  it('cost is the x axis when a price is set; the rows are the designs, sorted', () => {
    render(<DesignFrontier response={plans.short.response} />);
    expect(chartSpec().layer[0]?.encoding?.x?.field).toBe('cost');
    const rows = tableRows();
    expect(rows).toHaveLength(plans.short.response.designs.length);
    const costs = rows.map((r) => Number(r[2]?.replaceAll(',', '')));
    expect(costs).toEqual([...costs].sort((a, b) => a - b));
    const chosen = plans.short.response.designs.find((d) => d.chosen)!;
    const marked = rows.filter((r) => r[5] === '✓');
    expect(marked).toEqual([
      [
        String(chosen.R),
        String(chosen.m),
        expect.any(String),
        expect.any(String),
        expect.any(String),
        '✓',
      ],
    ]);
    expect(screen.getByText(REPLICATE_FRONTIER_NOTE)).toBeInTheDocument();
    expect(screen.queryByText(/No design in the grid/)).toBeNull();
  });

  it('the depth multiplier is the x axis when both prices are 0', () => {
    render(<DesignFrontier response={plans.defaults.response} />);
    expect(chartSpec().layer[0]?.encoding?.x?.field).toBe('m');
    expect(
      screen.getByText(/No prices are set, so the x axis is the depth multiplier/),
    ).toBeInTheDocument();
    expect(screen.getByText(REPLICATE_FRONTIER_NOTE)).toBeInTheDocument();
  });

  it('INFEASIBLE says so above the table', () => {
    render(<DesignFrontier response={plans.ceiling.response} />);
    expect(
      screen.getByText('No design in the grid reaches 80%; the strongest is marked.'),
    ).toBeInTheDocument();
    expect(screen.getByText(REPLICATE_FRONTIER_NOTE)).toBeInTheDocument();
  });
});

describe('FE-10 assumptions', () => {
  it('every assumption in response order, with its badge and the guess tag; always visible', () => {
    render(<AssumptionsPanel response={plans.ceiling.response} presets={plans.presets} />);
    const table = screen.getByRole('table', { name: /What the plan rests on/ });
    expect(table).toBeVisible();
    const rows = within(table).getAllByRole('row').slice(1);
    expect(rows.map((r) => r.getAttribute('data-assumption'))).toEqual(
      plans.ceiling.response.assumptions.map((a) => a.name),
    );
    const row = (name: string) => rows.find((r) => r.getAttribute('data-assumption') === name)!;
    expect(row('beta')).toHaveTextContent(/Replicate agreement \(β\)\s*5\s*you/);
    expect(within(row('beta')).queryByText('guess')).toBeNull();
    expect(row('depth_spread')).toHaveTextContent(
      /Library unevenness\s*1\s*preset\s*placeholder\s*guess/,
    );
    expect(row('n_folds')).toHaveTextContent(/you/);
    expect(row('n_flagged')).toHaveTextContent(/derived/);
    expect(row('replicates_affect_power')).toHaveTextContent(
      'Replicate count affects cost, not forecast power',
    );
  });
});

const FORBIDDEN = ['will detect', 'guarantee', 'probability of success', 'great', 'safe', '!'];

describe('FE-11 wording', () => {
  it.each(Object.entries(PLAN_FIXTURES))(
    '%s: the whole page has no forbidden word',
    async (_, p) => {
      const fake = FakeAnalysisService.empty();
      renderApp(fake, `/plan${p.query === '' ? '' : `?${p.query}`}`);
      await screen.findByRole('region', { name: 'Answer' });
      const text = document.body.textContent?.toLowerCase() ?? '';
      for (const word of FORBIDDEN) expect(text).not.toContain(word);
    },
  );
});

/** The page at /plan with the default plan answered. */
async function answeredPage(fake = FakeAnalysisService.empty(), path = '/plan') {
  const view = renderApp(fake, path);
  await screen.findByRole('region', { name: 'Answer' });
  return view;
}

describe('the Plan page', () => {
  it('opens with the default plan, from the main navigation', async () => {
    const fake = FakeAnalysisService.empty();
    const { user, router } = renderApp(fake, '/datasets');
    await user.click(await screen.findByRole('link', { name: 'Plan an experiment' }));
    expect(router.state.location.pathname).toBe('/plan');
    expect(
      await screen.findByText('This design detects a 1.50× effect with 99% power.'),
    ).toBeInTheDocument();
    expect(fake.callsOf('createPlan').map(([b]) => b)).toEqual([plans.defaults.body]);
    expect(screen.getByText(plans.defaults.response.plan_id)).toBeInTheDocument();
  });

  it('a change is answered, and the URL then holds the plan', async () => {
    const { user, router } = await answeredPage();
    const units = screen.getByLabelText('Variants in the library');
    await user.clear(units);
    await user.type(units, '2000');
    await user.clear(screen.getByLabelText('Replicate agreement (β)'));
    await user.type(screen.getByLabelText('Replicate agreement (β)'), '5');
    expect(await screen.findByText(/power stops at 33%/)).toBeInTheDocument();
    expect(router.state.location.search).toBe(`?${plans.ceiling.query}`);
  });

  it('a link opens its plan, with the preset values it does not set shown from the preset', async () => {
    await answeredPage(FakeAnalysisService.empty(), `/plan?${plans.ceilingGuess.query}`);
    expect(screen.getByText(/power stops at 61%/)).toBeInTheDocument();
    expect(screen.getByLabelText('Replicate agreement (β)')).toHaveValue('50');
    expect(
      screen.getByText(/A variant at the 90th percentile of reads gets 15× the reads/),
    ).toBeInTheDocument();
  });

  it('one step of the effect slider changes the fold (keyboard users move it)', async () => {
    await answeredPage();
    const slider = screen.getByRole('slider', { name: /Effect, on a log scale/ });
    const step = Number(slider.getAttribute('step'));
    fireEvent.change(slider, { target: { value: String(Math.log(1.05) + step) } });
    expect(screen.getByLabelText('Effect (fold change of the bin ratio)')).toHaveValue('1.06');
    fireEvent.change(slider, { target: { value: String(Math.log(1.5) - step) } });
    expect(screen.getByLabelText('Effect (fold change of the bin ratio)')).toHaveValue('1.49');
  });

  it('a link that cannot be read says so and uses the defaults', async () => {
    await answeredPage(FakeAnalysisService.empty(), '/plan?v=1&units=lots');
    expect(screen.getByText(/could not be read; their defaults are used/)).toBeInTheDocument();
    expect(screen.getByLabelText('Variants in the library')).toHaveValue('10,000');
  });

  it('a browser problem shows under its field and sends nothing', async () => {
    const fake = FakeAnalysisService.empty();
    const { user } = await answeredPage(fake);
    const bins = screen.getByLabelText(BINS);
    await user.clear(bins);
    await user.type(bins, '1');
    expect(bins).toHaveAccessibleDescription(TEXT_FIELDS.nBins.rule);
    expect(await screen.findByText(PREVIOUS_INPUTS)).toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 600));
    expect(fake.callsOf('createPlan')).toHaveLength(1);
  });
});

describe('FE-13 result states', () => {
  it('PLAN_INVALID: field lines under their fields, the rest in the problem box, old results dimmed', async () => {
    const fake = FakeAnalysisService.empty();
    const { user } = await answeredPage(fake);
    fake.failNext('createPlan', {
      type: 'about:blank',
      title: 'Invalid plan',
      status: 422,
      code: 'PLAN_INVALID',
      detail: 'invalid plan',
      problems: ['scenario.n_bins: must be fewer for this library', 'scenario: too small overall'],
    });
    const bins = screen.getByLabelText(BINS);
    await user.clear(bins);
    await user.type(bins, '9');
    await waitFor(() => expect(bins).toHaveAccessibleDescription('must be fewer for this library'));
    const box = screen.getByRole('alert');
    expect(box).toHaveTextContent('scenario: too small overall');
    expect(box).not.toHaveTextContent('must be fewer');
    expect(screen.getByText(PREVIOUS_INPUTS)).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Answer' }).closest('.dimmed')).not.toBeNull();
  });

  it("the service's own message about a value the browser lets through", async () => {
    renderApp(FakeAnalysisService.empty(), `/plan?${plans.problemInvalid.query}`);
    const prevalence = await screen.findByLabelText('Variants with the feature (%)');
    await waitFor(() => expect(prevalence).toHaveAccessibleDescription(/must be a share flagging/));
  });

  it('a 500 shows the problem with Retry; Retry answers', async () => {
    const fake = FakeAnalysisService.empty();
    fake.failNext('createPlan', problem(500, 'INTERNAL', 'RuntimeError: broke'));
    const { user } = renderApp(fake, '/plan');
    expect(await screen.findByRole('alert')).toHaveTextContent('RuntimeError: broke');
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('region', { name: 'Answer' })).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('a failed preset load leaves None, with a notice', async () => {
    const fake = FakeAnalysisService.empty();
    fake.failNext('listPlanPresets', problem(500, 'INTERNAL', 'no presets'));
    renderApp(fake, '/plan');
    expect(await screen.findByText(PRESETS_FAILED)).toBeInTheDocument();
    const select = screen.getByLabelText('Preset');
    expect(
      within(select)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual([NONE_LABEL]);
    expect(screen.getByLabelText('Replicate agreement (β)')).toHaveAccessibleDescription(
      'Enter a value.',
    );
  });

  it('"Updating…" is announced in an aria-live region', async () => {
    const { user } = await answeredPage();
    const status = screen
      .getAllByRole('status')
      .find((s) => s.getAttribute('aria-live') === 'polite');
    await user.type(screen.getByLabelText('Price per library'), '1');
    expect(status).toHaveTextContent('Updating…');
    await waitFor(() => expect(status).toHaveTextContent(''));
  });
});
