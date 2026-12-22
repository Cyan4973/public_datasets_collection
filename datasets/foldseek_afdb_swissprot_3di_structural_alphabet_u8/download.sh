#!/usr/bin/env bash
# Fetch the pinned Foldseek AFDB Swiss-Prot database tarball (one resource),
# check its exact size and sha256, then stream it ('r|gz') and keep only the
# six MMseqs members this recipe uses (afdb_swissprot_ss + .index + .dbtype,
# afdb_swissprot.index + .dbtype, afdb_swissprot.lookup), each checked against
# a pinned size and sha256. The _ca/_h/aa/_taxonomy/_mapping members are never
# written to disk.
#
# - Resumable: curl -C - into a .part file, stall-based abort
#   (--speed-limit/--speed-time), no hard --max-time.
# - The Cloudflare front end sometimes ignores Range on a cache MISS and answers
#   200 with the full body; curl then exits 33/36 on resume. The .part file is
#   discarded and the transfer restarts from byte 0 in that case.
# - Once the members are extracted and verified, the tarball is deleted
#   (KEEP_TARBALL=1 keeps it). A re-run with verified members is a no-op.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="foldseek_afdb_swissprot_3di_structural_alphabet_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MEMBER_DIR="$DOWNLOAD_DIR/members"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
URL="https://foldseek.steineggerlab.workers.dev/afdb_swissprot.tar.gz"
TARBALL="$DOWNLOAD_DIR/afdb_swissprot.tar.gz"
EXPECTED_BYTES=1557648318
EXPECTED_SHA256="2ae623b90e74ab8a42b6840f61f2ed3edfa2d4e006e04d6afa0eec5284c73d35"
EXPECTED_ETAG='"8df3daa78179a1e5911701eb2b97e7d3-186"'
EXPECTED_LASTMOD="Tue, 07 Oct 2025 11:39:42 GMT"
UA="openzl-public-datasets-foldseek-3di/1.0"
PY="python3 -I $RECIPE_DIR/scripts/foldseek_3di.py"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

if [[ -f "$MEMBER_DIR/.verified" ]]; then
  echo "members already extracted and verified; re-checking pinned sha256 values"
  if $PY verify-members --out-dir "$MEMBER_DIR"; then
    echo "[$(date -Is)] download done (cached) dataset=$DATASET_ID"
    exit 0
  fi
  rm -f "$MEMBER_DIR/.verified"
fi

# Pinned upstream identity (HEAD): size, etag and last-modified must match.
hdr="$(curl -sS -I -L --max-time 60 --retry 5 --retry-delay 5 --user-agent "$UA" "$URL" | tr -d '\r')"
len="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
etag="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}')"
lastmod="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
echo "upstream content-length=$len etag=$etag last-modified=$lastmod"
[[ "$len" = "$EXPECTED_BYTES" ]] || { echo "upstream size changed: $len != $EXPECTED_BYTES" >&2; exit 1; }
[[ "$etag" = "$EXPECTED_ETAG" ]] || { echo "upstream etag changed: $etag" >&2; exit 1; }
[[ "$lastmod" = "$EXPECTED_LASTMOD" ]] || { echo "upstream last-modified changed: $lastmod" >&2; exit 1; }

if [[ ! -f "$TARBALL" ]]; then
  part="$TARBALL.part"
  for attempt in $(seq 1 12); do
    have=0; [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > EXPECTED_BYTES )); then rm -f "$part"; have=0; fi
    (( have == EXPECTED_BYTES )) && break
    echo "[$(date -Is)] transfer attempt=$attempt resume_from=$have"
    rc=0
    curl -fL -C - --retry 10 --retry-delay 5 --connect-timeout 60 \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      -o "$part" "$URL" || rc=$?
    if (( rc == 0 )); then
      continue
    elif (( rc == 33 || rc == 36 )); then
      echo "server refused to resume (curl rc=$rc); restarting from byte 0" >&2
      rm -f "$part"
    else
      echo "curl rc=$rc; retrying after pause" >&2
      sleep $(( attempt * 20 ))
    fi
  done
  have=0; [[ -f "$part" ]] && have="$(stat -c %s "$part")"
  [[ "$have" = "$EXPECTED_BYTES" ]] || { echo "transfer incomplete: $have of $EXPECTED_BYTES bytes" >&2; exit 1; }
  got="$(sha256sum "$part" | awk '{print $1}')"
  if [[ "$got" != "$EXPECTED_SHA256" ]]; then
    echo "sha256 mismatch: $got != $EXPECTED_SHA256; discarding" >&2
    rm -f "$part"; exit 1
  fi
  mv "$part" "$TARBALL"
fi
[[ "$(stat -c %s "$TARBALL")" = "$EXPECTED_BYTES" ]] || { echo "tarball size mismatch" >&2; exit 1; }
echo "tarball ok bytes=$EXPECTED_BYTES sha256=$EXPECTED_SHA256"

# Stream the tarball; write only the pinned members; semantic validation of the
# MMseqs database (dbtype 0, _ss index == aa index, contiguous '\n\0'-terminated
# entries, lookup names AF-<acc>-F1-model_v6) runs inside 'extract'.
$PY extract --tarball "$TARBALL" --out-dir "$MEMBER_DIR"
$PY verify-members --out-dir "$MEMBER_DIR"
: > "$MEMBER_DIR/.verified"

if [[ "${KEEP_TARBALL:-0}" != "1" ]]; then
  rm -f "$TARBALL"
  echo "tarball removed after verified extraction (KEEP_TARBALL=1 keeps it)"
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID members=$(du -sb "$MEMBER_DIR" | awk '{print $1}') bytes"
