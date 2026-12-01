#!/usr/bin/env bash
# Fetch the 1,575 pinned Fluent Emoji 3D render PNGs (commit 1ffb34c7) plus the
# MIT LICENSE at the same commit from raw.githubusercontent.com, then validate
# every file against its pinned git blob SHA-1 and a strict PNG/IHDR check.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="github_fluentui_emoji_3d_render_rgba_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
PNG_DIR="$DOWNLOAD_DIR/png"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
SOURCES_SHA256="5aefaa4b51212ae105beae3a6f5e593f0637b1c2a11522c43cdf98780ba109dc"
COMMIT="1ffb34c752ecf5d402f04cfb4b392c77f57c54bc"
BASE="https://raw.githubusercontent.com/microsoft/fluentui-emoji/$COMMIT"
TOOL="$RECIPE_DIR/scripts/fluent_png.py"

mkdir -p "$PNG_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

actual_sha="$(sha256sum "$SOURCES" | awk '{print $1}')"
[[ "$actual_sha" == "$SOURCES_SHA256" ]] || { echo "sources.tsv sha256 $actual_sha != pinned $SOURCES_SHA256" >&2; exit 1; }
# excluded.tsv documents 19 candidates that are hash-valid but not 256x256 colour-type-6 PNGs
# (17 palette, 2 at 256x264). They are never fetched; the pinned set must stay disjoint from them.
EXCLUDED="$RECIPE_DIR/excluded.tsv"
EXCLUDED_SHA256="4cce635e0184fd63814a9bf24065901fab1993d7d833b85ef75171e83f85930a"
[[ "$(sha256sum "$EXCLUDED" | awk '{print $1}')" == "$EXCLUDED_SHA256" ]] || { echo "excluded.tsv sha256 mismatch" >&2; exit 1; }
overlap="$(comm -12 <(tail -n +2 "$SOURCES" | cut -f1 | sort) <(tail -n +2 "$EXCLUDED" | cut -f1 | sort) | wc -l)"
[[ "$overlap" == "0" ]] || { echo "sources.tsv and excluded.tsv overlap in $overlap blobs" >&2; exit 1; }
echo "inventory=ok pinned=$(($(wc -l < "$SOURCES") - 1)) excluded=$(($(wc -l < "$EXCLUDED") - 1))"

python3 -I "$TOOL" selftest

CURL_COMMON=(--globoff --fail --silent --show-error --location --retry 5 --retry-all-errors
  --retry-delay 3 --connect-timeout 30 --speed-limit 1024 --speed-time 60
  --user-agent "openzl-public-datasets/1.0")

# License evidence at the pinned commit.
LICENSE="$DOWNLOAD_DIR/LICENSE"
if [[ ! -s "$LICENSE" || "${FORCE_DOWNLOAD:-0}" == "1" ]]; then
  curl "${CURL_COMMON[@]}" --max-filesize 100000 --output "$LICENSE.part" "$BASE/LICENSE"
  mv "$LICENSE.part" "$LICENSE"
fi
LICENSE_SHA256="c2cfccb812fe482101a8f04597dfc5a9991a6b2748266c47ac91b6a5aae15383"
[[ "$(sha256sum "$LICENSE" | awk '{print $1}')" == "$LICENSE_SHA256" ]] || { echo "LICENSE sha256 mismatch" >&2; rm -f "$LICENSE"; exit 1; }
for needle in "MIT License" "Copyright (c) Microsoft Corporation." "Permission is hereby granted, free of charge"; do
  grep -qF "$needle" "$LICENSE" || { echo "LICENSE at $COMMIT lacks: $needle" >&2; exit 1; }
done
echo "license=ok (MIT, Copyright (c) Microsoft Corporation)"

# Resumable rounds: only missing or hash-invalid files are (re)fetched.
CFG="$DOWNLOAD_DIR/curl_round.cfg"
# Promote hash- and format-valid .part files left by an interrupted earlier run, then
# drop any other leftovers (e.g. .part files of excluded.tsv candidates).
python3 -I "$TOOL" promote --sources "$SOURCES" --download-dir "$PNG_DIR"
rm -f "$PNG_DIR"/*.part
for round in 1 2 3 4 5; do
  python3 -I "$TOOL" plan --sources "$SOURCES" --download-dir "$PNG_DIR" --curl-config "$CFG"
  if [[ ! -s "$CFG" ]]; then
    break
  fi
  echo "round=$round fetching $(grep -c '^url' "$CFG") files"
  set +e
  curl "${CURL_COMMON[@]}" --max-filesize 2000000 --parallel --parallel-max 8 --config "$CFG"
  rc=$?
  set -e
  echo "round=$round curl_exit=$rc"
  python3 -I "$TOOL" promote --sources "$SOURCES" --download-dir "$PNG_DIR"
  rm -f "$PNG_DIR"/*.part
  if [[ $rc -ne 0 ]]; then
    sleep $((round * 10))
  fi
done
rm -f "$CFG"

python3 -I "$TOOL" check --sources "$SOURCES" --download-dir "$PNG_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | awk '{print $1}')"
