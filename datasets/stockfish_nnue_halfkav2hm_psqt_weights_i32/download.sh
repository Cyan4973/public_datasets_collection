#!/usr/bin/env bash
# Fetch only the header and the PSQT block of each pinned HalfKAv2_hm Stockfish
# NNUE network, with HTTP byte-range GETs on the commit-pinned GitHub raw / LFS
# media mirrors. Never fetches whole networks; never touches stockfishchess.org.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="stockfish_nnue_halfkav2hm_psqt_weights_i32"
COMMIT="156a8da79636dd62b7c226b39f774d9fab3b221f"   # official-stockfish/networks master, 2026-12-13
NETS_TSV="$RECIPE_DIR/scripts/nets.tsv"
HELPER="$RECIPE_DIR/scripts/nnue_psqt.py"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DL_DIR/pieces" "$DL_DIR/meta"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

python3 -I "$HELPER" selftest

CURL=(curl -fsSL --retry 8 --retry-delay 5 --retry-all-errors --connect-timeout 30
      --speed-limit 1024 --speed-time 120 -A "openzl-public-datasets/1.0")

# Range GET into a .part file; refuse anything but HTTP 206 with the exact length.
fetch_range() {  # url start end_inclusive out
  local url="$1" start="$2" end="$3" out="$4" want code got
  want=$(( end - start + 1 ))
  code=$("${CURL[@]}" --max-filesize $(( want + 4096 )) -r "$start-$end" \
         -o "$out.part" -w '%{http_code}' "$url")
  got=$(wc -c < "$out.part")
  if [ "$code" != "206" ] || [ "$got" -ne "$want" ]; then
    echo "ERROR: $url range $start-$end -> HTTP $code, $got bytes (want 206, $want)" >&2
    rm -f "$out.part"
    return 1
  fi
  mv "$out.part" "$out"
}

# License evidence (tiny plain blobs).
for f in LICENSE README.md; do
  "${CURL[@]}" -o "$DL_DIR/meta/$f.part" \
    "https://raw.githubusercontent.com/official-stockfish/networks/$COMMIT/$f"
  mv "$DL_DIR/meta/$f.part" "$DL_DIR/meta/$f"
done
grep -q "CC0 1.0 Universal" "$DL_DIR/meta/LICENSE" || { echo "ERROR: LICENSE is not CC0 1.0" >&2; exit 1; }
grep -q "CC0 license" "$DL_DIR/meta/README.md" || { echo "ERROR: README lacks CC0 statement" >&2; exit 1; }
( cd "$DL_DIR/meta" && sha256sum -c --quiet - <<'SUMS'
a2010f343487d3f7618affe54f789f5487602331c0a8d03f49e9a7c547cf0499  LICENSE
e07d5042a169d0ef0c5c714ae3e25a48e366c60c044a9cf158225b4128352309  README.md
SUMS
) || { echo "ERROR: license files differ from the pinned commit" >&2; exit 1; }

n_ok=0
n_cached=0
while read -r name url hdr_end psqt_start psqt_end; do
  hdr="$DL_DIR/pieces/$name.header.bin"
  psqt="$DL_DIR/pieces/$name.psqt.bin"
  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && [ -s "$hdr" ] && [ -s "$psqt" ] \
     && python3 -I "$HELPER" check "$NETS_TSV" "$name" "$hdr" "$psqt" > /dev/null 2>&1; then
    n_cached=$(( n_cached + 1 ))
    n_ok=$(( n_ok + 1 ))
    continue
  fi
  fetch_range "$url" 0 $(( hdr_end - 1 )) "$hdr"
  fetch_range "$url" "$psqt_start" "$psqt_end" "$psqt"
  if ! python3 -I "$HELPER" check "$NETS_TSV" "$name" "$hdr" "$psqt"; then
    echo "ERROR: semantic validation failed for $name" >&2
    rm -f "$hdr" "$psqt"
    exit 1
  fi
  n_ok=$(( n_ok + 1 ))
done < <(python3 -I "$HELPER" plan "$NETS_TSV" "$COMMIT")

n_expect=$(( $(wc -l < "$NETS_TSV") - 1 ))
if [ "$n_ok" -ne "$n_expect" ]; then
  echo "ERROR: validated $n_ok nets, expected $n_expect" >&2
  exit 1
fi
( cd "$DL_DIR" && sha256sum pieces/*.bin meta/LICENSE meta/README.md > SHA256SUMS.local )
echo "[$(date -Is)] download done dataset=$DATASET_ID nets=$n_ok cached=$n_cached bytes=$(du -sb "$DL_DIR" | cut -f1)"
