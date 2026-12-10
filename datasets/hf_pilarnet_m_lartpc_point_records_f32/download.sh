#!/usr/bin/env bash
# Fetch two byte ranges of the pinned PILArNet-M validation file
# val/generic_v2_66800_v2.h5 (revision f32f36bd..., 9,343,531,083 bytes):
#   1. bytes 0-341,408,298: superblock, root group, the `point` chunk B-tree,
#      every global heap collection of chunk 0 (events 0-2087) and the chunk-0
#      reference block (ends exactly at byte 341,408,298);
#   2. bytes 9,309,950,283-9,309,962,570 (12 KB): the `point` dataset object
#      header (dataspace, vlen<float32> datatype, chunked layout, no filter)
#      and the heap holding its 'note' attribute.
# The full 9.3 GB file is never fetched. Resumption is done by hand (curl 7.x
# ignores the range end when -C - and -r are combined): each attempt asks for
# bytes=<have>-END, requires HTTP 206, and appends to the .part file.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_pilarnet_m_lartpc_point_records_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-pilarnet-download/1.0"
REVISION="f32f36bd1c17d707d0a24f0c63ec16419475c20f"
URL="https://huggingface.co/datasets/DeepLearnPhysics/PILArNet-M/resolve/$REVISION/val/generic_v2_66800_v2.h5"

PREFIX_END=341408298
PREFIX_LEN=$((PREFIX_END + 1))
TAIL_START=9309950283
TAIL_LEN=12288
TAIL_END=$((TAIL_START + TAIL_LEN - 1))
PREFIX_FILE="$DOWNLOAD_DIR/generic_v2_66800_v2.h5.bytes_0-$PREFIX_END"
TAIL_FILE="$DOWNLOAD_DIR/generic_v2_66800_v2.h5.bytes_$TAIL_START-$TAIL_END"
# SHA-256 of the two ranges, pinned from the first successful run (2026-11-30).
EXPECTED_PREFIX_SHA256="a62fec3b71af053ed29a4fd8ffea85e337dd1624760bc803e4bf9cd73ea44452"
EXPECTED_TAIL_SHA256="e8b7bdd27b58364025cec3cfbddae519e7af5d2b3a5186db18977899ba0ac7a6"
MAX_ATTEMPTS=40

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID url=$URL"

# Liveness: one-byte range GET through the HF -> CDN redirect.
curl --globoff -fsSL --max-time 60 --retry 3 --user-agent "$UA" -r 0-0 -o /dev/null "$URL" \
  || { echo "liveness check failed for $URL" >&2; exit 1; }

# fetch_range <start> <end> <final_file>: resumable, append-only range fetch.
fetch_range() {
  local start="$1" end="$2" final="$3"
  local want=$((end - start + 1))
  local part="$final.part" seg="$final.seg" hdr="$final.hdr"
  if [[ -f "$final" ]] && [[ "$(stat -c %s "$final")" = "$want" ]]; then
    echo "cache_hit file=$(basename "$final") bytes=$want"
    return 0
  fi
  rm -f "$final"
  touch "$part"
  local have attempt=0
  have="$(stat -c %s "$part")"
  if (( have > want )); then
    echo "discarding oversized partial $(basename "$part") ($have > $want)"
    : > "$part"; have=0
  fi
  while (( have < want )); do
    attempt=$((attempt + 1))
    if (( attempt > MAX_ATTEMPTS )); then
      echo "giving up on $(basename "$final") after $MAX_ATTEMPTS attempts at $have/$want bytes" >&2
      return 1
    fi
    local from=$((start + have)) remaining=$((want - have))
    echo "fetch file=$(basename "$final") range=$from-$end remaining=$remaining attempt=$attempt"
    rm -f "$seg" "$hdr"
    set +e
    curl --globoff --fail --location --silent --show-error \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize $((remaining + 1)) \
      --user-agent "$UA" -r "$from-$end" -D "$hdr" -o "$seg" "$URL"
    local rc=$?
    set -e
    local status
    status="$(grep -E '^HTTP/' "$hdr" 2>/dev/null | tail -n 1 | awk '{print $2}')"
    if [[ "$status" = "206" ]] && [[ -f "$seg" ]]; then
      local got
      got="$(stat -c %s "$seg")"
      if (( got > remaining )); then
        echo "server returned $got bytes for a $remaining-byte range" >&2
        rm -f "$seg"; return 1
      fi
      cat "$seg" >> "$part"
      have=$((have + got))
      echo "appended $got bytes (curl rc=$rc) have=$have/$want"
    else
      echo "attempt failed: curl rc=$rc http_status=${status:-none}" >&2
      if [[ "$status" = "200" ]]; then
        echo "server ignored the Range header" >&2; rm -f "$seg"; return 1
      fi
    fi
    rm -f "$seg"
    (( have < want )) && sleep 5
  done
  rm -f "$hdr"
  mv "$part" "$final"
}

# Dataset card at the pinned revision: license (YAML 'license: apache-2.0') and
# the documented (N, 8) point column layout.
CARD_FILE="$DOWNLOAD_DIR/README.md"
CARD_SHA256="ddb763d4909b370b20c94591c0dd96ceb2d3daca75899013c8450045c6ce8ae9"
curl --globoff -fsSL --max-time 120 --retry 5 --retry-delay 5 --user-agent "$UA" \
  -o "$CARD_FILE.part" "https://huggingface.co/datasets/DeepLearnPhysics/PILArNet-M/resolve/$REVISION/README.md"
[[ "$(sha256sum "$CARD_FILE.part" | awk '{print $1}')" = "$CARD_SHA256" ]] \
  || { echo "dataset card SHA-256 mismatch" >&2; exit 1; }
grep -qx 'license: apache-2.0' "$CARD_FILE.part" || { echo "dataset card lacks 'license: apache-2.0'" >&2; exit 1; }
grep -q 'Shape per event: `(N, 8)`' "$CARD_FILE.part" || { echo "dataset card lacks the (N, 8) point layout" >&2; exit 1; }
mv "$CARD_FILE.part" "$CARD_FILE"
echo "dataset card ok sha256=$CARD_SHA256"

fetch_range 0 "$PREFIX_END" "$PREFIX_FILE"
fetch_range "$TAIL_START" "$TAIL_END" "$TAIL_FILE"

[[ "$(stat -c %s "$PREFIX_FILE")" = "$PREFIX_LEN" ]] || { echo "prefix length mismatch" >&2; exit 1; }
[[ "$(stat -c %s "$TAIL_FILE")" = "$TAIL_LEN" ]] || { echo "tail length mismatch" >&2; exit 1; }

# Cheap signature checks before the structural walk.
sig="$(head -c 8 "$PREFIX_FILE" | od -An -tx1 | tr -d ' \n')"
[[ "$sig" = "894844460d0a1a0a" ]] || { echo "prefix lacks the HDF5 signature" >&2; exit 1; }
tree="$(dd if="$PREFIX_FILE" iflag=skip_bytes,count_bytes skip=39709115 count=4 status=none)"
[[ "$tree" = "TREE" ]] || { echo "no TREE signature at the point B-tree address" >&2; exit 1; }
gcol="$(dd if="$PREFIX_FILE" iflag=skip_bytes,count_bytes skip=39711211 count=4 status=none)"
[[ "$gcol" = "GCOL" ]] || { echo "no GCOL signature at event 0's heap collection" >&2; exit 1; }
gcol="$(head -c 4 "$TAIL_FILE")"
[[ "$gcol" = "GCOL" ]] || { echo "tail range does not start with the note heap collection" >&2; exit 1; }

# Structural walk: superblock/OHDR checksums, vlen<float32> dtype, no filter,
# 32-chunk B-tree, 2,088 chunk-0 refs, every GCOL signature and object size.
python3 -I -B "$RECIPE_DIR/scripts/pilarnet.py" check-download --download-dir "$DOWNLOAD_DIR"

prefix_sha="$(sha256sum "$PREFIX_FILE" | awk '{print $1}')"
tail_sha="$(sha256sum "$TAIL_FILE" | awk '{print $1}')"
echo "sha256 prefix=$prefix_sha tail=$tail_sha"
if [[ -n "$EXPECTED_PREFIX_SHA256" && "$prefix_sha" != "$EXPECTED_PREFIX_SHA256" ]]; then
  echo "prefix SHA-256 mismatch (expected $EXPECTED_PREFIX_SHA256)" >&2; exit 1
fi
if [[ -n "$EXPECTED_TAIL_SHA256" && "$tail_sha" != "$EXPECTED_TAIL_SHA256" ]]; then
  echo "tail SHA-256 mismatch (expected $EXPECTED_TAIL_SHA256)" >&2; exit 1
fi
printf '%s  %s\n%s  %s\n' "$prefix_sha" "$(basename "$PREFIX_FILE")" "$tail_sha" "$(basename "$TAIL_FILE")" \
  > "$DOWNLOAD_DIR/SHA256SUMS"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$((PREFIX_LEN + TAIL_LEN))"
