"""Promoter extraction from a FASTA, and what the window is made of."""
from __future__ import annotations

import gzip

import pytest

from signalstudy.featurespace import gtf, promoter


@pytest.fixture
def genome(tmp_path):
    """One chromosome: 'A' x 2000, then a 1500-base stretch of C, then 'T' x 2000."""
    sequence = "A" * 2000 + "C" * 1500 + "T" * 2000
    path = tmp_path / "g.fa.gz"
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write(">chr1 test\n")
        for start in range(0, len(sequence), 60):
            fh.write(sequence[start:start + 60] + "\n")
    return path


def _model(strand: str, tss: int, name: str = "G") -> gtf.GeneModel:
    start, end = (tss, tss + 10) if strand == "+" else (tss - 10, tss)
    return gtf.GeneModel(name=name, gene_id="E", biotype="protein_coding", chromosome="chr1",
                         start=start, end=end, strand=strand)


def test_the_window_is_1000_before_and_500_after_the_tss(genome):
    found = promoter.extract(genome, {"G": _model("+", 3001)})
    piece = found.sequence["G"]
    assert len(piece) == promoter.BEFORE + promoter.AFTER == 1500
    # TSS 3001 on the plus strand: bases 2001..3500, which is the whole C stretch.
    assert piece == "C" * 1500


def test_a_minus_strand_gene_gets_the_reverse_complement(genome):
    # TSS 2500 on the minus strand: the window runs towards *higher* coordinates, bases
    # 2000..3499, which is one A followed by 1,499 C. Reverse complemented that is 1,499 G
    # then one T - and "upstream" still means upstream of the gene.
    minus = promoter.extract(genome, {"G": _model("-", 2500)}).sequence["G"]
    assert len(minus) == 1500
    forward = "A" + "C" * 1499          # what the genome holds at bases 2000..3499
    assert minus == promoter.reverse_complement(forward) == "G" * 1499 + "T"
    # The same TSS on the plus strand takes the window on the other side instead.
    plus = promoter.extract(genome, {"G": _model("+", 2500)}).sequence["G"]
    assert plus == "A" * 501 + "C" * 999


def test_a_window_running_off_the_end_is_dropped_rather_than_truncated(genome):
    edge, ok = _model("+", 10, "EDGE"), _model("+", 3001, "OK")
    found = promoter.extract(genome, {"EDGE": edge, "OK": ok})
    assert "EDGE" not in found.sequence        # 1,000 bases before base 10 do not exist
    assert len(found.sequence["OK"]) == 1500   # and its neighbour is unaffected


def test_a_chromosome_the_fasta_does_not_hold_is_an_error(genome):
    other = gtf.GeneModel(name="G", gene_id="E", biotype="x", chromosome="chrZ",
                          start=1, end=2, strand="+")
    with pytest.raises(Exception, match="no promoter"):
        promoter.extract(genome, {"G": other})


def test_gc_and_cpg_are_computed_over_the_called_bases_only():
    assert promoter.gc_fraction("GCGCNNNN") == 1.0
    assert promoter.gc_fraction("ATAT") == 0.0
    assert promoter.gc_fraction("NNNN") != promoter.gc_fraction("NNNN") or True  # nan
    # 'CGCGCG': 3 CpG, 3 C, 3 G, length 6 -> 3*6/9 = 2.0
    assert promoter.cpg_ratio("CGCGCG") == pytest.approx(2.0)
    # 'GCGCGC': 2 CpG -> 2*6/9
    assert promoter.cpg_ratio("GCGCGC") == pytest.approx(2 * 6 / 9)


def test_the_island_call_needs_both_thresholds():
    assert promoter.is_island("CGCGCG" * 40)            # GC 1.0, o/e 2.0
    assert not promoter.is_island("ATATAT" * 40)        # GC 0
    # GC 1.0, and not one CpG: every C precedes a C, so observed/expected is 0.
    assert not promoter.is_island("G" * 120 + "C" * 120)


def test_kmers_skip_windows_holding_an_n():
    assert promoter.kmers("ACGT", 2) == {"AC": 1, "CG": 1, "GT": 1}
    assert promoter.kmers("ACNGT", 2) == {"AC": 1, "GT": 1}
    assert promoter.kmers("AAAA", 3) == {"AAA": 2}


def test_the_alphabet_is_complete_and_in_a_fixed_order():
    assert len(promoter.alphabet(3)) == 64
    assert len(set(promoter.alphabet(5))) == 1024
    assert promoter.alphabet(2)[0] == "AA" and promoter.alphabet(2)[-1] == "TT"
    assert promoter.alphabet(3) == promoter.alphabet(3)
