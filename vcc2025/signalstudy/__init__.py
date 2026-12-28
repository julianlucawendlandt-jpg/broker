"""The feature-signal study: which properties of a knocked-down gene predict the expression
profile its knockdown produces.

This package answers one question and emits one table. It scores a *grouping of perturbations*
by the cross-replicate log-likelihood gain per read of predicting the perturbations' pseudobulk
profiles from that grouping, over a pooled baseline, using the framework's own discovery
objective (`data.discovery.objectives.cross_rep_gain`) unmodified. Candidates come from a
pre-registered list and from discovery algorithms, in one adaptive run, screened and ranked
together by the framework's orchestrator (`data.discovery_runs.run_discovery`).

There is no model scoring, no ceiling normalisation and no submission format here; those belong
to the recoverability study in the sibling phase packages.

**The one hard rule of this package.** A candidate's grouping is always read back out of its own
artifact: `grouping.labels_of(grouping.values_of(artifact, sequences))`. The orchestrator screens
and de-duplicates candidates on `learned.score_artifact` values, so any grouping the module
scored but the artifact does not reproduce would be ranked on one quantity and de-duplicated on
another. Every candidate constructor in `encoding` therefore comes with the guarantee that its
artifact's values *are* its labels, and `tests/test_encoding.py` checks it for each.

Layering (a module imports only from lower layers):

0. `errors`                     the study's exceptions
1. `attributes`                 the frozen pre-registered candidate list and its digest
2. `encoding`                   perturbation attributes as an ACGT string, and the artifacts
                                that read it back; `grouping` the labels and the gain
3. `tensor`                     the (2, units, bins) pseudobulk counts, built once
4. `dataset`                    the two split halves as INDEPENDENT replicates of a
                                `LoadedDataset` the orchestrator accepts
5. `generators/*`               the discovery algorithms, each a partition generator
6. `module`                     the `DiscoveryModule`: hand-written and discovered candidates
                                in one `CandidateSet`, plus the Jaccard `merge` hook
7. `report`, `run`              the derived `signal.tsv` and the command line

Nothing here modifies the framework. `data.discovery.objectives`, `data.discovery_runs`,
`data.adapters.utils.discovery` and `data.adapters.utils.learned` are imported as they stand,
and `vcclib` is reused from the recoverability study for seeds, tables, manifests and HDF5
streaming.
"""
