#!/usr/bin/env bash
# Fetch PhysioNet SCG-RHC 1.0.0 (scg-rhc-wearable-database) processed WFDB
# records and keep only the patch_ACC_dv channel.
#
# 1. Release files SHA256SUMS.txt, RECORDS, LICENSE.txt (sha256-pinned; the
#    license must be the ODC-By text).
# 2. All 83 processed_data/*.hea headers (sha256-pinned in scripts/records.tsv).
# 3. Each of the 83 interleaved format-32 .dat files (4,141,316,960 bytes in
#    total) is fetched resumably (curl -C -), checked against its pinned
#    SHA-256 (from SHA256SUMS.txt) in the same pass that projects the
#    patch_ACC_dv column to extracted/<id>/patch_ACC_dv/<record>.i32 (exact
#    stored int32 codes, little-endian) and checks the WFDB header initial value
#    and 16-bit checksum. The .dat is then deleted, so peak disk use stays near
#    (parallel jobs x largest .dat) + 278 MB of columns instead of 4.4 GB.
#    Set SCG_RHC_KEEP_DAT=1 to keep the .dat files (verify.sh then also
#    re-extracts from them).
# The per-record .json sidecars (patient age, history, etc.) are not fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="physionet_scg_rhc_patch_dorsoventral_scg_i32"
BASE_URL="${SCG_RHC_BASE_URL:-https://physionet.org/files/scg-rhc-wearable-database/1.0.0}"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
EXTRACTED_DIR="$DATA_ROOT/extracted/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/scg_rhc.py"
TABLE="$RECIPE_DIR/scripts/records.tsv"
UA="openzl-public-datasets-scg-rhc/1.0"
PARALLEL="${SCG_RHC_PARALLEL:-8}"
MAX_PASSES="${SCG_RHC_MAX_PASSES:-6}"
KEEP_DAT="${SCG_RHC_KEEP_DAT:-0}"

SUMS_SHA256="3ae22f5ede395a5a682cd3fafee01346e6febdae854788c72db649e3db5a7b93"
RECORDS_SHA256="229289d20745edfb9e9317bce5f216f4c57a5820bae3e6e7701a71389bc3fa3a"
LICENSE_SHA256="86c0ad300f6d380591298bc03652e30b81f65954bbf22435812bcfd46812ab06"

mkdir -p "$DOWNLOAD_DIR/processed_data" "$EXTRACTED_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL parallel=$PARALLEL keep_dat=$KEEP_DAT"

python3 -I "$HELPER" selftest

CURL_COMMON=(--fail --silent --show-error --location --retry 10 --retry-delay 5
  --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120
  --user-agent "$UA")

fetch_small() {
  local rel="$1" expected="$2"
  local out="$DOWNLOAD_DIR/$rel"
  if [ -s "$out" ] && printf '%s  %s\n' "$expected" "$out" | sha256sum --check --status; then
    echo "cache_hit file=$rel"
    return
  fi
  rm -f "$out.part"
  curl "${CURL_COMMON[@]}" --max-filesize 1000000 --output "$out.part" "$BASE_URL/$rel"
  if ! printf '%s  %s\n' "$expected" "$out.part" | sha256sum --check --status; then
    echo "FATAL: sha256 mismatch for $rel (release changed or transfer corrupted)" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
  echo "fetched file=$rel"
}

fetch_small SHA256SUMS.txt "$SUMS_SHA256"
fetch_small RECORDS "$RECORDS_SHA256"
fetch_small LICENSE.txt "$LICENSE_SHA256"
head -n 1 "$DOWNLOAD_DIR/LICENSE.txt" | grep -q '^# ODC Attribution License (ODC-By)' \
  || { echo "FATAL: LICENSE.txt is not the ODC-By text" >&2; exit 1; }
grep -qx "$LICENSE_SHA256 LICENSE.txt" "$DOWNLOAD_DIR/SHA256SUMS.txt" \
  || { echo "FATAL: SHA256SUMS.txt does not list the pinned LICENSE.txt" >&2; exit 1; }
grep -qx "$RECORDS_SHA256 RECORDS" "$DOWNLOAD_DIR/SHA256SUMS.txt" \
  || { echo "FATAL: SHA256SUMS.txt does not list the pinned RECORDS" >&2; exit 1; }
# The pinned table must agree with the release RECORDS list and SHA256SUMS.txt.
diff <(sed 's#^processed_data/##' "$DOWNLOAD_DIR/RECORDS" | sort) <(tail -n +2 "$TABLE" | cut -f1) >/dev/null \
  || { echo "FATAL: RECORDS differs from scripts/records.tsv" >&2; exit 1; }
tail -n +2 "$TABLE" | while IFS=$'\t' read -r rec _ _ _ _ dsha _ hsha; do
  grep -qx "$dsha processed_data/$rec.dat" "$DOWNLOAD_DIR/SHA256SUMS.txt" \
    && grep -qx "$hsha processed_data/$rec.hea" "$DOWNLOAD_DIR/SHA256SUMS.txt" \
    || { echo "FATAL: pinned sha256 for $rec not in SHA256SUMS.txt" >&2; exit 1; }
done
echo "release_files_ok license=ODC-By-1.0 records=$(tail -n +2 "$TABLE" | wc -l)"

# Headers (83 x ~1 KB), one parallel curl pass, then sha256/layout check.
HCFG="$DOWNLOAD_DIR/.headers.cfg"
: > "$HCFG"
tail -n +2 "$TABLE" | while IFS=$'\t' read -r rec _ _ _ _ _ _ hsha; do
  f="$DOWNLOAD_DIR/processed_data/$rec.hea"
  if [ -s "$f" ] && printf '%s  %s\n' "$hsha" "$f" | sha256sum --check --status; then continue; fi
  printf 'url = "%s"\noutput = "%s"\n' "$BASE_URL/processed_data/$rec.hea" "$f" >> "$HCFG"
done
if [ -s "$HCFG" ]; then
  curl "${CURL_COMMON[@]}" --parallel --parallel-max 8 --max-filesize 100000 --config "$HCFG"
fi
rm -f "$HCFG"
python3 -I "$HELPER" check-headers --download-dir "$DOWNLOAD_DIR"

# One record: resumable fetch, sha256 + WFDB checks, column projection, delete.
fetch_record() {
  local rec="$1" bytes="$2"
  local dat="$DOWNLOAD_DIR/processed_data/$rec.dat"
  if [ ! -s "$dat" ] || [ "$(stat -c %s "$dat")" != "$bytes" ]; then
    curl "${CURL_COMMON[@]}" -C - --max-filesize 200000000 --output "$dat.part" \
      "$BASE_URL/processed_data/$rec.dat" || { echo "fetch_failed record=$rec curl_exit=$?"; return 1; }
    local got
    got="$(stat -c %s "$dat.part")"
    if [ "$got" != "$bytes" ]; then
      echo "size_mismatch record=$rec got=$got expected=$bytes (removing partial)"
      rm -f "$dat.part"
      return 1
    fi
    mv "$dat.part" "$dat"
  fi
  local keep=()
  [ "$KEEP_DAT" = "1" ] && keep=(--keep-dat)
  python3 -I "$HELPER" extract --record "$rec" --download-dir "$DOWNLOAD_DIR" \
    --extracted-dir "$EXTRACTED_DIR" ${keep[@]+"${keep[@]}"}
}
export -f fetch_record
export DOWNLOAD_DIR EXTRACTED_DIR HELPER BASE_URL KEEP_DAT UA

PENDING="$DOWNLOAD_DIR/.pending.tsv"
pass=0
while :; do
  python3 -I "$HELPER" pending --extracted-dir "$EXTRACTED_DIR" --out "$PENDING"
  n="$(wc -l < "$PENDING")"
  [ "$n" = "0" ] && break
  pass=$((pass + 1))
  if [ "$pass" -gt "$MAX_PASSES" ]; then
    echo "FATAL: $n records still missing or invalid after $MAX_PASSES passes" >&2
    exit 1
  fi
  echo "[$(date -Is)] pass=$pass records=$n parallel=$PARALLEL"
  rc=0
  # bash arrays cannot be exported; rebuild CURL_COMMON inside each worker.
  xargs -a "$PENDING" -P "$PARALLEL" -L 1 bash -c '
    CURL_COMMON=(--fail --silent --show-error --location --retry 10 --retry-delay 5
      --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120
      --user-agent "$UA")
    fetch_record "$1" "$2"' _ || rc=$?
  echo "[$(date -Is)] pass=$pass xargs_exit=$rc"
done
rm -f "$PENDING"

ls "$EXTRACTED_DIR/patch_ACC_dv/"*.skip >/dev/null 2>&1 && cat "$EXTRACTED_DIR/patch_ACC_dv/"*.skip
echo "[$(date -Is)] download done dataset=$DATASET_ID downloads_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1) extracted_bytes=$(du -sb "$EXTRACTED_DIR" | cut -f1)"
