// The Plan page's responses captured by `npm run fixtures` (planning frontend spec FE-15), typed
// by the contract. Each plan holds the URL query the page shows it for, the body the page sends
// for that query, and the service's answer. Treat them as read-only; `copy` before changing.
import type { PlanRequestBody, PlanResponse, PresetInfo, Problem } from '../src/api/service';
import ceiling from './fixtures/plans/ceiling.json';
import ceilingGuess from './fixtures/plans/ceiling_guess.json';
import defaults from './fixtures/plans/defaults.json';
import noNoise from './fixtures/plans/no_noise.json';
import presets from './fixtures/plans/presets.json';
import problemInvalid from './fixtures/plans/problem_invalid.json';
import short from './fixtures/plans/short.json';
import unreachable from './fixtures/plans/unreachable.json';

export interface PlanFixture {
  query: string;
  body: PlanRequestBody;
  response: PlanResponse;
}

function as<T>(json: unknown): T {
  return json as T;
}

export const plans = {
  presets: as<PresetInfo[]>(presets),
  /** The default plan: reaches the target. */
  defaults: as<PlanFixture>(defaults),
  /** Short of the target, more reads help; prices set (FEASIBLE). */
  short: as<PlanFixture>(short),
  /** beta = 5 from the person, 2,000 variants: the ceiling (FE-18), INFEASIBLE. */
  ceiling: as<PlanFixture>(ceiling),
  /** The ceiling with the placeholder preset's beta. */
  ceilingGuess: as<PlanFixture>(ceilingGuess),
  /** No effect up to the MDE search's largest reaches the target (mde null). */
  unreachable: as<PlanFixture>(unreachable),
  /** "No extra noise": beta = Infinity from the person. */
  noNoise: as<PlanFixture>(noNoise),
  /** 100 variants at 0.1%: no variant flagged, PLAN_INVALID on scenario.prevalence. */
  problemInvalid: as<{ query: string; body: PlanRequestBody; problem: Problem }>(problemInvalid),
};

/** Every plan fixture, by name. */
export const PLAN_FIXTURES: Record<string, PlanFixture> = {
  defaults: plans.defaults,
  short: plans.short,
  ceiling: plans.ceiling,
  ceilingGuess: plans.ceilingGuess,
  unreachable: plans.unreachable,
  noNoise: plans.noNoise,
};
