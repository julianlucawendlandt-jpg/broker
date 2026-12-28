#!/usr/bin/env bash
# Sync this analysis and the framework core it imports to the analysis server.
# Code only: the data lives on the server already and is never sent back and forth.
set -eu
HOST="${VCC_HOST:-root@157.230.100.241}"
REMOTE="${VCC_REMOTE:-/opt/broker}"
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
ssh -o BatchMode=yes "$HOST" "mkdir -p $REMOTE"
tar -C "$REPO" -czf - \
    --exclude='__pycache__' --exclude='*.pyc' --exclude='.pytest_cache' --exclude='.ruff_cache' \
    --exclude='vcc2025/out' --exclude='vcc2025/data' \
    src/core src/evalcore vcc2025 \
  | ssh -o BatchMode=yes "$HOST" "tar -C $REMOTE -xzf -"
echo "synced src/core, src/evalcore and vcc2025 to $HOST:$REMOTE"
