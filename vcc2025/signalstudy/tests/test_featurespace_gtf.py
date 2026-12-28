"""Gene models, structure and neighbourhood, from a GTF written for the test."""
from __future__ import annotations

import gzip

import pytest

from signalstudy.featurespace import gtf


def _line(chrom: str, kind: str, start: int, end: int, strand: str, blob: str) -> str:
    return f"{chrom}\tTEST\t{kind}\t{start}\t{end}\t.\t{strand}\t.\t{blob}\n"


@pytest.fixture
def written(tmp_path):
    """Two genes on chr1 and one on chr2; AAA has a canonical transcript with two exons."""
    rows = [
        _line("chr1", "gene", 1000, 5000, "+",
              'gene_id "ENSG1"; gene_type "protein_coding"; gene_name "AAA";'),
        _line("chr1", "transcript", 1000, 5000, "+",
              'gene_id "ENSG1"; transcript_id "T1"; tag "Ensembl_canonical"; hgnc_id "HGNC:1";'),
        _line("chr1", "exon", 1000, 1099, "+", 'gene_id "ENSG1"; transcript_id "T1";'),
        _line("chr1", "exon", 4901, 5000, "+", 'gene_id "ENSG1"; transcript_id "T1";'),
        _line("chr1", "CDS", 1050, 1099, "+", 'gene_id "ENSG1"; transcript_id "T1";'),
        _line("chr1", "five_prime_UTR", 1000, 1049, "+", 'gene_id "ENSG1"; transcript_id "T1";'),
        _line("chr1", "three_prime_UTR", 4901, 5000, "+",
              'gene_id "ENSG1"; transcript_id "T1";'),
        # a second transcript, not canonical: counted, but its exons are not
        _line("chr1", "transcript", 1000, 3000, "+", 'gene_id "ENSG1"; transcript_id "T2";'),
        _line("chr1", "exon", 1000, 3000, "+", 'gene_id "ENSG1"; transcript_id "T2";'),
        _line("chr1", "gene", 200_000, 201_000, "-",
              'gene_id "ENSG2"; gene_type "lncRNA"; gene_name "BBB";'),
        _line("chr2", "gene", 150_000_000, 150_001_000, "+",
              'gene_id "ENSG3"; gene_type "protein_coding"; gene_name "CCC";'),
    ]
    path = tmp_path / "test.gtf.gz"
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.writelines(rows)
    return path


def test_structure_comes_from_the_canonical_transcript_only(written):
    models = gtf.read(written)
    aaa = models["AAA"]
    assert aaa.n_transcripts == 2
    assert aaa.n_exons == 2                      # T2's single exon is not counted
    assert aaa.transcript_length == 200
    assert (aaa.cds_length, aaa.utr5_length, aaa.utr3_length) == (50, 50, 100)
    assert aaa.hgnc_id == "HGNC:1"
    assert aaa.length == 4001


def test_the_tss_follows_the_strand(written):
    models = gtf.read(written)
    assert models["AAA"].tss == 1000             # plus strand: the start
    assert models["BBB"].tss == 201_000          # minus strand: the end


def test_the_arm_is_called_against_the_centromere(written):
    models = gtf.read(written)
    assert models["AAA"].arm == "chr1p"
    assert models["CCC"].arm == "chr2q"          # past chr2's centromere at 93.9 Mb


def test_upstream_and_downstream_are_taken_in_the_gene_s_own_orientation(written):
    models = gtf.read(written)
    near = gtf.neighbourhood(models)
    # AAA is on the plus strand, so its downstream neighbour is the one at a higher coordinate.
    assert near.downstream["AAA"] == "BBB"
    assert near.downstream_distance["AAA"] == 200_000
    assert near.upstream_distance["AAA"] == float("inf")
    # BBB is on the minus strand, so the gene at the *lower* coordinate is downstream of it.
    assert near.downstream["BBB"] == "AAA"
    assert near.upstream_distance["BBB"] == float("inf")


def test_density_counts_the_window_without_the_gene_itself(written):
    models = gtf.read(written)
    near = gtf.neighbourhood(models, window=1_000_000)
    assert near.density["AAA"] == 1              # BBB only
    assert near.density["CCC"] == 0              # alone on chr2


def test_an_empty_file_is_an_error_rather_than_an_empty_table(tmp_path):
    path = tmp_path / "empty.gtf.gz"
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write("# nothing\n")
    with pytest.raises(Exception, match="no gene records"):
        gtf.read(path)
