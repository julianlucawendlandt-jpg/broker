# Data module: spec change log

This log records every change made to *Data module: test specification for TDD* (Nov 13, 2026)
while the data module (`src/data/`) and its tests were built. The core change requests CR-1 and
CR-2 are logged in the core change log, `docs/SPEC_CHANGES.md` (SC-07, SC-08). Their test
amendments are summarised here in DS-15. DS-17 records what the API spec changed in the data
module. DS-18 adds a second adapter, for polysome-profiling MPRA. DS-19 summarises the stored
adapters of the adapter builder spec, logged in `docs/ADAPTER_BUILDER_SPEC_CHANGES.md`. DS-20
summarises feature discovery, logged in `docs/DISCOVERY_SPEC_CHANGES.md`.

Each entry gives:

- the spec section;
- the original text, quoted exactly ("Was"), where the spec had one;
- the replacement ("Now");
- why it changed;
- the code and tests it affects.

Entries are in three groups:

- **A. Corrections.** The spec was wrong or contradicted itself.
- **B. Additions.** The spec was silent or ambiguous, and a rule is added.
- **C. Test inputs and test suite.**

## Status (Nov 13, 2026)

- **Tests.** Every test of the spec is implemented, plus the additions listed in DS-01:
  - `test/test_data_layer01.py`: DC, MA, CO, FK, QC;
  - `test/test_data_adapters.py`: AB, RB;
  - `test/test_data_assemble.py`: AS, and CF / DA-05 parametrised over every registered
    adapter;
  - `test/test_data_specs_export.py`: SP, EX (with EX-08 of the API spec, DS-17);
  - `test/test_data_store_pipeline.py`: ST, PI;
  - `test/test_data_acceptance.py`: DA-01 to DA-04, and the TinyRibo version of CR2-02;
  - `test/test_data_boundary.py`: the core/data boundary and the layering;
  - `test/test_data_mpra.py`: MP, the polysome MPRA adapter (DS-18).
- **DA-03 passes.** By the spec, the legacy files may now be deleted:
  `analysis/recoverability/features.py`, `panel.py`, `src/data/features.py` and
  `src/data/synthetic.py`, together with DA-03. They are **not** deleted. That is the owner's
  decision, and other legacy scripts still import them.
- **DA-04 passes** (run of Nov 13, 2026, about 12.5 minutes): AUG is RECOVERABLE and ST is
  not. It is marked slow.

---

## A. Corrections

### DS-03 drop\_empty: which replicates count, and where the dropped reads go

- **Section:** Layer 3 `data.assemble`, `drop_empty`; Layer 1 `data.qc`, `report`.
- **Was:** "`drop_empty(records, arrays)` | → (records, arrays, drops). A unit is dropped
  (NO\_READS) when its total over every independent replicate and channel is 0; reads only in
  PSEUDO replicates do not keep it".
- **Now:**
  - The signature is `drop_empty(records, arrays, independent)`. `arrays` maps (replicate,
    channel) to {unit\_id: array}, and `independent` names the INDEPENDENT replicates.
  - `build` moves the reads of every unit dropped here from `assigned` to `dropped_unit` in
    each account (`assemble._move_dropped`). Such reads exist only in PSEUDO replicates.
- **Why:**
  - **Kinds.** `drop_empty` cannot tell independent from PSEUDO replicates from records and
    arrays alone.
  - **Accounts.** `densify` runs before `drop_empty`, so a dropped unit's PSEUDO reads were
    counted as assigned. `qc.report` must then raise ContractViolation ("assigned count
    differs from the sum of that replicate's arrays"), because the unit's array is gone. Every
    build with such a unit would fail.
- **Tests:** AS-02 (both parts). The second part is added: a PSEUDO replicate holding t6's
  reads gives ReadAccount(6, 1, 0, 0, 5).
- **Affects:** `assemble.drop_empty`, `assemble._move_dropped`, `assemble.build`.

### DS-08 CF-02 cannot compare the full content hash after shuffling

- **Section:** Layer 3 `data.conformance`, CF-02.
- **Was:** "Shuffling the rows of every count file, and building under a different NumPy global
  seed, gives the same dataset content hash".
- **Now:**
  - Building again under another NumPy global seed gives the same full content hash.
  - Shuffling the rows of every count file gives the same hash of every dataset field except
    `provenance` (`conformance.data_hash`).
- **Why:** The provenance holds every file's digest and the manifest fingerprint. The spec
  requires this for CF-07 and DA-02, and provenance is part of the content hash. A shuffled
  file has other bytes, so the full hash must change, and the check as written could never
  pass. What CF-02 is meant to show is that the data do not depend on row order. That is
  exactly the hash without provenance.
- **Also:**
  - **Count files must be line based.** CF-02 shuffles them line by line after one header
    line. This is a requirement on every adapter's count format.
  - **CF-04 needs no format knowledge.** It declares every count file twice in the manifest
    object; `densify` sums rows from different files.
  - **CF-06 does more.** Besides `check_contract`, it builds an `AnalysisSpec` for every
    catalog entry and checks each plant vector's length.
  - **The API.** Each check is `cfNN_…(fixture, work) -> [failure]`. `CHECKS` maps the ids
    to the checks, and `run_all` runs them all.
- **Affects:** `conformance.py`; `test_data_assemble.py::test_da05_conformance`.

### DS-02 manifest.load and the adapter registry

- **Section:** Layer 1 `data.manifest`, `load`; module map ("Each layer depends only on layers
  below it").
- **Was:** "`load(path)` | → Manifest … | parse, validate, file\_digest, fingerprint,
  base.known".
- **Now:** `load(path, known_adapters=None)`. The default reads `data.adapters.base.known()`
  through an import inside the function, so the Layer-1 module has no import-time dependency
  on Layer 2. Callers can also pass the names themselves.
- **Why:** The spec's call table makes Layer 1 call Layer 2. That contradicts its own layering
  rule. The inner import keeps both the call the spec asks for and import-time layering.
  `test_data_boundary.py` allows exactly this one inner, upward import.
- **Affects:** `manifest.load`.

### DS-11 pipeline.main: invalid analysis settings also exit 2

- **Section:** Layer 6 `data.pipeline`, `main`.
- **Was:** "exit 2 and the message on stderr for any DataError".
- **Now:** Exit 2 for any DataError, and also for the core's InvalidSpec and InvalidDataset.
- **Why:** `specs.build` raises InvalidSpec for an unknown hypothesis or analysis key, as SP-03
  requires. Both are mistakes in the manifest. The core raises InvalidDataset when an adapter
  produces an invalid dataset (AS-06). Without this change these would end in a traceback
  instead of a message.
- **Affects:** `pipeline.main`.

---

## B. Additions (the spec was silent or ambiguous)

### DS-04 Ribo-seq adapter details

- **Structure length.**
  - **Was:** "NO\_STRUCTURE (structure "file" without rows for id)".
  - **Now:** NO\_STRUCTURE also when the transcript's structure track is not as long as its
    sequence. This applies to "file" and "vienna".
  - **Why:** `structure_columns` reads p\[i\] and g\[min(i + 12, n − 1)\] with n the track
    length. A shorter track would read past it or give wrong look-ahead values.
- **fold\_window.** A parameter `fold_window` (default 40) is added. The spec names it in the
  `read` row ("folding window `fold_window` = 40") but not in the parameter table.
- **Vienna tracks.** The definition is the legacy `data.features._fold_tracks`:
  - paired = 1 where the MFE structure of the whole sequence pairs the base;
  - local\_dG = MFE of seq\[i − w//2 .. i + w//2\].
- **Reading.**
  - `read_counts(path, source=None)` takes the relpath to store as `LongCounts.source`.
  - A row with fewer fields than the header, and FASTA text before the first header, raise
    ReaderError.
  - An invalid `structure` value, or a missing annotation role, raises ManifestError in
    `read`.
- **Constants.** START\_HALF 2, AHEAD (5, 20) and DG\_AHEAD 12 are fixed, as in the legacy
  code. They are not parameters.
- **Versions.** The adapter is version "1.0.0"; `data.__version__` is "0.1.0".

### DS-05 Plants

- **Was:** "Pattern. One standard normal value per level … then scaled so that the log-rate it
  adds has population sd δ over all positions of the dataset."
- **Now:**
  - If the added log-rate has sd 0 (up to rounding), the pattern is the zero vector. That
    happens, for example, when no position has an active level.
  - The generic part is in `featurekit`, so every adapter can use it:
    - `linear_effect(feature, b)` is X b per unit;
    - `pattern(feature, delta, gen, group_size)` draws, centres and scales.

    The Ribo-seq adapter supplies only the generator `core.rng.derive(0, "plant", hypothesis,
    component)` and group\_size 4 for sw.
- **Why:**
  - Scaling by δ / 0 is undefined.
  - Keeping the generic helper out of the adapter follows the spec's rule that only the
    adapter knows the assay.
- **Tests:** RB-14; RB-15 (added).

### DS-06 QC depth with several channels

- **Was:** "`depth` (replicate → (median, mean) reads per kept unit)", and `qc_reads` has one
  row per (replicate, channel) with median\_reads and mean\_reads.
- **Now:** A unit's reads are summed over all channels of the replicate. Each `qc_reads` row
  repeats its replicate's depth. With no kept units, depth is NaN.
- **Why:** The two definitions differ only for multi-channel assays, and the spec does not
  choose. Per-replicate depth is what QCReport stores.

### DS-07 ReaderError line numbers

- **Section:** Layer 2 `data.adapters.ribo`, readers; RB-02.
- **Now:** Lines are counted from 1, with the header as line 1, so "a repeated (t1, 9) on line
  3" is the second data row. A missing column is reported on line 1. A structure transcript
  whose positions are not 0..n−1 is reported on the line of its first row.
- **Why:** The spec fixes "1-based line" but not whether the header counts. Counting it gives
  the line number an editor shows.

### DS-09 Spec building

- **bundles and plants.**
  - **Was:** "InvalidSpec naming every key that is neither an AnalysisSpec field nor
    `hypotheses`".
  - **Now:** `bundles` and `plants` are also refused, in the adapter defaults and in
    `[analysis]`.
  - **Why:** `build` derives both from the catalog. A value set in the manifest would be
    silently overwritten.
- **No hypotheses named.** "all entries if absent" also covers an empty list. The core's
  default `hypotheses` is (), so after merging the key is never absent.
- **Repeated names.** A name listed twice in `hypotheses` is used once.

### DS-10 Export details

- **transfer.** A pair row's `n_units` is the number of distinct units among that pair's unit
  gains (the spec is silent). The headline row has cross = TRUE.
- **design.** `m` is empty when the chosen design has a fixed N instead of a multiplier.
- **identifiability.** A row holds `contrast_se[h]`, `contrast_status[h]` (empty if absent) and
  the ranking joined by ";".
- **fmt.**
  - NumPy scalars are formatted like Python ones. `repr(np.float64(x))` would give
    "np.float64(x)".
  - "\\r" is refused like tab and "\\n".
  - A value with no table form raises ContractViolation.
- **write.** ContractViolation for an unknown table name, or a row whose length differs from
  the header.
- **QC rows.** `qc.tables` returns values, and `write` formats every cell with `fmt`.
- **Run record.**
  - **Was:** "`write_run_record(out_dir, manifest, build, specs, results)` → `run.json`: …
    build cache hit …"
  - **Now:** The signature adds `build_hit=None`, because a BuildResult does not know whether
    it came from the cache.
  - `run.json` has these keys: dataset\_id, data\_version, core\_version, adapter {name,
    version}, manifest\_fingerprint, dataset\_hash, build\_hit, specs (spec\_id → fields) and
    results (spec\_id → provenance). Non-finite floats are written as "inf", "-inf" or "nan".
- **RunReport.paths** also holds "run" → path of run.json.

### DS-12 Store details

- `build.json` holds `qc` (drops as \[unit, reason\], reads as \[replicate, channel, five
  counts\], depth) and `adapter` \[name, version\].
- Files are written to a temporary name and then renamed, so an interrupted save leaves no
  half-written file under the final name. The temporary name is unique per write (DS-23), so
  two builds saving the same key at once never share it.
- `load` returns None on any error, including an adapter that is no longer registered.

### DS-13 Contract details

- `ReadAccount.is_conserved` is a property. `contracts.ACCOUNT_FIELDS` lists the five fields in
  order.
- `ReplicateDecl` rejects a kind outside {INDEPENDENT, PSEUDO} with ValueError, like `Drop`.
  `manifest.validate` checks the raw text first, so a manifest never reaches that error.
- `LongCounts` stores read-only arrays and rejects columns of different lengths.
- `FeatureSet.names` is the set of feature and stratum names (`catalog`'s `available`).
- `featurekit.categorical`, `multi_categorical`, `binary` and `continuous` take optional
  `unit_ids`. FK-04 requires the error to name the unit.

### DS-14 Manifest details

- An `[annotation]` role may be a path or an inline table {path, checksum}.
- Further problems that `validate` reports:
  - a non-table `[params]`, `[annotation]` or `[analysis]`;
  - a replicate without an id;
  - a file entry without a path.
- Checksums are compared in lower case.

### DS-17 Changes requested by the API spec (DC-10) and made for it

*Analysis service API: specification for TDD* (Nov 13, 2026) requests DC-10 and reuses the
export and catalog code. Its own log is `docs/API_SPEC_CHANGES.md`.

- **DC-10, as requested.**
  - **Was:** `write_run_record(out_dir, manifest, build, specs, results, build_hit=None)`
    built the record and wrote it.
  - **Now:** `export.run_record(manifest, build, specs, results, build_hit=None) -> dict`
    returns the record. `write_run_record` writes `run_record(...)` exactly as before (sorted
    keys, indent 2, final "\\n"), so `run.json` is byte-for-byte unchanged.
- **Additions to `export`, so that the pipeline and the service share one implementation:**
  - `run_tables(results, dataset_id, qc_report)`: every table of one run, cells as text. It
    holds the rows of each (spec\_id, ResultSet) in that order, then the two QC tables
    formatted with `fmt`. `pipeline.run` now calls it instead of assembling the tables
    itself; its output is unchanged.
  - `tsv_text(name, rows)`: the text of one TSV file. `write` now writes `tsv_text(...)`, and
    its checks (unknown table, wrong row length) moved there unchanged. The service's TSV
    download returns the same text, so it is byte-identical to the file (API RN-05).
  - `jsonable` is public; it was `_jsonable`.
  - `spec_record(spec)`: every field of a spec as JSON values, the form `run.json` uses. The
    service's spec preview shows the same form.
- **The `available` argument of `catalog` may be any container.**
  - **Was:** `ribo.catalog` tested `set(...) <= available`, so `available` had to be a set.
  - **Now:** every component, extra baseline feature and stratum must be `in available`. The
    service passes a container that holds every name, to list the whole catalog of any
    adapter without knowing it. The result for a set is unchanged.
- **Tests:** EX-08 (`test_data_specs_export.py`) checks that the written `run.json` loads as
  `run_record(...)` for the same arguments, including a non-finite provenance value.
- **Affects:** `export.run_tables`, `tsv_text`, `write`, `jsonable`, `spec_record`,
  `run_record`, `write_run_record`; `pipeline.run`; `adapters.base.Adapter.catalog`
  (docstring); `adapters.ribo.catalog`.

### DS-18 A second adapter: polysome-profiling MPRA (`mpra_polysome`)

The spec defines one adapter, Ribo-seq. A second one is added for designed 5' leader libraries
measured by polysome profiling, first used on GEO GSE114002 (mCherry pair). Nothing else in
the data module changes its behaviour. The adapter is `src/data/adapters/mpra.py`; its module
docstring gives the full rules.

- **Units and positions.**
  - A unit is one leader. Its positions are the polysome fractions in order of ribosome load,
    so unit length = P, the number of aligned fractions, and anchor = 0.
  - **Why:** the core's GLM is a multinomial over a unit's positions given its total. With the
    fractions as positions it models exactly how a leader's reads spread over the gradient. T8
    then sweeps bin widths over neighbouring fractions (defaults 1 and 3).
- **Features are leader properties crossed with the fraction.**
  - A property with c codes becomes a feature with c × P columns, level code × P + fraction
    (CATEGORICAL for one code per leader, MULTI\_CATEGORICAL for several). A continuous
    property, standardised over the kept leaders, is CONTINUOUS(P), its value in the column of
    the row's fraction.
  - **Why:** a property that is constant over a unit's positions cancels in the normaliser, so
    it could never move reads. No core change is needed.
  - Baseline covariate `fraction` (CATEGORICAL(P)). No strata: the permutation null shuffles
    the fractions within each leader. Every catalog entry has `stratum` None.
  - Hypotheses: UAUG, UORF, UAUG\_OOF, UAUG\_IF, KOZAK (bases −5 .. −1), NT (the last
    `nt_window` bases), GC, STRUCTURE (the MFE of the leader from ViennaRNA, when `structure`
    is "vienna") and SHUFFLED. SHUFFLED is a negative control: the UAUG labels permuted among
    the leaders by `derive(0, "mpra", "shuffled")`.
  - Plants: a shift of the reads towards heavier fractions. Column (code, f) gets
    s\_code × (f − (P − 1)/2), then the vector is scaled to sd δ. s is 1 for a single code;
    otherwise s is standard normal per code, centred within each position's 4 bases.
- **Counts files are read by the adapter itself, twice.**
  - The files are the GEO CSVs, gzipped when the name ends in ".gz". The columns used are
    `utr` and the columns named by digits; every other column is ignored.
  - The leaders are in the count files. So `read` reads them for the sequences and the read
    totals, and `count_tables` reads them again for the counts.
  - Zero cells are not emitted as LongCounts rows.
- **`count_tables(manifest)` needs a parameter.**
  - It needs `fraction_map`, and the protocol passes no parameters. It therefore takes the
    manifest's `[params]` over the adapter defaults. `assemble.build` has resolved and checked
    them before.
- **`fraction_map` is a list.** It holds one list per replicate, in manifest order, mapping
  each fraction column to a position.
  - **Why:** the service's `ParamInfo.type` allows only int, float, bool, str and list. A
    mapping by replicate id would have needed an API change.
- **Unit ids are hashes.**
  - The id is 16 hex digits of BLAKE2b-64 of the leader, personalised "id". Groups are
    "g" + BLAKE2b("group") mod `n_groups`. Subsampling keeps the `max_units` smallest
    BLAKE2b("sample").
  - **Why:** LongCounts stores ids as a NumPy unicode array. 50-nt ids would take 200 bytes
    per row, about 440 MB for one GSE114002 file. `core.rng.stable_hash` is not used, because
    its JSON encoding is about five times slower over a million leaders.
- **Three new drop reasons** in `contracts.DROP_REASONS`. The first that applies wins:
  - MISSING\_REPLICATE: an INDEPENDENT replicate does not list the leader.
  - LOW\_READS: fewer than `min_reads` reads in an INDEPENDENT replicate.
  - SUBSAMPLED: more than `max_units` (> 0) leaders remain, and this leader is not among the
    ones kept.

  The reads of these leaders are counted as `dropped_unit`.
  - **Why:** these are unit filters of the assay. They use read totals, so here the units
    depend on the counts. Features still never do. CF-04 passes because doubling only raises
    totals.
- **Shared helpers moved into `featurekit`.**
  - `BASES`, `STOP_CODONS` and `encode` moved there from `adapters.ribo`, which imports them,
    so `ribo.encode` still exists.
  - `scale_effect(feature, b, delta)` is the scaling step of `pattern`, now shared with the
    trend plants. Behaviour is unchanged.
- **Tests:**
  - MP-01 to MP-13 in `test/test_data_mpra.py`;
  - DA-05 (conformance) runs for `mpra_polysome` too;
  - the layering test lists `adapters.mpra` at layer 2.
- **Affects:** `adapters/mpra.py` (new), `adapters/__init__.py`, `contracts.DROP_REASONS`,
  `featurekit` (`encode`, `scale_effect`), `adapters/ribo.py` (imports only).

### DS-19 Stored adapters (adapter builder spec)

*Adapter builder backend: specification for TDD* (Nov 14, 2026) adds stored adapters: an
`adapter.yaml` plus Starlark files, loaded by name from an adapter store. Its change log is
`docs/ADAPTER_BUILDER_SPEC_CHANGES.md`. What it changes in this spec's modules:

- **New sub-packages** of `data.adapters`: `utils` and `load` at layer 2, `build` at layer 4.
  `test_data_boundary.py` checks their own import rules too.
- **Contracts.**
  - A `Drop` reason is any upper-case code; DC-04 is changed (AB-07).
  - `Manifest` gains `adapter_version` and `adapter_pinned` (AB-14).
  - Every exception pickles with its fields (AB-06).
- **Featurekit** receives the MPRA helpers; MPRA's behaviour is unchanged (AB-05).
- **Registry and manifest.** `base.get(name, version)` serves built-in and stored adapters.
  `manifest.load` resolves a stored adapter's version once, and the other modules use
  `base.for_manifest` (AB-14).
- **Provenance, fingerprint, cache key, run record.** These change for stored adapters only;
  built-in values are unchanged (AB-15).
- **Store.** New `with_catalog`, used by `load` (AB-11).
- **Tests.**
  - DA-05 (conformance) parametrises over `base.builtins()`.
  - `test/conftest.py` gives the test session its own `ADAPTER_HOME`.

### DS-20 Feature discovery (discovery spec)

*Feature discovery interface: specification for TDD* (Nov 15, 2026) adds learned features:
JSON artifacts a discovery module proposes from a draft's discovery data, scored by the loader
so that a unit the artifact was trained on gets no value. Its change log is
`docs/DISCOVERY_SPEC_CHANGES.md`. What it changes in this spec's modules:

- **New modules:**
  - `data.adapters.utils`: `unitset`, `learned` (artifact kinds, scorers, the exclusion rule),
    `discovery` (the module contract), `discovered` (data-contract hash, the YAML it writes,
    V-10 to V-16);
  - `data.adapters.build.discover` (ordering, runs, strength, apply, clear);
  - `data.discovery` (the registry and the test doubles).

  `test_data_boundary.py` checks their import rules (BD-01).
- **Contracts.** `DROP_REASONS` gains `USED_FOR_DISCOVERY`.
- **Loader.** A feature source `learned` (DI-03). `featurekit.continuous` and `by_fraction`
  accept missing values; the feature preview counts them.
- **Assemble.** `assemble.data_stages` is split out, so discovery runs the read, units and
  count tables stages alone.
- **Conformance.** CF-08 is a check; CF-09 is the warning `FIXTURE_ALL_DROPPED`.
- **Summary.** `DatasetSummary` reports dropped counts per learned feature and the overlap with
  the training units; warning `LEARNED_FEATURE_SPARSE`.
- **Core.** Missing feature values (the discovery spec's CR-1) are logged as SC-45.

### DS-21 The first discovery modules (discovery modules spec)

*Discovery modules v1: test specification* (Nov 16, 2026) adds the modules `kmer_assoc` and
`gapped_pair`. Its change log is `docs/DISCOVERY_MODULES_SPEC_CHANGES.md`. What it changes in
this spec's modules:

- **New modules** in `data.discovery`: `objectives` (the discovery loss; numpy and
  `data.adapters.utils` only, BD-05), `patterns`, `kmer_assoc`, `gapped_pair`. The registry
  offers the two modules only for testing until their gate passes (DM-14).
- **`utils/learned.py`:** any alphabet (DM-03), `kmer_set` k from 1 (DM-04), the kind
  `gapped_pair` (DM-05), the key pattern (DM-06).
- **`utils/discovery.py`:** `score_description` (DM-08); the redundancy rule (EC-08,
  `drop_redundant`, DM-07).
- **`build/discover.py`:** EC-08 in the run, `redundancy_rho` in the scheme, the drop reason
  `REDUNDANT`, feature names with numbered suffixes (DM-06, DM-07).
- **Tests.** The new suites listed in DM-01; the marker `perf` (DM-02).

### DS-22 Workflow runs: an adapter, step discovery and the n8n source

Repeated runs of a multi-step process (an automated workflow, an agent) on a set of cases enter
the recoverability core through the regular build, using the core's SC-47 options.

- **`adapters/workflow.py`** (layer 2, the built-in adapter `workflow_runs`). Input: run
  records (JSON Lines: run, case, version, success, stage, attributes, steps) in one
  INDEPENDENT replicate, and the optional annotation `patterns`. A unit is a run, its group the
  case, its positions success and failure (one count). Hypotheses on the failure position:
  `case.<attribute>`, `version`, `step.<pattern>`; covariate `outcome` (the baseline).
  Analysis defaults: `evidence = GROUPS`, `null = UNITS`, `multiplicity = HOLM`,
  `delta_star = 0.5` (log-odds of failure). Drops `OTHER_VERSION` and `USED_FOR_DISCOVERY`.
  The catalog is derived from the hypothesis names (it lists none for a container that only
  answers `in`, since the hypotheses depend on the runs).
- **`steps.py`** (layer 1): runs of steps -> aligned strands, moved from `n8n/encode.py`; the
  step name is the strand `step`, and `text_class` lives here.
- **`stepdiscovery.py`** (layer 4, `python -m data.stepdiscovery`): splits the cases, runs the
  discovery modules on the discovery share's runs and writes the patterns file (format
  `workflow-patterns/1`: the patterns' artifacts, the strands they use as encoded, the
  discovery cases, the versions). Adapters never import `data.discovery` (BD-01), so discovery
  is a separate step whose output the adapter reads; the adapter refuses a file whose strands
  are encoded differently for its runs.
- **`utils/discovery.py`:** `Limits`, `call`, `contract_problems`, `screen`, `Dropped` and
  `drop_redundant_candidates` moved here from `build/discover.py` (which imports them), so a
  layer below the builder can run a module.
- **`n8n/runs.py`, `python -m data.n8n runs`:** a snapshot as run records (case input as the
  attributes, trajectories as steps without n8n's field wrapping), patterns from
  `stepdiscovery`, and a manifest for `python -m data.pipeline`. Removed with `data/n8n`
  (DS-23): the service's n8n source writes the run records now.
- **Tests.** `test/test_data_workflow.py`; the adapter joins the conformance checks (DA-05).

### DS-23 Persistent storage (persistent storage spec)

*Persistent data storage and snapshots* moves getting data in out of this module: uploads and
pulls produce snapshots in the new packages `storage` and `sources`, and the service builds a
dataset from a copy of a committed snapshot. docs/STORAGE.md describes them. What it changes
here:

- **`manifest.file_paths(raw)`** (new): the path of every declared file, as written, in
  declaration order (the annotations, then each replicate's files). The service uses it to
  refuse a manifest that declares a file outside its snapshot before loading it.
- **`store._write_atomic`** writes through a temporary file of its own (`tempfile.mkstemp` in
  the target folder, removed on failure) instead of the fixed `<path>.tmp`. Two builds of one
  cache key no longer write the same temporary file.
- **`data/n8n` is deleted.** Pulling moves to `sources/n8n.py` (generic parts to
  `sources/http.py`, `sources/redact.py` and `sources/records.py`); building evalcore input and
  exporting its results move to modules that are not written yet (docs/EVAL_CORE.md). Its
  layers leave `test_data_boundary.py`. `data.steps` is the one data module `sources` may
  import (`MAX_TEXT`).
- **Import rules (A1).** `core`, `evalcore` and `data` never import `storage`, `sources` or
  `service` (`test_data_boundary.py`).
- **Tests.** `test/test_data_workflow.py` builds its n8n runs with `sources.n8n`;
  `test/test_data_n8n.py` and `test/test_data_n8n_steps.py` are deleted, their extraction and
  run records covered by the parity tests N1 to N4 (`test/test_sources_n8n.py`).

### DS-24 Separating loading, features and analysis policy (separation spec)

*Spec: Separating loading, features and analysis policy* splits what an adapter did into three
owners: the adapter loads (read, units, count tables), a **feature spec** computes features and
the catalog, and **learned sets** carry what discovery found together with the units it used.
All five phases are implemented. `DATA_VERSION` is 0.2.0.

**Modules.**

- `adapters.base.Adapter` keeps `read`, `units`, `count_tables`, `mechanistic`,
  `param_defaults` and `analysis_defaults`. `unit_contract(adapter)` is
  `builtin:<name>:<version>` or `stored:<data_contract_hash>`.
- `features/` (layer 2): the `FeatureSpec` protocol and registry (`features/base.py`), the
  built-in presets `<adapter>.default` 1.0.0 (`features/presets/`, the code moved out of the
  adapters unchanged), and `EmbeddedFeatureSpec` (`<adapter>.embedded`), which serves the
  features of a `spec_version: 1` stored adapter.
- `assemble.load(manifest) -> LoadedDataset` runs only the adapter. `materialize.build(loaded,
  selection)` (layer 3) runs the stages of spec 5.4 and is the only place a `ReplicatedCounts`
  is constructed (I-6, test T-02). `assemble.build(manifest, selection=None)` stays as the
  wrapper. `provenance`, `check_contract` and their key sets moved to `materialize`
  (`assemble` re-exports them).
- `learned.py` (layer 2): learned sets, content-addressed folders `ls_<16 hex>` under
  `LEARNED_HOME` (default `learned_store/`), the scorers `sequence` and `workflow_strand`, and
  `python -m data.learned import-patterns MANIFEST | list`.
- `explore.py` (layer 3): `unit_table` and `profile`; `qc.load_report` is the QC of a loaded
  dataset. Neither reads per-position counts, the raw read or a feature (I-2).
- `features.py` was renamed `legacy_features.py` (it clashed with the package).

**Behaviour.**

- Params: each built-in adapter's feature params moved to its preset (ribo `stratum_width`,
  `sw_half`, `gc_half`; mpra `nt_window`; workflow `max_levels`). A feature param in
  `[params]` still works and gives the dataset warning `FEATURE_PARAM_IN_PARAMS`; layers are
  `[params]`, `[features.params]`, the request's selection, and an unknown key names its layer.
- The manifest's `[features]` table (`spec`, `version`, `params`, `learned_sets`).
- Provenance: `params` holds loader params only; `features` holds the spec's name, version,
  kind, definition hash, resolved params and learned set ids. The run record gets a top-level
  `features` block with `exclusions` ({set id: {masked, dropped}}).
- The build cache key adds the selection (spec, version, definition hash, params hash, set ids).
  Cached builds store the exclusions; the catalog and roles are re-derived from provenance.
- Analysis defaults are split by owner (7.2); a built-in adapter or feature spec setting the
  other owner's key fails registration. The merged defaults, and so every spec id, are
  unchanged.
- Roles (7.3, 7.4): `FeatureSet.roles`, `BuildResult.roles`; `specs.build(..., roles=None)`
  accepts ad hoc hypotheses and checks baseline roles.
- Workflow runs: the `patterns` annotation is refused (convert with `import-patterns`); step
  discovery writes a learned set (`stepdiscovery.discover(loaded, spec)`, `find(runs,
  versions, spec)`; CLI `python -m data.stepdiscovery MANIFEST`), dropped by `meta:case`.

**Service.** `POST /runs` and the preview take `features`; `Run.features`; `GET
/feature-specs[/{name}]`, `GET /learned-sets[/{id}]`, `POST /datasets/{id}/step-discovery`,
`GET /datasets/{id}/profile`, `GET /datasets/{id}/units`, `POST /datasets/{id}/features/preview`;
`Dataset.unit_fields`; `Dataset.hypotheses` is marked deprecated. A dataset keeps up to 8
builds of other selections (LRU). New error codes `UNKNOWN_FEATURE_SPEC` (404),
`INCOMPATIBLE_FEATURES`, `LEARNED_SET_NOT_FOUND`, `LEARNED_SET_INVALID` (422). Config
`--learned-home` / `$LEARNED_HOME` (default `DATA_ROOT/learned`).

**Deviations from the spec.**

- Learned feature names allow any printable character after a lower-case letter: the spec's
  pattern rejects the workflow pattern names, which hold step names ("step.step: [Tool]").
- `specs.build` takes `roles` as a last, optional argument instead of the third: every caller
  keeps working, and `None` gives the default roles of 7.3.
- The golden corpus lives in `test/golden/` (this repository's tests are in `test/`).
- `POST /datasets/{id}/step-discovery` returns 202 with a `JobRef` (kind `step_discovery`), as
  the spec says; the job's result is `{learned_set: <id>}` (`GET /jobs/{id}`).
- The `workflow_strand` scorer's mismatches (other versions, strands encoded differently)
  raise `IncompatibleFeatures` instead of `ManifestError`.
- `DatasetEntry` keeps the exploration results, not the `LoadedDataset`: the loaded raw data
  can refer to files of the snapshot's work folder, which is removed after registration.
  Builds of other selections materialize the snapshot again on a cache miss.

**Phase 3: discovery on registered datasets.**

- `data/discovery_runs.py` (layer 3) runs a discovery module on a loaded dataset
  (`assemble.load` of its manifest). The run id hashes the manifest fingerprint, the unit
  contract, the module, params, scheme and sequence field; runs live under `DISCOVERY_HOME`
  (default `discovery_store/`, the service: `--discovery-home` / `$DISCOVERY_HOME`, default
  `DATA_ROOT/discovery`). `run.json` records `created_at`, which the reproducibility test
  leaves out.
- A run's selection becomes a learned set (scorer `sequence`, exclusion `MASK`, consumption key
  `unit`); `list_runs(root, dataset_id, fingerprint)` lists the runs of a dataset's data.
- Service: `POST /discovery/runs` (202, a job on the dataset; one job per dataset, else
  409 `JOB_ACTIVE`), `GET /discovery/runs?dataset=`, `GET /discovery/runs/{id}`,
  `POST /discovery/runs/{id}/learned-sets` (201, `LearnedSetInfo`), and `GET /jobs/{id}`
  (`Job`: kind, subject, status, result, problem) for every job. Deleting a dataset with a
  running job is 409 `JOB_ACTIVE`. A worker that hits its wall limit is
  `DISCOVERY_BUDGET_EXCEEDED`.

**Phase 5: v2 adapters and stored feature specs.**

- `adapter.yaml` `spec_version: 2` holds only loading (inputs, units, loader params,
  `default_features: {name, version}`); features and catalog are refused there. New drafts
  are v2. A v1 adapter still loads, its features served by `<name>.embedded`.
- Stored feature specs: a folder with `featurespec.yaml` (and `logic/*.star`) under
  `FEATURESPEC_HOME` (default `featurespec_store/`; the service: `--featurespec-home` /
  `$FEATURESPEC_HOME`, default `DATA_ROOT/featurespecs`). `features/build.py` has
  `FeatureSpecDrafts`, `validate`, `preview` and `publish`; a learned source or an `origin` is
  refused (learned features come from learned sets), and so is a feature param that is also a
  loader param of the adapter.
- `adapters/convert_v2.py` turns a published v1 adapter into a v2 adapter draft and a feature
  spec draft with the same features, catalog and analysis defaults; the fixture manifest loses
  the feature params. Applied discovery becomes a learned set.
- Service: `/feature-spec-drafts…` (create, list, get, rename, delete, files, validate,
  validation, preview, publish), `GET /feature-specs/{name}/versions`,
  `GET /feature-specs/{name}/{version}/export`, `POST /feature-specs/import`,
  `DELETE /feature-specs/{name}/{version}` (409 `CONFLICT` while a dataset or run uses it).
  `AdapterInfo` loses `catalog` and gains `default_features`; `FeatureSpecInfo` gains
  `description` and `published_at`.
- Removed (8.4): discovery on drafts (`build/discover.py`; the endpoints
  `/adapter-drafts/{id}/discovery-data[/from-snapshot]`, `/discover`, `/discovery`,
  `/discovery/runs/{run}[/apply]`; `DraftInfo.discovery_data`), and the `data_stages` /
  `DataStages` aliases of `assemble`. Codes such as `RUN_STALE` stay in the enum: removing a
  value would change the contract of every client.
- Frontend: the Discovery panel moved from the draft editor to the dataset page
  (`screens/DatasetDiscovery.tsx`): its selection makes a learned set. The adapter pages show
  the catalog of the adapter's default features. A v1 draft keeps its read-only discovered
  entries.

**Deviations (phases 3 and 5).**

- The draft discovery endpoints are removed outright instead of first sending a `Deprecation`
  header: they could not work once discovery moved off drafts.
- The frontend has no screens for feature spec drafts yet: the API and the generated client
  have them, but authoring, publishing and importing a feature spec is done over the API.
- Tests of the removed draft discovery that check a v1 draft with applied discovery (its
  validation, conformance and loading) build such a draft with `test/legacy_discovery.py`,
  a test-only copy of the removed apply code.

**Tests.** `test/test_separation.py` (T-01 to T-17, import-patterns),
`test/test_separation_phase5.py` (T-18, T-19, the converter, feature spec drafts),
`test/test_discovery_run.py`, `test/test_discovery_apply.py`, `test/test_discovery_api.py`,
`test/test_service_features.py` (the endpoints; need `TEST_DATABASE_URL`), `test/test_golden.py`
with `test/golden_corpus.py` and `test/test_discovery_calibration.py` (marked slow).

---

## C. Test inputs and test suite

### DS-01 Added tests

- **CO-05:** `counts.stack` fills a unit without rows with zeros.
- **FK-06:** `binary`, `continuous`, `multi_categorical` and `combine_codes`.
- **RB-15:** a pattern plant without variation is zero (DS-05).
- **SP-06:** n\_folds None is read as the number of groups.
- **AS-02:** the second part (DS-03).
- **AS-03:** also checks that a list replaces a tuple default and becomes a tuple.
- **RB-02:** parametrised over the three bad rows; the missing column is a separate test.
- **`test_data_boundary.py`:**
  - no module of `src/core` imports `data`;
  - every data module imports only from lower layers, and from the core only `core.types` and
    `core.rng`. The exceptions are `core.planner` in the pipeline, the core version in export,
    and the inner import of DS-02.

### DS-15 Core change-request tests (see SC-08)

- **CR2-02** is split. The core test uses a neutral fixture with the same block layout, because
  the core must not depend on the data module. The TinyRibo version is
  `test_data_acceptance.py::test_cr2_02_tiny_ribo_bundle_blocks`.
- **CR2-06** names the bundle "pause", because seeds are derived from hypothesis names. It also
  checks the seed-free results for a bundle named "P".

### DS-16 PlantedRibo and LegacyPanel

- **PlantedRibo.**
  - The generator computes Kozak classes itself, by the rule in the spec. Using
    `data.adapters.ribo` would let a bug in the module hide in its own test input.
  - Structure values come from a separate generator, `default_rng([seed, 1])`, so they are
    independent of the counts.
  - The generator takes the `[analysis]` text as an argument.
- **LegacyPanel.** The spec does not say how its counts are drawn. They are:
  - two replicates, rep1 and rep2;
  - `simulate(ft, panel, base_eta(ft), 200, default_rng(1), rep)` from the legacy test module;
  - written with the TinyRibo rules, using every other adapter default.
- **DA-03, dist\_gc.** "the stratum of legacy `perm_structure`" is computed inside that
  function and not returned. The test recomputes it with the function's own formula:
  `position_strata(ft) * 10 + searchsorted(quantile(ft.gc, (0.2, 0.4, 0.6, 0.8)), ft.gc)`.
  `position_strata` itself is imported from the legacy script.
