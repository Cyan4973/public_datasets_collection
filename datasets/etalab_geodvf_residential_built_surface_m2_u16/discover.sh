#!/usr/bin/env bash
# Documents how sources.tsv was resolved (run on 2026-12-22; not part of the
# download/build path; download.sh re-checks the listings against it).
# For each year 2021-2025 of the pinned geo-DVF delivery 2025-12 (the DGFiP
# April 2026 release, data through 2025-12-31), the per-département files are
# discovered from the files.data.gouv.fr HTML directory listing (name + size),
# and the MD5 of every object is taken from the anonymous ListObjects of the
# public OVH S3 bucket that files.data.gouv.fr redirects to (ETag = MD5; none
# of the objects is multipart).  The département set is never hardcoded: DVF
# covers neither Alsace-Moselle (57/67/68) nor Mayotte (976).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
for y in 2021 2022 2023 2024 2025; do
  curl -sfL --max-time 120 -o "$TMP/list_$y.html" \
    "https://files.data.gouv.fr/geo-dvf/2025-12/csv/$y/departements/"
  curl -sfL --max-time 120 -o "$TMP/s3_$y.xml" \
    "https://geo-dvf.s3.sbg.io.cloud.ovh.net/?prefix=2025-12/csv/$y/departements/&max-keys=1000"
done
python3 -I "$RECIPE_DIR/scripts/geodvf.py" discover --listing-dir "$TMP" --out "$RECIPE_DIR/sources.tsv"
