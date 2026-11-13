# Data module: spec change log

This log records every change made to *Data module: test specification for TDD* (Nov 13, 2026)
while the data module (`src/data/`) and its tests were built. The core change requests CR-1 and
CR-2 are logged in the core change log, `docs/SPEC_CHANGES.md` (SC-07, SC-08). Their test
amendments are summarised here in DS-15. DS-17 records what the API spec changed in the data
module.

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
  - `test/test_data_boundary.py`: the core/data boundary and the layering.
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
  half-written file under the final name.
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
