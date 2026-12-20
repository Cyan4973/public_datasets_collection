#!/usr/bin/env bash
# Fetch, by HTTP range requests against the pinned SuperTuxKart asset zip
# (github.com/supertuxkart/stk-assets-mobile release 1.5, stk-assets.zip,
# 228,773,938 bytes), only:
#   1. the central directory + EOCD (bytes 228,299,738..end, 474,200 bytes),
#      sha256-pinned, so every member's offset, size and CRC-32 is pinned too;
#   2. every */licenses.txt member (139 DEP-5 copyright files, ~56 KB);
#   3. the .spm meshes selected by scripts/mesh_selection.py from (1)+(2):
#      tracks/ and library/ meshes >= 16,000 bytes whose own directory's
#      licenses.txt Files: paragraph names CC BY-SA / CC BY / CC0 / public
#      domain, or matched by no Files: paragraph and covered by a permitted
#      header-paragraph License (226 members, ~33.1 MB compressed).
# Each member: range GET of local header + name + 1 KiB slack + compressed
# bytes; the local header (name, method, extra length) is re-read, the member
# is inflated (raw deflate) or copied (stored), and size + CRC-32 must match
# the central directory.  Meshes must also start with the "SP" magic.  The
# whole zip is never fetched.  Re-runs skip members that already validate.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="supertuxkart_spm_track_mesh_texcoord_u_f16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MEMBER_DIR="$DOWNLOAD_DIR/members"
SCRATCH="$DOWNLOAD_DIR/scratch"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
URL="https://github.com/supertuxkart/stk-assets-mobile/releases/download/1.5/stk-assets.zip"
ZIP_SIZE=228773938
CD_OFFSET=228299738
EXPECTED_LICENSES=139
EXPECTED_SELECTED=226
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
ZIPPY=(python3 -I "$RECIPE_DIR/scripts/stkzip.py")
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$MEMBER_DIR" "$SCRATCH" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

CURL=(curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 5
      --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# range_get START END OUT: fetch bytes [START, END] of the zip, insist on exact length.
range_get() {
  local start="$1" end="$2" out="$3" attempt
  local want=$((end - start + 1))
  for attempt in 1 2 3 4 5; do
    rm -f "$out"
    if "${CURL[@]}" --range "$start-$end" --output "$out" "$URL"; then
      if [[ "$(stat -c %s "$out")" == "$want" ]]; then
        return 0
      fi
      echo "range length mismatch attempt=$attempt range=$start-$end got=$(stat -c %s "$out") want=$want" >&2
    else
      echo "range curl failed attempt=$attempt range=$start-$end" >&2
    fi
    sleep $((attempt * 5))
  done
  echo "FATAL: could not fetch range $start-$end" >&2
  return 1
}

# fetch_member NAME START END: range GET + local-header/CRC validation into MEMBER_DIR.
fetch_member() {
  local name="$1" start="$2" end="$3"
  local out="$MEMBER_DIR/$name"
  if [[ -f "$out" ]] && "${ZIPPY[@]}" check "$DOWNLOAD_DIR/entries.json" "$name" "$out"; then
    reused=$((reused + 1))
    return 0
  fi
  mkdir -p "$(dirname "$out")"
  range_get "$start" "$end" "$SCRATCH/slab.bin"
  "${ZIPPY[@]}" extract "$SCRATCH/slab.bin" "$DOWNLOAD_DIR/entries.json" "$name" "$SCRATCH/member.bin"
  mv "$SCRATCH/member.bin" "$out"
  fetched=$((fetched + 1))
  fetched_bytes=$((fetched_bytes + end - start + 1))
}

# -------------------------------------------------------- central directory
TAIL="$DOWNLOAD_DIR/zip_tail_cd_eocd.bin"
if [[ ! -f "$TAIL" ]] || ! "${ZIPPY[@]}" cd "$TAIL" "$DOWNLOAD_DIR/entries.json"; then
  range_get "$CD_OFFSET" "$((ZIP_SIZE - 1))" "$SCRATCH/tail.bin"
  "${ZIPPY[@]}" cd "$SCRATCH/tail.bin" "$DOWNLOAD_DIR/entries.json"
  mv "$SCRATCH/tail.bin" "$TAIL"
fi

# ------------------------------------------------------------ licenses.txt
fetched=0; reused=0; fetched_bytes=0
"${ZIPPY[@]}" list "$DOWNLOAD_DIR/entries.json" licenses > "$SCRATCH/licenses.list"
n_lic="$(wc -l < "$SCRATCH/licenses.list")"
[[ "$n_lic" == "$EXPECTED_LICENSES" ]] || { echo "FATAL: $n_lic licenses.txt members, expected $EXPECTED_LICENSES" >&2; exit 1; }
while IFS=$'\t' read -r -u 3 name start end; do
  fetch_member "$name" "$start" "$end"
done 3< "$SCRATCH/licenses.list"
echo "[$(date -Is)] licenses.txt: $n_lic members (fetched=$fetched reused=$reused)"
grep -q '^Format: https://.*debian.org/doc/packaging-manuals/copyright-format/1.0/' \
  "$MEMBER_DIR/tracks/lighthouse/licenses.txt" || { echo "FATAL: lighthouse licenses.txt is not DEP-5" >&2; exit 1; }

# --------------------------------------------------------------- selection
python3 -I "$RECIPE_DIR/scripts/mesh_selection.py" "$DOWNLOAD_DIR/entries.json" "$MEMBER_DIR" \
  "$DOWNLOAD_DIR/selection.tsv" "$DOWNLOAD_DIR/selection_rejected.tsv"
n_sel=$(($(wc -l < "$DOWNLOAD_DIR/selection.tsv") - 1))
[[ "$n_sel" == "$EXPECTED_SELECTED" ]] || { echo "FATAL: selected $n_sel meshes, expected $EXPECTED_SELECTED" >&2; exit 1; }

# ------------------------------------------------------------------ meshes
fetched=0; reused=0; fetched_bytes=0; i=0
"${ZIPPY[@]}" list "$DOWNLOAD_DIR/entries.json" "$DOWNLOAD_DIR/selection.tsv" > "$SCRATCH/meshes.list"
while IFS=$'\t' read -r -u 3 name start end; do
  i=$((i + 1))
  fetch_member "$name" "$start" "$end"
  [[ "$(head -c 2 "$MEMBER_DIR/$name")" == "SP" ]] || { echo "FATAL: $name lacks the SP magic" >&2; exit 1; }
  if (( i % 25 == 0 )); then
    echo "[$(date -Is)] meshes $i/$n_sel (fetched=$fetched reused=$reused bytes=$fetched_bytes)"
  fi
done 3< "$SCRATCH/meshes.list"

n_spm="$(find "$MEMBER_DIR" -name '*.spm' -type f | wc -l)"
[[ "$n_spm" == "$EXPECTED_SELECTED" ]] || { echo "FATAL: $n_spm .spm files on disk, expected $EXPECTED_SELECTED (stray files?)" >&2; exit 1; }
rm -rf "$SCRATCH"
echo "[$(date -Is)] download done dataset=$DATASET_ID meshes=$n_sel fetched=$fetched reused=$reused range_bytes=$fetched_bytes member_bytes=$(du -sb "$MEMBER_DIR" | cut -f1)"
