#!/usr/bin/env bash
# Resolve sources.tsv (the pinned hourly LoadCell selection) with anonymous S3
# ListObjectsV2 pages and small HTTP range reads only (about 120 KB per
# screened file). Not part of the download/build path; kept to document how
# sources.tsv was produced (run 2026-12-23). See scripts/discover.py for the
# selection rule.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 "$RECIPE_DIR/scripts/discover.py" "${1:-$RECIPE_DIR/sources.tsv}"
