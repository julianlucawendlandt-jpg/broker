"""Data-loading interface for the analysis stages (02, 03, 05, 12 and everything built on 03.prepare).

Not implemented: plug in your own loader here and register each dataset in config.DATASETS as
    DATASETS[key] = {"species": <fold-set name, see splits.FOLD_FILES>, "replicates": {"rep1": {...}, ...}}

load_panel(key) must return (records, meta):
    records: list of dicts, one per transcript, all replicates on identical coordinates
        transcript_id  str
        chrom          str        used for chromosome-held-out folds
        seq            str        leader + main start + downstream nt (DNA alphabet)
        msi            int        index of the main start codon in seq
        paired         1-D float  per-nt pairing probability/indicator (len(seq))
        local_dG       1-D float  per-nt local folding energy (len(seq))
        counts         {replicate: 1-D array of footprint counts per nt (len(seq))}
    meta: dict with at least "replicates": list of replicate names
data.legacy_features._fold_tracks(seq, window) computes paired/local_dG with ViennaRNA if you only have sequences.
"""


def load_panel(key):
    raise NotImplementedError("analysis.recoverability.panel.load_panel is a stub; see module docstring")
