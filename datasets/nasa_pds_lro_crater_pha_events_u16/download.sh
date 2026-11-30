#!/usr/bin/env bash
# Download a bounded byte-range prefix of 48 pinned LRO CRaTER Level-0 primary
# science day files (PDS PPI, LRO-L-CRAT-2-EDR-RAWDATA-V1.0).
#
# Each day product CRAT_L0_PRI_YYYYDDD_V01.DAT (18-54 MB) starts at 00:00 UTC
# with a 64-byte LRO header followed by time-ordered CCSDS packets. We fetch
# only the first PREFIX_BYTES (5,000,000) bytes of each day: a contiguous
# ~2-7 h acquisition window. The build keeps every complete packet in the
# prefix and drops the one packet cut by the range end.
#
# Validation per prefix: HTTP 206 with Content-Range total equal to the pinned
# full file size (detects upstream re-versioning), exact prefix length, LRO
# header FILEID=200 and FILENAME=product id, and every complete packet with
# APID 120, nominal CCSDS flags, TESTFLAG=0, serial number 2, length 12..444,
# a whole number of 9-byte events and non-decreasing in-span time.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_lro_crater_pha_events_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DL_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

PREFIX_BYTES=5000000
DAYS_TSV="$RECIPE_DIR/days.tsv"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
EXPECTED_DAYS=48

n_days="$(tail -n +2 "$DAYS_TSV" | grep -c .)"
[ "$n_days" -eq "$EXPECTED_DAYS" ] || { echo "FATAL: days.tsv has $n_days rows, expected $EXPECTED_DAYS"; exit 1; }

# Volume-level documentation used to justify the day selection (small text files).
for doc in DOCUMENT/MODE_CHANGES.TAB DOCUMENT/MODE_CHANGES.LBL LABEL/CRAT_L0_PRI.FMT LABEL/CRAT_L0_HDR.FMT LABEL/LROHDR.FMT; do
  out="$DL_DIR/doc/$(basename "$doc")"
  mkdir -p "$DL_DIR/doc"
  if [ ! -s "$out" ]; then
    curl -fsSL --retry 10 --retry-delay 5 --max-time 300 -A "$UA" \
      -o "$out.part" "https://pds-ppi.igpp.ucla.edu/data/LRO-L-CRAT-2-EDR-RAWDATA-V1.0/$doc"
    mv "$out.part" "$out"
  fi
done
grep -q 'NAME *= EVENTAMP6' "$DL_DIR/doc/CRAT_L0_PRI.FMT" || { echo "FATAL: CRAT_L0_PRI.FMT lacks EVENTAMP6"; exit 1; }
grep -q 'ELEV_START' "$DL_DIR/doc/MODE_CHANGES.TAB" || { echo "FATAL: MODE_CHANGES.TAB unexpected content"; exit 1; }

ok=0
while IFS=$'\t' read -r day fname full_size full_md5 url; do
  [ "$day" = "day" ] && continue
  pid="${fname%.DAT}"
  out="$DL_DIR/$fname.prefix"
  if [ -s "$out" ] && python3 -I -B "$RECIPE_DIR/scripts/validate_prefix.py" "$out" "$pid" "$PREFIX_BYTES" >/dev/null; then
    echo "cache_hit day=$day"
    ok=$((ok + 1))
    continue
  fi
  attempt=0
  while :; do
    attempt=$((attempt + 1))
    rm -f "$out.part" "$out.hdr"
    if curl --globoff -fsSL --retry 10 --retry-delay 5 --retry-all-errors \
         --speed-limit 1024 --speed-time 120 --max-filesize "$((PREFIX_BYTES * 2))" \
         -r "0-$((PREFIX_BYTES - 1))" -A "$UA" -D "$out.hdr" -o "$out.part" "$url"; then
      break
    fi
    [ "$attempt" -ge 3 ] && { echo "FATAL: download failed day=$day url=$url"; exit 1; }
    sleep 20
  done
  status="$(tr -d '\r' < "$out.hdr" | awk '/^HTTP\//{c=$2} END{print c}')"
  total="$(tr -d '\r' < "$out.hdr" | awk 'tolower($1)=="content-range:"{split($3,a,"/"); t=a[2]} END{print t}')"
  if [ "$status" != "206" ]; then echo "FATAL: day=$day HTTP $status (expected 206 partial content)"; exit 1; fi
  if [ "$total" != "$full_size" ]; then
    echo "FATAL: day=$day upstream size $total != pinned $full_size (product re-versioned? rerun discover.sh)"; exit 1
  fi
  if ! python3 -I -B "$RECIPE_DIR/scripts/validate_prefix.py" "$out.part" "$pid" "$PREFIX_BYTES"; then
    echo "FATAL: day=$day prefix failed semantic validation"; exit 1
  fi
  mv "$out.part" "$out"; rm -f "$out.hdr"
  sha="$(sha256sum "$out" | cut -d' ' -f1)"
  echo "downloaded day=$day bytes=$PREFIX_BYTES full_size=$full_size sha256=$sha"
  ok=$((ok + 1))
done < "$DAYS_TSV"

[ "$ok" -eq "$EXPECTED_DAYS" ] || { echo "FATAL: only $ok/$EXPECTED_DAYS prefixes valid"; exit 1; }
( cd "$DL_DIR" && sha256sum ./*.prefix > SHA256SUMS.prefixes )
echo "[$(date -Is)] download done dataset=$DATASET_ID prefixes=$ok"
