#!/usr/bin/env bash
# Fetch 60 evenly spaced raw Kongsberg EM302 survey-line files (gzip-compressed
# MB-System format 58 = unmodified .all datagram streams) of NOAA Ship Okeanos
# Explorer cruise EX1706 from the public NOAA NCEI multibeam archive
# (anonymous HTTPS Apache directory), plus their 60 MB-System .inf companions
# (generated/ subdirectory of the same archive) used for the ping-count
# cross-check. Every .gz is pinned by exact byte count and must pass a full
# streaming check before it is renamed into place: gzip CRC32/ISIZE, strict
# datagram framing (length, STX, ETX, checksum, model 302 on every datagram,
# no resync), 'N' structure with Nrx = 432, and 'N' count within 1 % of the
# .inf record count. The decompressed stream is never written to disk.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="ncei_okeanos_ex1706_em302_n_datagram_beam_pointing_angle_i16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
INF_DIR="$DOWNLOAD_DIR/inf"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/ex1706_em302.py"
NCEI="https://data.ngdc.noaa.gov/platforms/ocean/ships/okeanos_explorer/EX1706/multibeam/data/version1/MB/em302/"

mkdir -p "$DOWNLOAD_DIR" "$INF_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

python3 -I "$TOOL" selftest

# 1. Live Apache listing: every pinned file must still be listed with a
#    human-readable size consistent with its pinned byte count.
LISTING="$DOWNLOAD_DIR/ex1706_em302_listing.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 300 \
  --output "$LISTING.part" "$NCEI"
python3 -I "$TOOL" listing "$LISTING.part"
mv "$LISTING.part" "$LISTING"

# 2. MB-System .inf companions of the 60 pinned files (small text files pinned
#    by size and MD5). Invalid leftovers are deleted and fetched again.
for attempt in 1 2 3; do
  CFG="$DOWNLOAD_DIR/inf_fetch.curlrc"
  python3 -I "$TOOL" infmissing "$INF_DIR" > "$CFG"
  if [[ ! -s "$CFG" ]]; then
    break
  fi
  echo "fetching $(grep -c '^url' "$CFG") .inf files (attempt $attempt)"
  curl --parallel --parallel-max 4 --fail --silent --show-error --location --retry 5 --retry-delay 5 \
    --max-time 120 --config "$CFG" || echo "some .inf transfers failed; retrying"
done
rm -f "$DOWNLOAD_DIR/inf_fetch.curlrc"
python3 -I "$TOOL" infcheck "$INF_DIR"

# 3. Remove leftovers that are not pinned (earlier recipe revisions).
mapfile -t PINNED < <(python3 -I "$TOOL" files | awk '{print $1}')
declare -A KEEP=()
for name in "${PINNED[@]}"; do KEEP["$name"]=1; done
for stale in "$DOWNLOAD_DIR"/*.gz "$DOWNLOAD_DIR"/*.gz.part; do
  [[ -e "$stale" ]] || continue
  base="$(basename "$stale" .part)"
  if [[ -z "${KEEP[$base]:-}" ]]; then
    echo "removing undeclared leftover $(basename "$stale")"
    rm -f "$stale"
  fi
done

# 4. Pinned payloads: resumable whole-file transfers into .part, exact size,
#    full streaming validation, then rename. A file that fails validation is
#    deleted and reported; the remaining files are still fetched, and the
#    script fails at the end so a re-run (which skips validated files) or a
#    recipe repair can follow.
total=0
count=0
failed=()
while read -r name size; do
  target="$DOWNLOAD_DIR/$name"
  count=$((count + 1))
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    total=$((total + size))
    continue
  fi
  rm -f "$target"
  part="$target.part"
  if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size" ]]; then
    rm -f "$part"
  fi
  if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
    echo "[$(date -Is)] fetching $count/${#PINNED[@]} $name ($size bytes)"
    # Outer resume loop: transient proxy outages (connection refused) and
    # HTTP/2 stream resets were seen on the first run; each round resumes the
    # .part file with -C -, backing off between rounds. No hard --max-time.
    ok=0
    for round in 1 2 3 4 5 6 7 8; do
      if curl --fail --location --silent --show-error --http1.1 -C - \
        --retry 10 --retry-delay 10 --retry-connrefused --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --output "$part" "$NCEI$name"; then
        ok=1
        break
      fi
      if [[ -f "$part" && "$(stat -c %s "$part")" -ge "$size" ]]; then
        ok=1
        break
      fi
      echo "transfer round $round failed for $name; retrying in $((round * 30)) s" >&2
      sleep $((round * 30))
    done
    if (( ! ok )); then
      echo "transfer failed for $name (partial file kept for resume)" >&2
      failed+=("$name:transfer")
      continue
    fi
  fi
  actual="$(stat -c %s "$part")"
  if [[ "$actual" != "$size" ]]; then
    echo "size mismatch for $name: $actual != $size; removed" >&2
    rm -f "$part"
    failed+=("$name:size")
    continue
  fi
  if ! python3 -I "$TOOL" check "$part" --name "$name"; then
    rm -f "$part"
    echo "validation failed for $name; removed the file" >&2
    failed+=("$name:validation")
    continue
  fi
  mv "$part" "$target"
  total=$((total + size))
done < <(python3 -I "$TOOL" files)

echo "pinned payload bytes present: $total in $((count - ${#failed[@]})) of $count files"
if (( ${#failed[@]} )); then
  echo "FAILED files: ${failed[*]}" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID"
