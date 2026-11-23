"""Test inputs of the data module: TinyRibo, PlantedRibo and LegacyPanel.

Written by test code with plain file I/O and NumPy, never by the module under test.
"""
from __future__ import annotations

import os
from collections.abc import Sequence

import numpy as np

# --- TinyRibo ----------------------------------------------------------------------------------

TINY_MANIFEST = """\
[dataset]
id = "tiny_ribo"
adapter = "ribo"

[params]
min_leader = 4
pos_max = 5
stratum_width = 2
exclude_groups = ["chrM"]
structure = "file"

[annotation]
table = "annotation.tsv"
sequences = "transcripts.fa"
structure = "structure.tsv"

[[replicates]]
id = "R1"
kind = "INDEPENDENT"
files = [{ path = "r1.tsv" }]

[[replicates]]
id = "R2"
kind = "INDEPENDENT"
files = [{ path = "r2_lane1.tsv" }, { path = "r2_lane2.tsv" }]

[analysis]
hypotheses = ["AUG", "SW"]
n_perm = 3
n_sim = 2
n_boot = 5
bin_widths = [1]
depth_fractions = [1.0]
min_total = 1
"""

TINY_ANNOTATION = [("t1", "chr1", 9), ("t2", "chr2", 6), ("t3", "chr1", 1), ("t4", "chrM", 5),
                   ("t5", "chr2", 3), ("t6", "chr3", 4)]
TINY_SEQUENCES = {"t1": "GCCATGTAAATGGAT", "t2": "cugaccaugg", "t3": "CATGAA",
                  "t4": "GGGGGATGA", "t5": "CCCCCCTTT", "t6": "AAAAATGC"}
TINY_COUNTS = {
    "r1.tsv": [("t1", 3, 2), ("t1", 9, 4), ("t1", 13, 5), ("t2", 0, 1), ("t2", 6, 3),
               ("t3", 1, 7)],
    "r2_lane1.tsv": [("t1", 8, 1), ("t1", 9, 2), ("tX", 0, 9)],
    "r2_lane2.tsv": [("t1", 9, 1), ("t2", 6, 2), ("t2", 7, 2)],
}

# The expected-build table of the spec.
EXPECTED = {
    "t1": {"group": "chr1", "length": 12, "anchor": 9,
           "R1": [0, 0, 0, 2, 0, 0, 0, 0, 0, 4, 0, 0],
           "R2": [0, 0, 0, 0, 0, 0, 0, 0, 1, 3, 0, 0],
           "dist_aug": [7, 7, 7, 7, 7, 6, 5, 4, 3, 2, 1, 0],
           "dist_5p": [0, 1, 2, 3, 4, 5, 5, 5, 5, 5, 5, 5],
           "nt1": [2, 1, 1, 0, 3, 2, 3, 0, 0, 0, 3, 2],
           "start": [-1, 0, 0, 0, 0, 0, -1, 0, 0, 0, 0, 0],
           "m3": [-1, 2, 2, 2, 2, 2, -1, 3, 3, 3, 3, 3],
           "p4": [-1, 3, 3, 3, 3, 3, -1, 2, 2, 2, 2, 2],
           "kozak": [-1, 1, 1, 1, 1, 1, -1, 1, 1, 1, 1, 1],
           "nuaug": [0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1],
           "in_uorf": [0, 0, 0, 0, 0, 0, 1, 1, 1, 0, 0, 0],
           "dist": [22000, 22000, 22001, 22001, 22002, 22002, 21002, 21002, 20002, 20002,
                    19002, 19002],
           "gc": 0.4},
    "t2": {"group": "chr2", "length": 9, "anchor": 6,
           "R1": [1, 0, 0, 0, 0, 0, 3, 0, 0],
           "R2": [0, 0, 0, 0, 0, 0, 2, 2, 0],
           "dist_aug": [7, 7, 6, 5, 4, 3, 2, 1, 0],
           "dist_5p": [0, 1, 2, 3, 4, 5, 5, 5, 5],
           "nt1": [1, 3, 2, 0, 1, 1, 0, 3, 2],
           "start": [2, 2, 2, -1, 0, 0, 0, 0, 0],
           "m3": [-1, -1, -1, -1, 0, 0, 0, 0, 0],
           "p4": [-1, -1, -1, -1, 2, 2, 2, 2, 2],
           "kozak": [-1, -1, -1, -1, 0, 0, 0, 0, 0],
           "nuaug": [0] * 9,
           "in_uorf": [0] * 9,
           "dist": [22000, 22000, 22001, 21001, 21002, 20002, 20002, 19002, 19002],
           "gc": 0.6},
}
EXPECTED_DROPS = [("t3", "SHORT_LEADER"), ("t4", "EXCLUDED_GROUP"), ("t5", "BAD_START"),
                  ("t6", "NO_READS")]
# (replicate, total, assigned, out_of_window, unknown_unit, dropped_unit, median, mean)
EXPECTED_READS = [("R1", 22, 10, 5, 0, 7, 5.0, 5.0), ("R2", 17, 8, 0, 9, 0, 4.0, 4.0)]


def _write(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def _tsv(path: str, header: Sequence[str], rows: Sequence[Sequence]) -> None:
    _write(path, "\n".join(["\t".join(header)] + ["\t".join(str(x) for x in r) for r in rows])
           + "\n")


def tiny_ribo(folder: str, manifest: str = TINY_MANIFEST) -> str:
    """Write TinyRibo into `folder`; return the manifest path."""
    os.makedirs(folder, exist_ok=True)
    _tsv(os.path.join(folder, "annotation.tsv"), ("transcript_id", "chrom", "main_start"),
         TINY_ANNOTATION)
    _write(os.path.join(folder, "transcripts.fa"),
           "".join(f">{t} test transcript\n{s}\n" for t, s in TINY_SEQUENCES.items()))
    _tsv(os.path.join(folder, "structure.tsv"),
         ("transcript_id", "position", "paired", "local_dG"),
         [(t, i, int(c.upper() in "GC"), -i)
          for t, s in TINY_SEQUENCES.items() for i, c in enumerate(s)])
    for name, rows in TINY_COUNTS.items():
        _tsv(os.path.join(folder, name), ("transcript_id", "position", "count"), rows)
    path = os.path.join(folder, "manifest.toml")
    _write(path, manifest)
    return path


# --- PlantedRibo (DA-04) -----------------------------------------------------------------------

def _kozak_class(seq: str, msi: int, L: int) -> np.ndarray:
    """Kozak class per position: ATGs at s <= msi mark s-2..s+2 with 2 - ([x(s-3) in AG] +
    [x(s+3) = G]), later ATGs overwriting earlier ones; -1 elsewhere."""
    out = np.full(L, -1)
    for s in range(0, min(msi + 1, len(seq) - 2)):
        if seq[s:s + 3] != "ATG" or s < 3 or s + 3 >= len(seq):
            continue
        out[max(0, s - 2):min(L, s + 3)] = 2 - ((seq[s - 3] in "AG") + (seq[s + 3] == "G"))
    return out


def planted_ribo(folder: str, U: int = 400, depth: int = 200, seed: int = 0,
                 analysis: str = "") -> str:
    """A TinyRibo-style folder with a planted Kozak effect (+1.5 at class 0, -1.0 at class 2)
    and structure drawn independently of the counts; return the manifest path."""
    os.makedirs(folder, exist_ok=True)
    gen = np.random.default_rng(seed)
    struct_gen = np.random.default_rng([seed, 1])
    annotation, fasta, structure, counts = [], [], [], {"R1": [], "R2": []}
    for k in range(U):
        tid, m = f"t{k:04d}", int(gen.integers(60, 160))
        s = "".join(gen.choice(list("ACGT"), size=m))
        for _ in range(int(gen.integers(0, 3))):
            p = int(gen.integers(5, m - 10))
            s = s[:p] + "ATG" + s[p + 3:]
        seq = s + "ATG" + "".join(gen.choice(list("ACGT"), size=30))
        L = m + 3
        i = np.arange(L)
        koz = _kozak_class(seq, m, L)
        eta = (-0.01 * np.clip(m - i, 0, 300) + 2.0 * (np.abs(m - i) <= 2)
               + np.where(koz == 0, 1.5, 0.0) + np.where(koz == 2, -1.0, 0.0))
        p = np.exp(eta - eta.max())
        p /= p.sum()
        for rep in ("R1", "R2"):
            y = gen.multinomial(depth, p)
            counts[rep] += [(tid, j, int(c)) for j, c in enumerate(y) if c]
        annotation.append((tid, f"c{k % 5}", m))
        fasta.append(f">{tid}\n{seq}\n")
        paired = (struct_gen.random(len(seq)) < 0.4).astype(int)
        dg = struct_gen.normal(-8, 3, size=len(seq))
        structure += [(tid, j, paired[j], repr(float(dg[j]))) for j in range(len(seq))]
    _tsv(os.path.join(folder, "annotation.tsv"), ("transcript_id", "chrom", "main_start"),
         annotation)
    _write(os.path.join(folder, "transcripts.fa"), "".join(fasta))
    _tsv(os.path.join(folder, "structure.tsv"),
         ("transcript_id", "position", "paired", "local_dG"), structure)
    for rep, rows in counts.items():
        _tsv(os.path.join(folder, f"{rep.lower()}.tsv"), ("transcript_id", "position", "count"),
             rows)
    path = os.path.join(folder, "manifest.toml")
    _write(path, f"""\
[dataset]
id = "planted_ribo"
adapter = "ribo"

[params]
structure = "file"

[annotation]
table = "annotation.tsv"
sequences = "transcripts.fa"
structure = "structure.tsv"

[[replicates]]
id = "R1"
kind = "INDEPENDENT"
files = [{{ path = "r1.tsv" }}]

[[replicates]]
id = "R2"
kind = "INDEPENDENT"
files = [{{ path = "r2.tsv" }}]

[analysis]
{analysis}
""")
    return path


# --- LegacyPanel (DA-03) -----------------------------------------------------------------------

def legacy_panel(folder: str, panel: list, replicates: Sequence[str]) -> str:
    """Write a legacy panel (records with transcript_id, chrom, seq, msi, paired, local_dG and
    counts per replicate) as a Ribo-seq folder with structure "file"; return the manifest
    path. Defaults otherwise (min_leader 20, pos_max 300, stratum_width 10)."""
    os.makedirs(folder, exist_ok=True)
    _tsv(os.path.join(folder, "annotation.tsv"), ("transcript_id", "chrom", "main_start"),
         [(t["transcript_id"], t["chrom"], t["msi"]) for t in panel])
    _write(os.path.join(folder, "transcripts.fa"),
           "".join(f">{t['transcript_id']}\n{t['seq']}\n" for t in panel))
    _tsv(os.path.join(folder, "structure.tsv"),
         ("transcript_id", "position", "paired", "local_dG"),
         [(t["transcript_id"], j, repr(float(t["paired"][j])), repr(float(t["local_dG"][j])))
          for t in panel for j in range(len(t["seq"]))])
    blocks = []
    for rep in replicates:
        _tsv(os.path.join(folder, f"{rep}.tsv"), ("transcript_id", "position", "count"),
             [(t["transcript_id"], j, int(c)) for t in panel
              for j, c in enumerate(t["counts"][rep]) if c])
        blocks.append(f'[[replicates]]\nid = "{rep}"\nkind = "INDEPENDENT"\n'
                      f'files = [{{ path = "{rep}.tsv" }}]\n')
    path = os.path.join(folder, "manifest.toml")
    _write(path, '[dataset]\nid = "legacy_panel"\nadapter = "ribo"\n\n[params]\n'
           'structure = "file"\n\n[annotation]\ntable = "annotation.tsv"\n'
           'sequences = "transcripts.fa"\nstructure = "structure.tsv"\n\n' + "\n".join(blocks))
    return path


# --- A plan file (experiment planning v1, DP-04, DP-08) ----------------------------------------

PLAN_FILE = """\
[plan]
id = "sortseq_pilot"
preset = "placeholder"

[scenario]
n_units = 400
n_bins = 4
n_replicates = 3
reads_per_library = 4e5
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
"""
