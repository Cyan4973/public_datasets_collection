#!/usr/bin/env bash
# Fetch the two Stardust CIDA whole-volume PDS3 tarballs (SDCIDA_0001 CIDA-1,
# SDCIDA_0002 NExT; 60,456,998 bytes), their published MD5SUM files and the
# two volume index tables + labels (780,201 bytes) from the PDS Small Bodies
# Node, check pinned sizes and MD5s, cross-check the tarball MD5s against the
# volume MD5SUM files, then parse every selected science EDF.
#   FORCE_DOWNLOAD=1  refetch even when a complete file is present
#
# The SBN host answers intermittently with HTTP 503 or stalls with zero bytes,
# and throttles parallel requests: files are fetched one at a time with
# curl --retry-all-errors plus an outer retry loop that resumes partial files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_stardust_cida_dust_tof_spectra_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

BASE="https://pds-smallbodies.astro.umd.edu/holdings"
V1="sdu-c_d-cida-1-edf_hk-v1.0"
V2="sdu-c_d-cida-2_3-next-tempel1-v1.0"
# local_name  relative_url  size_bytes  md5 (pinned 2026-11-30)
PLAN="$(cat <<EOF
cida1_MD5SUM	$V1/DOWNLOAD/MD5SUM	50	74695c9a40c2ca60e8811dcd5e5cb7fc
next_MD5SUM	$V2/DOWNLOAD/MD5SUM	50	d1411bb73f64821e4b387cfe66f4f27e
cida1_index.lbl	$V1/index/index.lbl	34501	4ea5a8be8073b81fa51985f2bb97623f
cida1_index.tab	$V1/index/index.tab	570960	0fba649afb325c48b8361d24abe04b1c
next_index.lbl	$V2/index/index.lbl	9920	4f1b28f337476ac8af53474100e4cfc8
next_index.tab	$V2/index/index.tab	164720	d1e6192ed620a40a0c59752be2c62ba9
sdcida_0001.tgz	$V1/DOWNLOAD/sdcida_0001.tgz	8930275	510685b35f651c05b0178de688ea5277
sdcida_0002.tgz	$V2/DOWNLOAD/sdcida_0002.tgz	51526723	a5ab16b1b258c03df48b4536bd7f14d9
EOF
)"

md5_of() { md5sum "$1" | awk '{print $1}'; }

# Liveness: one-byte range GET on the CIDA-1 tarball (retried: transient 503s).
curl --fail --silent --show-error --location --max-time 90 --connect-timeout 30 \
  --retry 10 --retry-all-errors --retry-delay 5 --range 0-0 --output /dev/null \
  "$BASE/$V1/DOWNLOAD/sdcida_0001.tgz"
echo "liveness ok"

while IFS=$'\t' read -r name rel nbytes md5; do
  target="$DOWNLOAD_DIR/$name"
  part="$target.part"
  if [[ -f "$target" && "${FORCE_DOWNLOAD:-0}" != "1" ]] && \
     [[ "$(stat -c %s "$target")" == "$nbytes" ]] && [[ "$(md5_of "$target")" == "$md5" ]]; then
    echo "cache_hit $name"
    continue
  fi
  rm -f "$target"
  if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$nbytes" ]]; then rm -f "$part"; fi
  attempt=0
  while [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$nbytes" ]]; do
    attempt=$((attempt + 1))
    if (( attempt > 40 )); then echo "giving up on $name after $((attempt - 1)) attempts" >&2; exit 1; fi
    echo "fetch $name bytes=$nbytes have=$( [[ -f "$part" ]] && stat -c %s "$part" || echo 0) attempt=$attempt"
    curl --fail --location --silent --show-error -C - --retry 10 --retry-all-errors --retry-delay 5 \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 --max-filesize 60000000 \
      --output "$part" "$BASE/$rel" || sleep 10
  done
  [[ "$(stat -c %s "$part")" == "$nbytes" ]] || { echo "size mismatch: $name" >&2; rm -f "$part"; exit 1; }
  if [[ "$(md5_of "$part")" != "$md5" ]]; then
    echo "MD5 mismatch: $name (removed)" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$target"
  echo "ok $name"
done <<< "$PLAN"

# Cross-check the pinned tarball MD5s against the volumes' own MD5SUM files.
for pair in "cida1_MD5SUM sdcida_0001.tgz" "next_MD5SUM sdcida_0002.tgz"; do
  set -- $pair
  listed="$(awk -v f="$2" '$2==f {print tolower($1)}' "$DOWNLOAD_DIR/$1")"
  actual="$(md5_of "$DOWNLOAD_DIR/$2")"
  if [[ -z "$listed" || "$listed" != "$actual" ]]; then
    echo "volume MD5SUM disagrees for $2: listed='$listed' actual=$actual" >&2
    exit 1
  fi
done
echo "volume MD5SUM cross-check ok"

# Semantic validation: index row and science counts (76 CIDA-1, 117 NExT),
# every selected EDF present in its tarball, labels (DATA_SET_ID, TARGET_NAME
# matching the index, EVENT_TABLE ROWS 8192 / ROW_BYTES / COLUMNS, 1-based
# ^EVENT_TABLE byte pointer landing on exactly 8192 CRLF rows), AD values in
# -1..255, cida_event.fmt column names, channel policy applied.
python3 -I "$RECIPE_DIR/scripts/cida.py" validate --download-dir "$DOWNLOAD_DIR"

du -sb "$DOWNLOAD_DIR" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
