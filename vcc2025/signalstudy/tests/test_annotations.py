"""The external annotation layer: resolution, symbol canonicalisation, and the four loaders.

Every fixture here is written to disk in the format the real source uses, because the formats are
the part that can be wrong: a loader that silently finds nothing would make its attribute read as
"tested, no signal" when it was never joined at all.
"""
from __future__ import annotations

import pytest

from signalstudy import attributes as pre
from signalstudy.annotations import (
    Annotations,
    SymbolMap,
    complex_counts,
    max_paralog_identity,
    out_degree,
    resolve,
    transcription_factors,
)
from signalstudy.errors import SignalError
from signalstudy.inputs import _check_lengths
from vcclib.errors import DataContractError


@pytest.fixture
def root(tmp_path):
    for sub in ("biomart", "tf", "corum", "trrust", "genesets"):
        (tmp_path / sub).mkdir()
    (tmp_path / "biomart/ensembl116_gene_id_symbol.tsv").write_text(
        "ensembl_gene_id\texternal_gene_name\thgnc_id\thgnc_symbol\tgene_biotype\tchromosome_name\n"
        "ENSG1\tTAFAZZIN\tHGNC:1\tTAFAZZIN\tprotein_coding\tX\n"
        "ENSG2\tSOX2\tHGNC:2\tSOX2\tprotein_coding\t3\n"
        "ENSG3\tPOU5F1\tHGNC:3\tPOU5F1\tprotein_coding\t6\n"
        "ENSG4\tYARS1\tHGNC:4\tYARS1\tprotein_coding\t1\n", encoding="utf-8")
    (tmp_path / "biomart/ensembl116_gene_synonyms.tsv").write_text(
        "ensembl_gene_id\texternal_synonym\nENSG1\tTAZ\nENSG4\tYARS\n", encoding="utf-8")
    (tmp_path / "tf/DatabaseExtract_v_1.01.csv").write_text(
        ",Ensembl ID,HGNC symbol,DBD,Is TF?\n"
        "0,ENSG2,SOX2,HMG,Yes\n1,ENSG3,POU5F1,POU,Yes\n2,ENSG4,YARS1,None,No\n", encoding="utf-8")
    (tmp_path / "corum/humanComplexes_clean.tsv").write_text(
        "complex_id\tcomplex_name\tsubunits_uniprot_id\tsubunits_gene_name\n"
        "1\tcore pluripotency\tP1;P2\tSOX2;POU5F1\n"
        "2\tsecond complex\tP2\tPOU5F1\n", encoding="utf-8")
    (tmp_path / "trrust/trrust_rawdata.human.tsv").write_text(
        "SOX2\tYARS1\tActivation\t111\nSOX2\tTAFAZZIN\tRepression\t222\n"
        "SOX2\tYARS1\tUnknown\t333\nPOU5F1\tSOX2\tActivation\t444\n", encoding="utf-8")
    (tmp_path / "biomart/ensembl116_paralogs.tsv").write_text(
        "ensembl_gene_id\texternal_gene_name\thsapiens_paralog_ensembl_gene\t"
        "hsapiens_paralog_associated_gene_name\thsapiens_paralog_perc_id\n"
        "ENSG2\tSOX2\tENSG9\tSOX3\t71.5\nENSG2\tSOX2\tENSG8\tSOX1\t44.0\n"
        "ENSG4\tYARS1\tENSG7\tYARS2\t30.25\n", encoding="utf-8")
    (tmp_path / "genesets/lib.gmt").write_text("SET\tx\tSOX2\tPOU5F1\n", encoding="utf-8")
    return tmp_path


def test_every_source_resolves_to_exactly_one_file(root):
    found = resolve(root)
    assert set(found) == {"symbols", "synonyms", "tf_census", "corum", "paralogs", "trrust",
                          "gene_sets"}
    assert found["paralogs"].name == "ensembl116_paralogs.tsv"


def test_two_matches_are_refused_rather_than_guessed(root):
    (root / "trrust/trrust_other.tsv").write_text("A\tB\tX\t1\n", encoding="utf-8")
    with pytest.raises(SignalError, match="2 files match"):
        resolve(root)


def test_a_missing_source_is_absent_unless_required(root):
    (root / "corum/humanComplexes_clean.tsv").unlink()
    assert "corum" not in resolve(root)
    with pytest.raises(SignalError, match="corum"):
        resolve(root, required=["corum"])


def test_a_retired_symbol_is_recovered_through_the_synonym_table(root):
    found = resolve(root)
    names = SymbolMap.load(found["symbols"], found["synonyms"])
    assert names.of("TAZ") == "TAFAZZIN"          # the one unit symbol Ensembl 116 retired
    assert names.of("YARS") == "YARS1"
    assert names.of("SOX2") == "SOX2"
    assert names.of("NOT_A_GENE") == "NOT_A_GENE"


def test_a_synonym_never_renames_a_current_symbol(root):
    """A synonym that collides with another gene's current name must lose to it, or an alias
    would silently move annotation from one gene to another."""
    (root / "biomart/ensembl116_gene_synonyms.tsv").write_text(
        "ensembl_gene_id\texternal_synonym\nENSG1\tSOX2\n", encoding="utf-8")
    found = resolve(root)
    names = SymbolMap.load(found["symbols"], found["synonyms"])
    assert names.of("SOX2") == "SOX2"


def test_the_four_loaders_read_their_formats(root):
    found = resolve(root)
    names = SymbolMap.load(found["symbols"], found["synonyms"])
    assert transcription_factors(found["tf_census"], names) == {"SOX2", "POU5F1"}
    assert complex_counts(found["corum"], names) == {"SOX2": 1, "POU5F1": 2}
    assert max_paralog_identity(found["paralogs"], names) == {"SOX2": 71.5, "YARS1": 30.25}
    assert out_degree(found["trrust"], names) == {"SOX2": 2, "POU5F1": 1}


def test_out_degree_counts_targets_not_publications(root):
    """TRRUST records one pair once per paper; counting rows would measure how well studied a
    regulator is rather than how many genes it regulates."""
    found = resolve(root)
    names = SymbolMap.load(found["symbols"], found["synonyms"])
    assert out_degree(found["trrust"], names)["SOX2"] == 2      # three rows, two targets


def test_a_wrong_file_is_refused_rather_than_read_as_empty(root):
    found = resolve(root)
    (root / "tf/DatabaseExtract_v_1.01.csv").write_text(",Ensembl ID,HGNC symbol,Is TF?\n"
                                                        "0,ENSG2,SOX2,No\n", encoding="utf-8")
    with pytest.raises(SignalError, match="Is TF"):
        transcription_factors(found["tf_census"], SymbolMap.empty())


def test_values_are_one_per_unit_with_absence_as_a_value(root):
    found = resolve(root)
    names = SymbolMap.load(found["symbols"], found["synonyms"])
    keys = ["SOX2", "POU5F1", "TAZ", "NOT_A_GENE"]
    built = Annotations.build(keys, found, names)
    assert built.values["transcription_factor"] == [1.0, 1.0, 0.0, 0.0]
    assert built.values["protein_complex"] == [1.0, 2.0, 0.0, 0.0]
    assert built.values["paralog_presence"] == [71.5, 0.0, 0.0, 0.0]
    assert built.values["regulatory_out_degree"] == [2.0, 1.0, 0.0, 0.0]
    assert all(len(c) == len(keys) for c in built.values.values())


def test_take_restricts_every_column_together(root):
    found = resolve(root)
    names = SymbolMap.load(found["symbols"], found["synonyms"])
    built = Annotations.build(["SOX2", "POU5F1", "TAZ", "NOT_A_GENE"], found, names)
    kept = built.take([0, 2])
    assert kept.values["transcription_factor"] == [1.0, 0.0]
    assert kept.values["paralog_presence"] == [71.5, 0.0]
    assert kept.sources == built.sources


def test_only_attributes_with_a_source_are_declared(root):
    (root / "corum/humanComplexes_clean.tsv").unlink()
    found = resolve(root)
    built = Annotations.build(["SOX2"], found, SymbolMap.load(found["symbols"]))
    declared = [a.name for a in pre.annotated("perturbations", list(built.values))]
    assert "transcription_factor" in declared
    assert "protein_complex" not in declared


def test_a_column_of_the_wrong_length_is_refused():
    with pytest.raises(DataContractError, match="holds 1 values, not one per unit"):
        _check_lengths({"a": [1.0, 2.0], "b": [1.0]}, 2)
    _check_lengths({"a": [1.0, 2.0], "b": [3.0, 4.0]}, 2)
