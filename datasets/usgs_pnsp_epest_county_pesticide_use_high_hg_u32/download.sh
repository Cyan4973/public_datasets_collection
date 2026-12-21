#!/usr/bin/env bash
# Fetch the 21 final USGS PNSP EPest county pesticide-use files
# EPest.county.estimates.<YEAR>.txt (1992-2012, 233,690,392 bytes total) from
# water.usgs.gov with resumable curl. Before each fetch a HEAD request must
# report the pinned Content-Length and Last-Modified (Aug 2015 release); after
# it the file must have the pinned size and pass a full semantic parse
# (exact header, 6 tab fields per row, YEAR, FIPS shapes, 0.1 kg lattice,
# uint32 range, plausible compound/county scope).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_pnsp_epest_county_pesticide_use_high_hg_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DL_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1

RES="$RECIPE_DIR/scripts/resources.tsv"
EXPECTED_TOTAL=233690392
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 -I "$RECIPE_DIR/scripts/epest.py" selftest
total=0
while IFS=$'\t' read -r -u 3 year url size lastmod etag; do
  [[ "$year" == "year" ]] && continue
  name="EPest.county.estimates.$year.txt"
  target="$DL_DIR/$name"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    echo "cache_hit $name"
  else
    # Pin the upstream object: last response's Content-Length + Last-Modified.
    hdr="$(curl -sSIL --retry 5 --retry-delay 5 --retry-all-errors --max-time 60 "$url" | tr -d '\r')"
    h_len="$(printf '%s\n' "$hdr" | grep -i '^content-length:' | tail -1 | sed 's/^[^:]*: *//')"
    h_lm="$(printf '%s\n' "$hdr" | grep -i '^last-modified:' | tail -1 | sed 's/^[^:]*: *//')"
    if [[ "$h_len" != "$size" || "$h_lm" != "$lastmod" ]]; then
      echo "upstream drift for $name: Content-Length '$h_len' (pinned $size), Last-Modified '$h_lm' (pinned '$lastmod')" >&2
      exit 1
    fi
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$size" ]]; then
      echo "oversized partial $target.part; discarding"
      rm -f "$target.part"
    fi
    if [[ ! -f "$target.part" || "$(stat -c %s "$target.part")" != "$size" ]]; then
      echo "fetch $url -> $target.part (resumable)"
      if ! curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 -o "$target.part" "$url"; then
        echo "curl failed for $url; partial kept for resume" >&2
        exit 1
      fi
    fi
    got="$(stat -c %s "$target.part")"
    if [[ "$got" != "$size" ]]; then
      echo "size mismatch for $name: got $got expected $size" >&2
      exit 1
    fi
    if ! python3 -I "$RECIPE_DIR/scripts/epest.py" validate --file "$target.part" --year "$year" --size "$size"; then
      echo "semantic validation failed for $name; removing" >&2
      rm -f "$target.part"
      exit 1
    fi
    mv "$target.part" "$target"
  fi
  python3 -I "$RECIPE_DIR/scripts/epest.py" validate --file "$target" --year "$year" --size "$size"
  total=$((total + size))
done 3< "$RES"

(cd "$DL_DIR" && sha256sum EPest.county.estimates.????.txt > SHA256SUMS)
echo "sha256 of downloaded files (USGS publishes none; size, Last-Modified and a full parse are pinned):"
cat "$DL_DIR/SHA256SUMS"
if [[ "$total" != "$EXPECTED_TOTAL" ]]; then
  echo "total bytes $total != $EXPECTED_TOTAL" >&2
  exit 1
fi
echo "[$(date -Is)] download done bytes=$total"
