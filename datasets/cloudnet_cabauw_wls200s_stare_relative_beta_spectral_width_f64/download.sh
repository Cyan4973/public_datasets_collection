#!/usr/bin/env bash
# Download the 170 pinned raw vertical-stare NetCDF4 files of the KNMI Vaisala
# WindCube WLS200S Doppler lidar (serial 218; ACTRIS Cloudnet site cabauw,
# instrument dca88604-798e-4647-a44d-ec61ea412301) listed in sources.tsv: one
# WLS200s-218_<date>_<time>_fixed_<seq>_75m_200s.nc file (the first full one
# at or after 12:00 UTC) every day from 2026-07-03 to 2026-12-20, i.e. the
# single current relative_beta calibration epoch.
#
# 0. Files from earlier selections that are no longer pinned (any
#    WLS200s-218_* .nc/.part/.json in nc/, meta/ or rejected/ whose filename is
#    not in sources.tsv) are deleted first, so the final count only sees pins.
#
# 1. One small raw-files API request per pinned uuid
#    (GET /api/raw-files/<uuid>, a few KB): filename, date, size, md5, site,
#    instrument uuid/pid/serial must equal the pin (scripts/wls.py
#    check-meta).  This is also the liveness check: the Cloudnet download
#    endpoint ignores HTTP Range, so no range probe is possible.
# 2. Each file (~5.86 MB) is fetched whole from its exact downloadUrl into a
#    .part file with stall-based limits (no --max-time).  A leftover .part is
#    first offered to curl -C -; the server ignores Range, so a refused or
#    failed resume deletes the .part and restarts from byte 0.  A transfer is
#    accepted only if size and md5 equal the pin (re-fetched up to MAX_TRIES
#    times otherwise).
# 3. Every md5-correct file is fully decoded (scripts/wls.py check-file:
#    HDF5 metadata checksums, one Sweep_* group, instrument_name WLS200s-218,
#    scan_id == filename seq, res_file_name 75m_200s, 194 gates, 75 m gate
#    length, 1000 ms accumulation, vertical elevation, relative_beta and
#    doppler_spectrum_width contiguous unfiltered <f8 [rays,194], no NaN/inf,
#    beta >= 0 (+0.0 = lattice underflow, share < 5%) on the 1e-9 decimal
#    lattice, width in (0,10] on the 0.01 lattice, non-degenerate, and the
#    calibration-epoch check: Sweep_*/cnr contiguous unfiltered <f8 of the
#    same shape, and median over rays of relative_beta / 10**(cnr/10) at gate
#    index 180 within [6.60e-5, 6.86e-5] and at gate 100 within
#    [5.58e-5, 5.80e-5]; cnr is read only for this check).  A file
#    that is md5-correct but fails this semantic check is moved to rejected/
#    and reported; the run continues and exits non-zero at the end so the
#    selection can be re-pinned.  On the next run a rejected/ file with the
#    pinned md5 is moved back and re-checked rather than re-fetched.
# Verified files are kept across runs.  Anonymous HTTPS only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="cloudnet_cabauw_wls200s_stare_relative_beta_spectral_width_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://cloudnet.fmi.fi/api"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="$RECIPE_DIR/scripts/wls.py"
EXPECTED=170
MAX_TRIES=4
UA="openzl-public-datasets-cloudnet/1.0"

mkdir -p "$DOWNLOAD_DIR/nc" "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/rejected" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$PY" selftest

rows="$(tail -n +2 "$SOURCES" | wc -l)"
if [ "$rows" != "$EXPECTED" ]; then
  echo "FATAL: sources.tsv lists $rows files, expected $EXPECTED" >&2
  exit 1
fi

# 0. Remove files of earlier selections that are no longer pinned.
pinned="$(tail -n +2 "$SOURCES" | cut -f3 | sed 's/\.nc$//' | sort -u)"
nstale=0
while IFS= read -r -d '' f; do
  base="$(basename "$f")"
  base="${base%.part}"; base="${base%.json}"; base="${base%.nc}"
  if ! grep -qxF "$base" <<< "$pinned"; then
    rm -f "$f"
    nstale=$((nstale + 1))
  fi
done < <(find "$DOWNLOAD_DIR/nc" "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/rejected" -maxdepth 1 -type f -name 'WLS200s-218_*' -print0)
echo "[$(date -Is)] removed $nstale stale files of earlier (unpinned) selections"

# 1. Per-file API records, re-fetched every run.
tail -n +2 "$SOURCES" | while IFS=$'\t' read -r _slot uuid filename _size _md5 _seq; do
  meta="$DOWNLOAD_DIR/meta/${filename%.nc}.json"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
    --user-agent "$UA" --output "$meta.part" "$API/raw-files/$uuid"
  mv "$meta.part" "$meta"
  python3 -I "$PY" check-meta --sources "$SOURCES" --meta "$meta"
done
echo "[$(date -Is)] $EXPECTED raw-file records match their pins"

fetch() {  # fetch [curl args...]
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" "$@"
}

md5_ok() {  # md5_ok <file> <md5> <size>
  [ -f "$1" ] && [ "$(stat -c %s "$1")" = "$3" ] && [ "$(md5sum "$1" | cut -d' ' -f1)" = "$2" ]
}

REJECTS="$LOG_DIR/rejected.$RUN_TS.txt"
: > "$REJECTS"

# 2+3. Whole-file fetches with size + md5, then semantic decode.
while IFS=$'\t' read -r slot uuid filename size md5 _seq; do
  out="$DOWNLOAD_DIR/nc/$filename"
  url="$API/download/raw/$uuid/$filename"
  rej="$DOWNLOAD_DIR/rejected/$filename"
  if [ ! -f "$out" ] && [ -f "$rej" ]; then
    # A file rejected by an earlier run's semantic check is re-checked under
    # the current rules instead of being fetched again (md5 still required).
    if md5_ok "$rej" "$md5" "$size"; then
      echo "re-checking previously rejected $filename"
      mv "$rej" "$out"
    else
      rm -f "$rej"
    fi
  fi
  if [ -f "$out" ] && ! md5_ok "$out" "$md5" "$size"; then
    echo "discarding invalid local copy of $filename"
    rm -f "$out"
  fi
  if [ ! -f "$out" ]; then
    ok=0
    for try in $(seq 1 "$MAX_TRIES"); do
      echo "[$(date -Is)] fetch $slot $filename try=$try size=$size"
      got=0
      if [ -s "$out.part" ]; then
        echo "  resuming $(stat -c %s "$out.part") bytes with -C -"
        if fetch -C - --output "$out.part" "$url"; then
          got=1
        else
          echo "  resume refused or failed (server ignores Range); restarting from byte 0"
        fi
      fi
      if [ "$got" != "1" ]; then
        rm -f "$out.part"
        if fetch --output "$out.part" "$url"; then
          got=1
        fi
      fi
      if [ "$got" = "1" ] && md5_ok "$out.part" "$md5" "$size"; then
        mv "$out.part" "$out"
        ok=1
        break
      fi
      echo "  attempt $try for $filename failed (transport, size or md5); discarding partial file"
      rm -f "$out.part"
      sleep 10
    done
    if [ "$ok" != "1" ]; then
      echo "FATAL: could not obtain an md5-correct copy of $filename after $MAX_TRIES tries" >&2
      exit 1
    fi
  fi
  if ! python3 -I "$PY" check-file --sources "$SOURCES" --filename "$filename" --file "$out"; then
    echo "REJECTED (semantic): $slot $filename -> rejected/"
    mv "$out" "$DOWNLOAD_DIR/rejected/$filename"
    printf '%s\t%s\n' "$slot" "$filename" >> "$REJECTS"
  fi
done < <(tail -n +2 "$SOURCES")

count=0
while IFS=$'\t' read -r _slot _uuid filename _rest; do
  [ -f "$DOWNLOAD_DIR/nc/$filename" ] && count=$((count + 1))
done < <(tail -n +2 "$SOURCES")
extra="$(find "$DOWNLOAD_DIR/nc" -maxdepth 1 -name 'WLS200s-218_*.nc' | wc -l)"
if [ "$extra" != "$count" ]; then
  echo "FATAL: nc/ holds $extra WLS200s-218 files but only $count are pinned" >&2
  exit 1
fi
nrej="$(wc -l < "$REJECTS")"
echo "[$(date -Is)] files=$count rejected=$nrej bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
if [ "$nrej" != "0" ]; then
  echo "FATAL: $nrej md5-correct files failed the semantic check (see $REJECTS); re-pin sources.tsv" >&2
  cat "$REJECTS" >&2
  exit 1
fi
if [ "$count" != "$EXPECTED" ]; then
  echo "FATAL: expected $EXPECTED files, found $count" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count"
