#!/usr/bin/env bash
# Download the 25 pinned LightCone0_pid_Step0460.asdf files (one per
# AbacusSummit_base_c000_ph000..ph024 box, 7.05-12.39 MB each, 239,325,368
# bytes total) from the DESI public cosmosim portal, plus the DESI license page.
# Each file must match its pinned size, Last-Modified and the publisher's
# POSIX cksum CRC (lightcones/pid/checksums.crc32), and must decode (ASDF tree
# -> single 'blsc' block -> blosc1/zstd/bit-shuffle, typesize 8) to
# uint64[n_values] whose MD5 equals the pinned ASDF block checksum, with every
# packedpid word obeying the abacusutils bit layout (lattice indices < 6912,
# bits 15/31/47/59-63 zero, tagged bit present, spread density codes).
# Invalid files are deleted and the run fails.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="desi_abacussummit_base_lightcone_packedpid_u64"
PINS="$RECIPE_DIR/sources.tsv"
HELPER="$RECIPE_DIR/scripts/abacus_pid.py"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-abacussummit/1.0"
LICENSE_URL="https://data.desi.lbl.gov/doc/acknowledgments/"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$HELPER" selftest

# License evidence: the DESI portal license page must still grant CC BY 4.0.
license_page="$DOWNLOAD_DIR/acknowledgments.html"
curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --max-filesize 2000000 \
  --user-agent "$UA" -o "$license_page.part" "$LICENSE_URL"
mv "$license_page.part" "$license_page"
if ! sed 's/<[^>]*>//g' "$license_page" | tr -s ' \n' ' ' | grep -q 'licensed under the Creative Commons Attribution 4.0 International License'; then
  echo "FATAL: DESI license page no longer states CC BY 4.0" >&2
  exit 1
fi
echo "license_ok url=$LICENSE_URL"

# Liveness: one-byte range GET against the first pinned file.
first_url="$(awk -F'\t' 'NR==2{print $2}' "$PINS")"
probe_code="$(curl -sS -L --max-time 60 -r 0-0 -o /dev/null -w '%{http_code}' --user-agent "$UA" "$first_url" || true)"
if [ "$probe_code" != "206" ] && [ "$probe_code" != "200" ]; then
  echo "FATAL: liveness probe returned http=$probe_code for $first_url" >&2
  exit 1
fi

crc_ok() {  # path expected_crc expected_bytes
  local got
  got="$(cksum "$1" | awk '{print $1" "$2}')"
  [ "$got" = "$2 $3" ]
}

files=0
total=0
while IFS=$'\t' read -r -u 3 box url file_bytes last_modified crc tree_bytes n_values alloc used block_md5 full_step redshift scale cdist; do
  [ "$box" = "box" ] && continue
  out="$DOWNLOAD_DIR/${box}_LightCone0_pid_Step0460.asdf"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$file_bytes" ] && crc_ok "$out" "$crc" "$file_bytes" && \
     python3 -I -B "$HELPER" validate --path "$out" --n "$n_values" --md5 "$block_md5" > /dev/null 2>&1; then
    echo "have box=$box bytes=$file_bytes"
  else
    rm -f "$out"
    # Same upstream object as pinned: size and Last-Modified must match.
    head="$(curl -fsSIL --retry 5 --retry-delay 3 --max-time 60 --user-agent "$UA" "$url" | tr -d '\r')"
    live_bytes="$(printf '%s\n' "$head" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
    live_modified="$(printf '%s\n' "$head" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
    if [ "$live_bytes" != "$file_bytes" ] || [ "$live_modified" != "$last_modified" ]; then
      echo "FATAL: $url changed: bytes=$live_bytes (pinned $file_bytes) last-modified=$live_modified (pinned $last_modified)" >&2
      exit 1
    fi
    part="$out.part"
    for attempt in 1 2 3 4 5; do
      have=0
      [ -f "$part" ] && have="$(stat -c %s "$part")"
      if [ "$have" -gt "$file_bytes" ]; then rm -f "$part"; have=0; fi
      [ "$have" = "$file_bytes" ] && break
      curl -fL -C - --retry 10 --retry-delay 5 --connect-timeout 60 \
        --speed-limit 1024 --speed-time 120 --max-filesize $((file_bytes + 1)) \
        --user-agent "$UA" -o "$part" "$url" || echo "warn: curl attempt=$attempt failed for $url" >&2
      have=0
      [ -f "$part" ] && have="$(stat -c %s "$part")"
      [ "$have" = "$file_bytes" ] && break
      sleep $((attempt * 5))
    done
    if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" != "$file_bytes" ]; then
      echo "FATAL: incomplete download $url" >&2
      exit 1
    fi
    if ! crc_ok "$part" "$crc" "$file_bytes"; then
      rm -f "$part"
      echo "FATAL: $box POSIX cksum differs from publisher checksums.crc32 value $crc" >&2
      exit 1
    fi
    if ! res="$(python3 -I -B "$HELPER" validate --path "$part" --n "$n_values" --md5 "$block_md5")"; then
      rm -f "$part"
      echo "FATAL: $box failed ASDF/blosc/MD5 validation" >&2
      exit 1
    fi
    mv "$part" "$out"
    echo "valid box=$box bytes=$file_bytes cksum=$crc $res"
  fi
  files=$((files + 1))
  total=$((total + file_bytes))
done 3< "$PINS"

expected=$(($(wc -l < "$PINS") - 1))
if [ "$files" != "$expected" ] || [ "$expected" != 25 ]; then
  echo "FATAL: validated $files files, expected $expected (25)" >&2
  exit 1
fi
echo "download_ok files=$files bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
