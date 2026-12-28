#!/usr/bin/env bash
# The whole chain on the merged dataset: all three released splits, controls counted once.
#
# Phase 1 is deliberately NOT re-run. It took 19.8 hours on the training split alone, and the
# counts tensor does not need it: Phase 1 persisted its scores but not its split assignments, so
# `signalstudy.tensor` regenerates the halves from the same seed path. What the analysis takes
# from Phase 1 is the eligible list and the root seed, and Phase 0 supplies both. The root seed
# is held at Phase 1's own 20251218 so that the 145 original perturbations are split exactly as
# they were before and the two runs can be compared.
set -euo pipefail

DATA=/data/vcc2025
OUT=$DATA/out
SEED=20251218
export PYTHONPATH=/opt/broker/vcc2025:/opt/broker/src
PY=/opt/vccenv/.venv/bin/python
cd /opt/broker/vcc2025

step() { echo; echo "=== $* ==="; date -u +"    %H:%M:%S UTC"; }

step "1/4 merging the three splits"
if [ ! -f "$DATA/merged.h5ad" ]; then
  $PY -m signalstudy.merge \
      --input "$DATA/train.h5ad" \
      --input "$DATA/raw/test.h5ad" \
      --input "$DATA/raw/validation.h5ad" \
      --out "$DATA/merged.h5ad" 2>&1 | grep -vE "rows, .* non-zeros" | tail -20
else
  echo "    reusing $DATA/merged.h5ad"
fi

step "2/4 phase 0 on the merged file"
if [ ! -f "$OUT/phase0_merged/sorted.h5ad" ]; then
  $PY -m phase0_contract.run --input "$DATA/merged.h5ad" \
      --out "$OUT/phase0_merged" --write-sorted 2>&1 | tail -14
else
  echo "    reusing $OUT/phase0_merged"
fi

step "3/4 unit-level signal (also builds the counts tensor)"
$PY -m signalstudy.run \
    --phase0 "$OUT/phase0_merged" \
    --source "$OUT/phase0_merged/sorted.h5ad" --sorted-source \
    --root-seed $SEED \
    --annotations "$DATA/annotations" \
    --out "$OUT/signal_merged" 2>&1 | tail -16

step "4/4 pair-level signal"
$PY -m signalstudy.pairs.run \
    --phase0 "$OUT/phase0_merged" \
    --tensor "$OUT/signal_merged/counts_tensor.npz" \
    --annotations "$DATA/annotations" \
    --gencode "$DATA/annotations/gencode.v50.annotation.gtf.gz" \
    --source "$OUT/phase0_merged/sorted.h5ad" \
    --null-top 1500 --null-draws 50 --block-seeds 240 --block-limit 60 \
    --out "$OUT/pairs_merged" 2>&1 | grep -vE "control cells|permuted [0-9]|scored [0-9]+/" | tail -14

step "done"
