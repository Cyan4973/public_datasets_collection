#!/usr/bin/env bash
# Download the 23 pinned Middlebury 2014 '-perfect' left-view ground-truth
# disparity maps (scenes2014/datasets/<Scene>-perfect/disp0.pfm,
# 512,067,985 bytes total) plus the permission page. Each file is pinned by
# size and by the server's sha256 ETag (scripts/resources.tsv), fetched
# resumably into a .part file, hash-checked, fully decoded and validated
# (single-channel 'Pf', negative scale, header + W*H*4 == size, only +inf as
# unknown, finite values in (0, 1500), subpixel distinct-value check), then
# renamed into place. disp1, disp0-sd, disp0-n and every '-imperfect' copy are
# deliberately not fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="middlebury_stereo_2014_gt_disparity_pfm_f32"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES="$RECIPE_DIR/scripts/resources.tsv"
TOOL="$RECIPE_DIR/scripts/middlebury_pfm.py"
LICENSE_URL="https://vision.middlebury.edu/stereo/data/"
UA="openzl-public-datasets-middlebury2014-disparity/1.0"
EXPECTED_FILES=23
EXPECTED_BYTES=512067985

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$TOOL" selftest

# 1. Permission page (small): the grant must still be published.
lic="$DL/stereo_data_index.html"
curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
  --connect-timeout 30 --max-time 120 --user-agent "$UA" --output "$lic.part" "$LICENSE_URL"
python3 -I -B - "$lic.part" <<'PY'
import re, sys
text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", open(sys.argv[1], encoding="latin-1").read()))
need = "We grant permission to use and publish all images and disparity maps on this website."
if need not in text:
    raise SystemExit("license page no longer carries the permission sentence")
if "for the 2014 and 2021 datasets" not in text or "GCPR 2014" not in text:
    raise SystemExit("license page no longer maps the 2014 datasets to the GCPR 2014 citation")
print("license_ok permission sentence present; 2014 datasets -> Scharstein et al. GCPR 2014")
PY
mv "$lic.part" "$lic"

# 2. Pinned disparity maps.
n_ok=0
n_cached=0
while IFS=$'\t' read -r scene width height size sha url; do
  [ "$scene" = "scene" ] && continue
  dest="$DL/$scene-perfect/disp0.pfm"
  mkdir -p "$(dirname "$dest")"
  if [ -s "$dest" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
     && printf '%s  %s\n' "$sha" "$dest" | sha256sum --check --status; then
    n_cached=$((n_cached + 1))
  else
    rm -f "$dest"
    # Liveness: one-byte range GET (follows redirects).
    if ! curl --fail --silent --show-error --location --range 0-0 --retry 5 --retry-delay 5 \
         --connect-timeout 30 --max-time 60 --user-agent "$UA" --output /dev/null "$url"; then
      echo "FATAL: liveness check failed for $url" >&2
      exit 1
    fi
    have=0
    [ -f "$dest.part" ] && have="$(wc -c < "$dest.part" | tr -d ' ')"
    if [ "$have" -gt "$size" ]; then
      rm -f "$dest.part"
      have=0
    fi
    if [ "$have" != "$size" ]; then
      curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$dest.part" "$url"
    fi
    actual_size="$(wc -c < "$dest.part" | tr -d ' ')"
    if [ "$actual_size" != "$size" ]; then
      echo "FATAL: size mismatch $url expected=$size actual=$actual_size" >&2
      exit 1
    fi
    if ! printf '%s  %s\n' "$sha" "$dest.part" | sha256sum --check --status; then
      mv "$dest.part" "$dest.bad"
      echo "FATAL: sha256 mismatch $url (expected $sha, got $(sha256sum "$dest.bad" | cut -d' ' -f1)); kept as $dest.bad" >&2
      exit 1
    fi
    python3 -I -B "$TOOL" validate-file "$dest.part" "$width" "$height"
    mv "$dest.part" "$dest"
  fi
  # Cached files matched their pinned sha256; build.sh re-decodes and re-checks them.
  echo "ok $scene ($size bytes)"
  n_ok=$((n_ok + 1))
done < "$RESOURCES"

if [ "$n_ok" != "$EXPECTED_FILES" ]; then
  echo "FATAL: expected $EXPECTED_FILES disparity maps, got $n_ok" >&2
  exit 1
fi
got_bytes="$(find "$DL" -name disp0.pfm -printf '%s\n' | awk '{s+=$1} END {print s+0}')"
if [ "$got_bytes" != "$EXPECTED_BYTES" ]; then
  echo "FATAL: disparity bytes $got_bytes != expected $EXPECTED_BYTES" >&2
  exit 1
fi
echo "files_ok=$n_ok cached=$n_cached disparity_bytes=$got_bytes"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
