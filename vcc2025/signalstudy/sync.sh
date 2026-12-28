#!/usr/bin/env bash
# Sync this study and the framework packages it imports to the analysis server.
#
# It sends `src/data` as well as `src/core`, which the recoverability study's own sync.sh does
# not: the discovery subsystem this study is built on lives there. Code only; the 15 GB matrix is
# on the server already and is never sent either way. No commit is made and no repository is
# touched.
set -eu
HOST="${VCC_HOST:-root@46.101.171.53}"
REMOTE="${VCC_REMOTE:-/opt/broker}"
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
# Record what is being sent. The server is not a git checkout - code arrives as a tar - so the
# only machine that can name the code is this one. A commit alone would not do it either: this
# tree is deliberately uncommitted, so the commit is recorded with its dirty flag *and* beside a
# content digest of the package, which is what actually identifies the code that ran.
COMMIT="$(git -C "$REPO" rev-parse HEAD 2>/dev/null || echo unknown)"
if [ -n "$(git -C "$REPO" status --porcelain 2>/dev/null)" ]; then COMMIT="$COMMIT-dirty"; fi
DIGEST="$(find "$HERE" -name '*.py' -not -path '*/__pycache__/*' -print0 \
  | sort -z | xargs -0 cat | sha256sum | cut -c1-16)"
cat > "$HERE/.provenance.json" <<JSON
{
  "git_commit": "$COMMIT",
  "source_digest": "$DIGEST",
  "synced_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "note": "written by sync.sh on the machine the code was sent from; the server holds no git checkout"
}
JSON
ssh -o BatchMode=yes "$HOST" "mkdir -p $REMOTE"
tar -C "$REPO" -czf - \
    --exclude='__pycache__' --exclude='*.pyc' --exclude='.pytest_cache' --exclude='.ruff_cache' \
    --exclude='vcc2025/out' --exclude='vcc2025/data' --exclude='discovery_store' \
    src/core src/evalcore src/data vcc2025 \
  | ssh -o BatchMode=yes "$HOST" "tar -C $REMOTE -xzf -"
echo "synced src/core, src/evalcore, src/data and vcc2025 to $HOST:$REMOTE"
