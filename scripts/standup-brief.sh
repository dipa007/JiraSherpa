#!/usr/bin/env bash
# Example Cron entry (Mon-Fri at 09:00):
# 0 9 * * 1-5 /opt/jira-sherpa/scripts/standup-brief.sh PROJ

set -euo pipefail

PROJECT_KEY="${1:-PROJ}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(dirname "$SCRIPT_DIR")"
LOG_DIR="${REPO_DIR}/logs"
mkdir -p "$LOG_DIR"

cd "$REPO_DIR"

# Scheduled workflows must remain strictly read-only (FR-025 / PR-14)
export WRITE_MODE_ENABLED=false

OUT_FILE="${LOG_DIR}/standup_${PROJECT_KEY}_$(date +%Y-%m-%d).json"
if uv run jsherpa standup-brief --project "$PROJECT_KEY" --format json --mock > "$OUT_FILE"; then
  echo "[$(date -u +%FT%TZ)] standup-brief succeeded -> $OUT_FILE"
else
  EXIT_CODE=$?
  echo "[$(date -u +%FT%TZ)] standup-brief failed with exit code $EXIT_CODE" >&2
  exit "$EXIT_CODE"
fi