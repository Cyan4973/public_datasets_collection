#!/usr/bin/env bash
# Download 20 pinned shards of the Alexandria PBE 3-D release 2025.07.02.
# Shard list and sizes: shards.tsv (pinned from the live directory listing).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="alexandria_pbe_crystal_fractional_coordinates_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://alexandria.icams.rub.de/data/pbe/2025.07.02"
ABOUT_URL="https://alexandria.icams.rub.de/about.html"
SHARDS="$RECIPE_DIR/shards.tsv"
TOOL="$RECIPE_DIR/scripts/alexandria_abc.py"
UA="openzl-public-datasets-alexandria/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Live license page and directory listing (small metadata).
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120 \
  --user-agent "$UA" --output "$DOWNLOAD_DIR/about.html" "$ABOUT_URL"
if ! tr -s ' \n\t' ' ' < "$DOWNLOAD_DIR/about.html" | grep -q "Creative Commons Attribution 4.0"; then
  echo "FATAL: Alexandria about.html no longer states the Creative Commons Attribution 4.0 license" >&2
  exit 1
fi
echo "license_check=ok (about.html states Creative Commons Attribution 4.0)"

curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120 \
  --user-agent "$UA" --output "$DOWNLOAD_DIR/listing.html" "$BASE_URL/"
python3 -I - "$DOWNLOAD_DIR/listing.html" "$SHARDS" <<'PY'
import re, sys
listing = open(sys.argv[1], encoding="utf-8", errors="replace").read()
live = dict(re.findall(r'(alexandria_\d{5}\.json\.bz2)</a>\s+\S+\s+\S+\s+(\d+)', listing))
if len(live) != 58:
    raise SystemExit(f"FATAL: expected 58 shards in the 2025.07.02 PBE listing, found {len(live)}")
bad = []
for line in open(sys.argv[2], encoding="utf-8"):
    if not line.strip() or line.startswith("#"):
        continue
    name, size = line.split()
    if live.get(name) != size:
        bad.append((name, size, live.get(name)))
if bad:
    raise SystemExit(f"FATAL: pinned shard sizes differ from live listing: {bad}")
print(f"listing_check=ok live_shards={len(live)}")
PY

# 2. Shards: resumable, stall-bounded, size-pinned, semantically validated.
: > "$DOWNLOAD_DIR/SHA256SUMS.part"
grep -v '^#' "$SHARDS" | while IFS=$'\t' read -r name size; do
  [ -n "$name" ] || continue
  final="$DOWNLOAD_DIR/$name"
  part="$final.part"
  sidecar="$final.sha256"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$final" "$part" "$sidecar"; fi
  if [ -s "$final" ] && [ -s "$sidecar" ] && [ "$(stat -c %s "$final")" = "$size" ]; then
    echo "cache_hit $name"
  else
    if [ -s "$final" ]; then mv "$final" "$part"; fi
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
    if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" != "$size" ]; then
      echo "[$(date -Is)] fetching $name ($size bytes)"
      curl --fail --location --silent --show-error -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$BASE_URL/$name"
    fi
    actual="$(stat -c %s "$part")"
    if [ "$actual" != "$size" ]; then
      echo "FATAL: $name size $actual != pinned $size" >&2
      exit 1
    fi
    if ! out="$(python3 -I "$TOOL" check-shard "$part" "$size")"; then
      echo "FATAL: $name failed semantic validation; removing partial file" >&2
      rm -f "$part"
      exit 1
    fi
    echo "$out" | grep -v '^SHA256 '
    echo "$out" | awk '/^SHA256 /{print $2}' > "$sidecar"
    mv "$part" "$final"
  fi
  printf '%s  %s\n' "$(cat "$sidecar")" "$name" >> "$DOWNLOAD_DIR/SHA256SUMS.part"
done
mv "$DOWNLOAD_DIR/SHA256SUMS.part" "$DOWNLOAD_DIR/SHA256SUMS"
( cd "$DOWNLOAD_DIR" && sha256sum --check --status SHA256SUMS ) || {
  echo "FATAL: SHA256SUMS re-check failed" >&2
  exit 1
}
n="$(wc -l < "$DOWNLOAD_DIR/SHA256SUMS")"
echo "shards_ok=$n"
cat "$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
