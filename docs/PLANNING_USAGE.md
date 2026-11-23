# Planning an experiment: `python -m data.plan`

Experiment planning answers "which experiment do I need to detect this effect?" before any data
exist. You describe the data the experiment will produce (a scenario) and the question (an effect
and a power target); the plan reports the power, the smallest detectable effect, whether more
depth can reach the target, how many variants are needed, and the cheapest design.

## Run it

From `src/`:

```
python -m data.plan PLAN.toml --out DIR [--overwrite]
```

It writes four files into `DIR` and prints their paths:

| File | Content |
| --- | --- |
| `plan_summary.tsv` | One row: power at the reference design, `mde` (smallest detectable effect), `saturated_power` and `depth_can_reach_target`, `required_units`, the chosen design (`choice_*`). |
| `plan_designs.tsv` | One row per design of the design space: replicates `R`, depth multiplier `m`, cost, power, `reaches_target`, `chosen`. |
| `plan_assumptions.tsv` | Every number the plan rests on, with its source: `user`, `preset:<name>`, `default` or `derived`. |
| `plan.json` | Versions, `plan_id`, the full request with the source of every value, and the provenance. |

`DIR` must be empty unless `--overwrite` is given. An invalid plan file prints `error:` and every
problem on stderr, writes nothing, and exits with code 2.

The same request, as JSON, is `POST /api/v1/plans` of the analysis service; `GET
/api/v1/plan-presets` lists the presets. The service does not run the simulation check
(`n_sim` must be 0).

## A plan file

```toml
[plan]
id = "sortseq_pilot"
preset = "placeholder"           # optional; without it beta and depth_spread are required

[scenario]
n_units = 12000
n_bins = 4
n_replicates = 3
reads_per_library = 2.4e7
prevalence = 0.05

[question]
effect = 0.4
power_target = 0.8

[design_space]
replicates = [2, 3, 4]
depth_multipliers = [0.5, 1, 2, 4]

[prices]
per_library = 300
per_million_reads = 4
```

| Table | Key | Meaning |
| --- | --- | --- |
| `plan` | `id` | Your name for the plan (letters, digits, `_ . -`, up to 64). Required. |
| | `preset` | Fills `beta`, `depth_spread` and `baseline`. Only `placeholder` exists, and its values are a guess, labelled as such in every output. |
| `scenario` | `n_units` | Variants in the library (at least 2 x `n_folds`). |
| | `n_bins` | Bins each variant is read out over (2 to 64). |
| | `n_replicates` | Independent libraries in the reference design (at least 2). |
| | `reads_per_library` | Reads per library over all variants. |
| | `prevalence` | Share of variants that carry the effect. |
| | `beta` | Replicate concentration (overdispersion; larger is less noisy, `inf` for multinomial). Required without a preset. |
| | `depth_spread` | SD of log per-variant depth (0: every variant equally deep). Required without a preset. |
| | `baseline` | Read share per bin without the effect (default uniform). |
| | `n_folds`, `seed` | Folds of the analysis (default 5); seed of the scenario (default 0). |
| `question` | `effect` | The effect to detect: how much it raises the log-ratio of reads in the top bin over the bottom bin of a variant that carries it, as a linear trend over the bins (`effect_fold` = e^effect). Required. |
| | `alpha`, `power_target` | Test level (default 0.05) and the power to reach (default 0.8). |
| | `n_sim`, `seed` | Simulated datasets for a check of the forecast by simulation (default 0: off; slow). |
| `design_space` | `replicates`, `depth_multipliers` | The designs to price (defaults `[2, 3, 4]` and `[0.5, 1, 2, 4]`). |
| `prices` | `per_library`, `per_million_reads` | Cost of a library and of a million reads (default 0). |

The forecast does not depend on the replicate count (D-7): replicates change the cost, not the
power, and every plan says so (`replicates_affect_power = FALSE`).
