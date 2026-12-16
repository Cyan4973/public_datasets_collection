#!/usr/bin/env bash
# Download pinned whole-tile byte-range prefixes of the 9 lane-2 SRF files of
# ENA project PRJEB2221 (Sanger run 5237, Illumina Genome Analyzer II,
# Bustard 1.8.1, io_lib illumina2srf), plus the ENA filereport used to confirm
# that the pinned files (size + MD5) are unchanged.
#
# tiles.tsv (next to this script) pins, per run: the SRF file, its full size
# and MD5, the ftp:// URL, and prefix_end = the byte offset of the first data
# block header of the first tile NOT kept, so bytes [0, prefix_end) hold the
# SRF container header plus whole tiles only. Ranges were resolved from each
# file's own SRF index (see discover.sh / scripts/discover_tiles.py).
#
# Transport: ftp:// (the https endpoint returned empty replies / proxy 503 on
# range requests during probing). curl -C - does not compose with --range, so
# an interrupted prefix is resumed manually by requesting the missing tail
# range and appending it. Network I/O is curl only; Python only validates.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="ena_prjeb2221_illumina_gaii_srf_slxi_intensity_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TILES_TSV="$RECIPE_DIR/tiles.tsv"
PINS_TSV="$RECIPE_DIR/prefix_sha256.tsv"
SCRIPTS="$RECIPE_DIR/scripts"
UA="openzl-public-datasets-ena-srf/1.0"
FILEREPORT_URL="https://www.ebi.ac.uk/ena/portal/api/filereport?accession=PRJEB2221&result=read_run&fields=run_accession,instrument_model,library_layout,submitted_format,submitted_bytes,submitted_md5,submitted_ftp&format=tsv"
ATTEMPTS="${ATTEMPTS:-8}"

mkdir -p "$DOWNLOAD_DIR/prefixes" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$DOWNLOAD_DIR/prefixes" "$DOWNLOAD_DIR/filereport.tsv" "$DOWNLOAD_DIR/prefix_sha256.tsv"
  mkdir -p "$DOWNLOAD_DIR/prefixes"
fi

# ---------------------------------------------------------------- filereport
rm -f "$DOWNLOAD_DIR/filereport.tsv.part"
curl --fail --silent --show-error --location \
  --retry 5 --retry-delay 10 --retry-all-errors \
  --connect-timeout 30 --max-time 300 --max-filesize 20000000 \
  --user-agent "$UA" --output "$DOWNLOAD_DIR/filereport.tsv.part" "$FILEREPORT_URL"
mv "$DOWNLOAD_DIR/filereport.tsv.part" "$DOWNLOAD_DIR/filereport.tsv"
python3 -I "$SCRIPTS/check_filereport.py" "$DOWNLOAD_DIR/filereport.tsv" "$TILES_TSV"

# ---------------------------------------------------------------- prefixes
fetch_prefix() {
  # args: run url prefix_end
  local run="$1" url="$2" end="$3"
  local out="$DOWNLOAD_DIR/prefixes/$run.srf.prefix"
  local part="$out.part"
  if [ -s "$out" ]; then
    if python3 -I "$SCRIPTS/check_prefix.py" "$out" "$run" "$TILES_TSV" "$PINS_TSV" > "$out.check"; then
      echo "cache_hit $run $(head -1 "$out.check")"
      return 0
    fi
    echo "cached $run failed validation; refetching"
    rm -f "$out" "$out.check"
  fi
  local attempt have
  for attempt in $(seq 1 "$ATTEMPTS"); do
    have=0
    [ -f "$part" ] && have=$(stat -c %s "$part")
    if [ "$have" -gt "$end" ]; then
      echo "$run: partial file larger than prefix; restarting"
      rm -f "$part"; have=0
    fi
    if [ "$have" -lt "$end" ]; then
      echo "fetch $run bytes $have-$((end - 1)) attempt=$attempt"
      # FTP REST+abort: curl may report a partial-transfer error (18) after
      # the requested range; the byte count below is authoritative.
      curl --silent --show-error \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --range "$have-$((end - 1))" "$url" >> "$part" || true
      have=$(stat -c %s "$part")
      if [ "$have" -gt "$end" ]; then
        truncate -s "$end" "$part"
        have=$end
      fi
    fi
    if [ "$have" -eq "$end" ]; then
      if python3 -I "$SCRIPTS/check_prefix.py" "$part" "$run" "$TILES_TSV" "$PINS_TSV" > "$out.check"; then
        mv "$part" "$out"
        echo "ok $run $(head -1 "$out.check")"
        return 0
      fi
      echo "$run: complete prefix failed validation; discarding" >&2
      rm -f "$part"
    fi
    sleep $((attempt * 10))
  done
  echo "FAILED $run after $ATTEMPTS attempts" >&2
  return 1
}

failures=0
while IFS=$'\t' read -r run sfile size md5 url lane end tiles ndbh; do
  case "$run" in "#"*|"") continue ;; esac
  fetch_prefix "$run" "$url" "$end" < /dev/null || failures=$((failures + 1))
done < "$TILES_TSV"
if [ "$failures" -ne 0 ]; then
  echo "[$(date -Is)] download FAILED: $failures prefixes" >&2
  exit 1
fi

# ledger of realized prefix checksums (compare with prefix_sha256.tsv pins)
{
  echo "# run	bytes	sha256"
  while IFS=$'\t' read -r run sfile size md5 url lane end tiles ndbh; do
    case "$run" in "#"*|"") continue ;; esac
    printf '%s\t%s\t%s\n' "$run" "$end" "$(sed -n 's/^sha256 //p' "$DOWNLOAD_DIR/prefixes/$run.srf.prefix.check")"
  done < "$TILES_TSV"
} > "$DOWNLOAD_DIR/prefix_sha256.tsv"
cat "$DOWNLOAD_DIR/prefix_sha256.tsv"
total=$(du -cb "$DOWNLOAD_DIR"/prefixes/*.srf.prefix | tail -1 | cut -f1)
echo "[$(date -Is)] download done prefixes_bytes=$total"
