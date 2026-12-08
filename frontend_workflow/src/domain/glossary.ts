// The terms this app uses, each in plain words and, where it matters, how the core computes it.
export interface Term {
  term: string;
  plain: string;
  exact?: string;
}

export const GLOSSARY: Record<string, Term> = {
  marker: {
    term: 'Marker',
    plain:
      'Something a run can have or not: a case input (the document is German), a path through the workflow (the retry branch ran), or a value a step recorded (the tool answered with a whole number).',
    exact:
      'A hypothesis of the workflow-runs adapter: a binary or categorical feature of each run, coded on its failure position.',
  },
  heldOut: {
    term: 'Held-out cases',
    plain:
      'The runs are split by case into five parts. Each part is predicted by a model trained on the other four, so a marker only counts if it helps on cases the model has never seen.',
    exact:
      'Evidence GROUPS (SC-47): within-replicate pairs, folds by group (case), n_folds = 5. Runs of one case never sit on both sides.',
  },
  gain: {
    term: 'Prediction improvement',
    plain:
      'How much better the outcome of held-out runs is predicted when the model knows the marker. 5 % means the model gave what actually happened (success or failure) a 5 % higher probability, on average.',
    exact:
      'exp(g_rw) − 1, where g_rw is the held-out log-likelihood gain of the model with the marker over the baseline, in nats per run (core/transfer.py). The average is a geometric mean over runs; the range is a 95 % bootstrap interval that resamples cases.',
  },
  shuffle: {
    term: 'Shuffle test',
    plain:
      'The marker is moved at random between runs many times. If the real marker predicts better than almost all shuffled copies, the link is not chance.',
    exact:
      'Permutation null UNITS (SC-47): whole per-run values are permuted within cases where the marker varies inside a case (UNITS_WITHIN_GROUPS), else between cases (GROUPS). p = (1 + #{g_null ≥ g_obs}) / (1 + n_perm).',
  },
  correction: {
    term: 'Correction for many markers',
    plain:
      'Testing many markers at once makes some look linked by luck. The threshold is tightened by the number of markers tested, so the expected share of false alarms stays at the chosen level.',
    exact:
      'Holm’s step-down procedure over the spec’s hypotheses whose permutation test ran (multiplicity HOLM). It controls the family-wise error rate at alpha. The number of shuffles is raised until the smallest adjusted p can reach alpha (SC-48).',
  },
  power: {
    term: 'Power',
    plain:
      'If a marker really changed the odds of failure by the target amount, how often would this analysis find it? 80 % or more is the usual bar for calling a marker ruled out.',
    exact:
      'Simulated datasets with the same runs and cases and a planted effect of delta_star on the log-odds of failure; power is the share in which the held-out gain clears the null’s threshold at the uncorrected alpha (core/power.py estimate_groups). With the correction for many markers the real power is lower than this figure.',
  },
  target: {
    term: 'Target effect',
    plain:
      'The smallest effect worth finding, as a change in the odds of failure. 1.65× means, for example, a failure rate going from 20 % to about 29 %.',
    exact:
      'delta_star, on the log-odds scale of the failure probability; odds ratio = exp(delta_star). For a marker with several levels it is the standard deviation of the planted level effects.',
  },
  discovery: {
    term: 'Discovery runs',
    plain:
      'Step patterns are found automatically on a share of the cases. Those runs are then left out of the analysis, so a pattern is never tested on the runs it was found on.',
    exact:
      'The split is by case, seeded: sha256("<seed>|discovery-split|<case>") read as a number in [0, 1) is compared with the share. The search writes a learned set (scorer workflow_strand, exclusion DROP by case); an analysis naming it drops the runs of those cases, counted in the run record under features.exclusions.',
  },
  resolution: {
    term: 'Resolution of the shuffle test',
    plain:
      'With N shuffles, the strongest possible result is “none of the N shuffles did as well”. A finding at that limit is as strong as this test can say, not necessarily stronger than the threshold by a wide margin.',
    exact:
      'The smallest p is 1 / (n_perm + 1); under Holm the smallest adjusted p is m / (n_perm + 1). At that value a single shuffle at least as good as the observed gain lifts p by 1 / (n_perm + 1).',
  },
};
