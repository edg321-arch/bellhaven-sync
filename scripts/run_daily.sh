#!/usr/bin/env bash
# Daily entry point for cron. Safe to run as often as you like:
#  - it never writes to the CRM (only the review app does, on approval)
#  - decided proposals are never re-proposed (see bellhaven/store.py)
#  - a lock directory stops two runs overlapping
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p state
LOCK=state/.pipeline.lock
if ! mkdir "$LOCK" 2>/dev/null; then
  echo "$(date -u +%FT%TZ) another run is in progress, skipping" >> state/pipeline.log
  exit 0
fi
trap 'rmdir "$LOCK"' EXIT
{
  echo "=== $(date -u +%FT%TZ) pipeline start"
  .venv/bin/python -m bellhaven.pipeline
  echo "=== $(date -u +%FT%TZ) pipeline done"
} >> state/pipeline.log 2>&1
