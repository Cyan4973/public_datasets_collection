#!/usr/bin/env bash
# Fetch only the 22 raw TofDaq .h5 members of the NIST mds2-3299 explosives zip
# (3,165,366,716 B) by HTTP range requests, plus readme.txt, the published zip
# .sha256 and the zip's last 64 KiB (end-of-central-directory + central
# directory). Every member is pinned in scripts/members.tsv (local-header and
# data offsets, compressed/uncompressed size, CRC-32); the live central
# directory and each local header are re-checked against the pins, and each
# downloaded raw-deflate payload is inflated in memory (not written out) to
# confirm its size, CRC-32, Tofwerk userblock and HDF5 superblock.
# Resumable: partial payloads are kept as .part files and continued from their
# current length with explicit byte ranges.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_mds2_3299_tofwerk_tdbdi_tof_ms_spectrum_intensity_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MEMBER_DIR="$DOWNLOAD_DIR/members"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PINS="$RECIPE_DIR/scripts/members.tsv"
ZIPCHECK="$RECIPE_DIR/scripts/zipcheck.py"
UA="openzl-public-datasets-nist-mds2-3299-download/1.0"

BASE="https://data.nist.gov/od/ds/ark:/88434/mds2-3299"
ZIP_URL="$BASE/TD-DBDI-MS%20Explosives%20NIST%20Data%20Publication.zip"
SHA_URL="$ZIP_URL.sha256"
README_URL="$BASE/readme.txt"
ZIP_SIZE=3165366716
ZIP_SHA256="8a52142ebbc98ee228a9ceacd4836a661d5d77caa5826976ee142cd96b18f1cb"
SHA_FILE_SHA256="ff9a307f93333594df57b757ec6023ee95b57715a0ee0bf95f52540b88d95502"
README_SHA256="6c4a482f3350a1aba197222182986c8273b68898553dc7328b68017dd1af8908"
TAIL_LEN=65536
TAIL_START=$((ZIP_SIZE - TAIL_LEN))
EXPECTED_MEMBERS=22
EXPECTED_MEMBER_BYTES=2745186525

mkdir -p "$DOWNLOAD_DIR" "$MEMBER_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Liveness: one-byte range GET on the zip (follows any cache redirect).
curl --globoff -fsSL --max-time 60 --retry 3 --user-agent "$UA" -r 0-0 -o /dev/null "$ZIP_URL" \
  || { echo "liveness check failed for $ZIP_URL" >&2; exit 1; }

# fetch_small <url> <out> <sha256>
fetch_small() {
  local url="$1" out="$2" sha="$3"
  if [[ -f "$out" ]] && [[ "$(sha256sum "$out" | awk '{print $1}')" = "$sha" ]]; then
    echo "cache_hit $(basename "$out")"
    return
  fi
  curl --globoff -fsSL --max-time 300 --retry 5 --retry-delay 5 --retry-all-errors \
    --user-agent "$UA" -o "$out.tmp" "$url"
  local got
  got="$(sha256sum "$out.tmp" | awk '{print $1}')"
  [[ "$got" = "$sha" ]] || { echo "SHA-256 mismatch for $url: $got" >&2; rm -f "$out.tmp"; exit 1; }
  mv "$out.tmp" "$out"
  echo "fetched $(basename "$out")"
}

# fetch_range <url> <start> <length> <out>: exact byte range, resumable, 206 only.
fetch_range() {
  local url="$1" start="$2" len="$3" out="$4"
  local part="$out.part" seg="$out.seg" attempt have code
  if [[ -f "$out" ]] && [[ "$(stat -c %s "$out")" = "$len" ]]; then
    return
  fi
  rm -f "$out" "$seg"
  for attempt in $(seq 1 30); do
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > len )); then
      echo "oversized partial $part ($have > $len); restarting" >&2
      rm -f "$part"
      have=0
    fi
    (( have == len )) && break
    code="$(curl --globoff --location --silent --show-error \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --max-filesize $((len - have + 1)) --user-agent "$UA" \
      -r "$((start + have))-$((start + len - 1))" -o "$seg" -w '%{http_code}' "$url" || true)"
    # Only a 206 body is a continuation of the requested range; a body cut
    # short by a stall is still a correct prefix and is kept for the next try.
    if [[ "$code" = "206" ]] && [[ -s "$seg" ]] && (( have + $(stat -c %s "$seg") <= len )); then
      cat "$seg" >> "$part"
    fi
    rm -f "$seg"
    have="$(stat -c %s "$part" 2>/dev/null || echo 0)"
    if (( have != len )); then
      echo "range attempt $attempt for $(basename "$out"): http=$code, $have of $len bytes; retrying" >&2
      sleep 5
    fi
  done
  have="$(stat -c %s "$part" 2>/dev/null || echo 0)"
  [[ "$have" = "$len" ]] || { echo "could not fetch $(basename "$out"): $have of $len bytes" >&2; exit 1; }
  mv "$part" "$out"
}

fetch_small "$README_URL" "$DOWNLOAD_DIR/readme.txt" "$README_SHA256"
grep -q "mds2-3299" "$DOWNLOAD_DIR/readme.txt" || { echo "readme does not mention mds2-3299" >&2; exit 1; }
fetch_small "$SHA_URL" "$DOWNLOAD_DIR/zip.sha256" "$SHA_FILE_SHA256"
[[ "$(head -c 64 "$DOWNLOAD_DIR/zip.sha256")" = "$ZIP_SHA256" ]] \
  || { echo "published zip SHA-256 changed" >&2; exit 1; }

TAIL="$DOWNLOAD_DIR/zip_tail_${TAIL_START}.bin"
rm -f "$TAIL"  # always re-read the live central directory
fetch_range "$ZIP_URL" "$TAIL_START" "$TAIL_LEN" "$TAIL"
python3 -I -B "$ZIPCHECK" cd "$TAIL" "$TAIL_START" "$PINS"

count=0
total=0
while IFS=$'\t' read -r stem lho data_off csize usize crc zip_name; do
  lfh="$MEMBER_DIR/$stem.lfh"
  payload="$MEMBER_DIR/$stem.h5.deflate"
  rm -f "$lfh"
  fetch_range "$ZIP_URL" "$lho" "$((data_off - lho))" "$lfh"
  python3 -I -B "$ZIPCHECK" lfh "$lfh" "$stem" "$PINS"
  echo "[$(date -Is)] member $stem compressed=$csize crc32=$crc"
  fetch_range "$ZIP_URL" "$data_off" "$csize" "$payload"
  if ! python3 -I -B "$ZIPCHECK" member "$payload" "$stem" "$PINS"; then
    echo "invalid payload for $stem; removing it" >&2
    rm -f "$payload"
    exit 1
  fi
  count=$((count + 1))
  total=$((total + csize))
done < <(tail -n +2 "$PINS")

[[ "$count" = "$EXPECTED_MEMBERS" ]] || { echo "unexpected member count $count" >&2; exit 1; }
[[ "$total" = "$EXPECTED_MEMBER_BYTES" ]] || { echo "unexpected member bytes $total" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID members=$count member_bytes=$total"
