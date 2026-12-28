"""Phase 0: the data contract and the cell index.

This phase discovers what the dataset contains and writes it down. Nothing in a later phase may
assume a fact about the data that is not recorded in `data_report.json`, and where a fact
contradicts the specification, the specification changes rather than the data.

    discover    what the file holds, the open questions answered, the contract stated
    covariates  the two streaming passes: per-cell depth and quality, per-perturbation profiles
    run         the command line
"""
