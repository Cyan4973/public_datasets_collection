#!/usr/bin/env bash
# Download the pinned Rfam 15.2 resources for
# ebi_rfam152_full_region_cmsearch_hit_evalue_f64.
#
# Resources (all from the immutable Rfam 15.2 release directory on EMBL-EBI):
#   Rfam.full_region.gz             122,175,133 bytes (one TSV, all family hits)
#   database_files/family.txt.gz        406,386 bytes (family table, num_full)
#   COPYING                                 601 bytes (CC0 licence statement)
#
# The proxy used by the pipeline intermittently answers HTTPS CONNECT to
# ftp.ebi.ac.uk with 503, so plain http:// is tried first and https:// is the
# fallback. Payload integrity is enforced by exact size + SHA-256, gzip
# integrity and an exact TSV header check, so the transport does not matter.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ebi_rfam152_full_region_cmsearch_hit_evalue_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-rfam-evalue/1.0"

REL_PATH="pub/databases/Rfam/15.2"
MIRRORS=("http://ftp.ebi.ac.uk/$REL_PATH" "https://ftp.ebi.ac.uk/$REL_PATH")

FULL_REGION_NAME="Rfam.full_region.gz"
FULL_REGION_BYTES=122175133
# SHA-256 of Rfam.full_region.gz. No checksum is published upstream; this
# digest was pinned from the first validated download (2026-12-22). A file
# with a different digest is rejected.
FULL_REGION_SHA256="e398aa5dc45bc95c5bd8023a085278f1a0d1fc04649f95f1b3e891c1645404fd"

FAMILY_NAME="family.txt.gz"
FAMILY_BYTES=406386
FAMILY_SHA256="e38f47279ab8dcbafe405f58b197c8068c13cdbdaedd9451afefeb37bc692423"

COPYING_NAME="COPYING"
COPYING_BYTES=601
COPYING_SHA256="7ec9566c7f629a8c8b9308e74ff9ec4778715b367fe04c1f6e10224c77f9a90a"

EXPECTED_HEADER=$'rfam_acc\trfamseq_acc\tseq_start\tseq_end\tbit_score\tevalue_score\tcm_start\tcm_end\ttruncated\ttype'

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

file_size() { wc -c < "$1" | tr -d ' '; }

check_exact() {
  # check_exact <path> <bytes> <sha256-or-empty>
  local path="$1" bytes="$2" sha="$3" actual
  [ -f "$path" ] || return 1
  actual="$(file_size "$path")"
  [ "$actual" = "$bytes" ] || return 1
  if [ -n "$sha" ]; then
    printf '%s  %s\n' "$sha" "$path" | sha256sum --check --status || return 1
  fi
  return 0
}

fetch() {
  # fetch <relative path under release> <output> <bytes> <sha256-or-empty>
  local rel="$1" out="$2" bytes="$3" sha="$4" base part have
  if check_exact "$out" "$bytes" "$sha"; then
    echo "cache_hit path=$out bytes=$bytes"
    return 0
  fi
  if [ -f "$out" ]; then
    echo "existing $out fails size/checksum; moving aside to resume from .part"
    mv -f "$out" "$out.part"
  fi
  part="$out.part"
  for base in "${MIRRORS[@]}"; do
    if [ -f "$part" ]; then
      have="$(file_size "$part")"
      if [ "$have" -gt "$bytes" ]; then
        echo "partial file larger than expected ($have > $bytes); discarding"
        rm -f "$part"
      fi
    fi
    echo "fetching url=$base/$rel expected_bytes=$bytes"
    if curl --fail --location --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$base/$rel"; then
      if [ "$(file_size "$part")" = "$bytes" ]; then
        break
      fi
      echo "size after transfer is $(file_size "$part"), expected $bytes; trying next mirror"
    else
      echo "curl failed for $base/$rel; trying next mirror"
    fi
  done
  if ! check_exact "$part" "$bytes" "$sha"; then
    echo "FATAL: $rel failed size/SHA-256 validation (bytes=$( [ -f "$part" ] && file_size "$part" || echo missing ))" >&2
    if [ -f "$part" ] && [ "$(file_size "$part")" = "$bytes" ]; then
      rm -f "$part"
    fi
    exit 1
  fi
  mv -f "$part" "$out"
  echo "fetched path=$out bytes=$bytes"
}

fetch "$COPYING_NAME" "$DOWNLOAD_DIR/$COPYING_NAME" "$COPYING_BYTES" "$COPYING_SHA256"
fetch "database_files/$FAMILY_NAME" "$DOWNLOAD_DIR/$FAMILY_NAME" "$FAMILY_BYTES" "$FAMILY_SHA256"
fetch "$FULL_REGION_NAME" "$DOWNLOAD_DIR/$FULL_REGION_NAME" "$FULL_REGION_BYTES" "$FULL_REGION_SHA256"

# --- semantic validation -----------------------------------------------------
grep -q 'Rfam version 15.2' "$DOWNLOAD_DIR/$COPYING_NAME" || { echo "FATAL: COPYING does not name Rfam 15.2" >&2; exit 1; }
grep -q 'Creative Commons Zero ("CC0")' "$DOWNLOAD_DIR/$COPYING_NAME" || { echo "FATAL: COPYING lacks the CC0 grant" >&2; exit 1; }
echo "license_ok=CC0-1.0"

gzip -t "$DOWNLOAD_DIR/$FAMILY_NAME"
fam_lines="$(gzip -dc "$DOWNLOAD_DIR/$FAMILY_NAME" | wc -l | tr -d ' ')"
[ "$fam_lines" = "4336" ] || { echo "FATAL: family.txt has $fam_lines lines, expected 4336" >&2; exit 1; }
echo "family_table_ok lines=$fam_lines"

gzip -t "$DOWNLOAD_DIR/$FULL_REGION_NAME"
header="$(gzip -dc "$DOWNLOAD_DIR/$FULL_REGION_NAME" | head -n 1 || true)"
if [ "$header" != "$EXPECTED_HEADER" ]; then
  echo "FATAL: unexpected Rfam.full_region header: $header" >&2
  exit 1
fi
echo "full_region_header_ok"

actual_sha="$(sha256sum "$DOWNLOAD_DIR/$FULL_REGION_NAME" | cut -d' ' -f1)"
printf '%s  %s\n' "$actual_sha" "$FULL_REGION_NAME" > "$DOWNLOAD_DIR/$FULL_REGION_NAME.sha256"
if [ -z "$FULL_REGION_SHA256" ]; then
  echo "WARNING: full_region sha256 not pinned yet; computed sha256=$actual_sha"
else
  echo "full_region_sha256_ok sha256=$actual_sha"
fi

echo "[$(date -Is)] download done dataset=$DATASET_ID"
