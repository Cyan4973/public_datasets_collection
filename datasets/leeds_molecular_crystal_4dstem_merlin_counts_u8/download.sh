#!/usr/bin/env bash
# Download byte-range prefixes of the 16 native-geometry specimen scans of the
# Leeds "Molecular Crystals 4D-STEM Dataset" (doi:10.5518/1589, CC BY 4.0),
# never the whole zips.
#
# Resources (all anonymous, https://archive.researchdata.leeds.ac.uk/1371/):
#   * 8/README_Pham_2024.txt (sha256-pinned; license + methods evidence)
#   * the landing page (grep for the per-file CC BY 4.0 statement)
#   * for 3 zips (anthracene, p-terphenyl, wax): the last 64 KiB -> EOCD and
#     central directory, which must match sources.tsv exactly (member names,
#     local header offsets, sizes, CRC-32)
#   * for each of the 16 *_binned2.hdf5 members in sources.tsv: the bytes
#     [local_header_offset, local_header_offset + N) of its zip, i.e. the zip
#     local header plus the first part of the member's deflate stream.  N grows
#     in deterministic steps (15% of the member + 4 MiB, then +max(8 MiB, 3%))
#     until scripts/prefix.py confirms that the inflated HDF5 prefix holds the
#     dataset header, the B-tree leaf chain through chunk-row nav_y=32 and all
#     64 chunks of that row, each inflating to exactly 2*4*257*257 bytes.
#     When sources.tsv pins prefix_bytes/prefix_sha256, exactly that range is
#     fetched and checked.
#   The theophylline zip and the Au cross-grating / MoO3 calibration zips and
#   TIFF dose series are not fetched (see README.md).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="leeds_molecular_crystal_4dstem_merlin_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
PREFIX_DIR="$DOWNLOAD_DIR/prefixes"
TAIL_DIR="$DOWNLOAD_DIR/zip_tails"
SCRATCH="$DOWNLOAD_DIR/scratch"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
BASE="https://archive.researchdata.leeds.ac.uk/1371"
README_URL="$BASE/8/README_Pham_2024.txt"
README_SHA256="9248565733dd432b7f74476af3c6f4e678802eae300a344595248d1b1a845b98"
EXPECTED_SCANS=16
TAIL_BYTES=65536
MAX_TOTAL_BYTES=3500000000
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
export PYTHONDONTWRITEBYTECODE=1
PY=(python3 -I "$RECIPE_DIR/scripts/prefix.py")

mkdir -p "$PREFIX_DIR" "$TAIL_DIR" "$SCRATCH" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

CURL=(curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 5
      --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# range_get URL START END OUT ZIPSIZE: fetch bytes [START, END], insist on the
# exact length and on a Content-Range whose total equals the pinned zip size.
range_get() {
  local url="$1" start="$2" end="$3" out="$4" zsize="$5" attempt cr
  local want=$((end - start + 1))
  for attempt in 1 2 3 4 5; do
    rm -f "$out" "$out.hdr"
    if "${CURL[@]}" --max-filesize $((want + 1)) --range "$start-$end" --dump-header "$out.hdr" --output "$out" "$url"; then
      cr="$(grep -i '^content-range:' "$out.hdr" | tail -n 1 | tr -d '\r' || true)"
      if [[ "$(stat -c %s "$out")" == "$want" && "$cr" =~ bytes\ $start-$end/$zsize$ ]]; then
        rm -f "$out.hdr"
        return 0
      fi
      echo "range mismatch attempt=$attempt url=$url range=$start-$end got=$(stat -c %s "$out") want=$want content-range='$cr'" >&2
    else
      echo "range curl failed attempt=$attempt url=$url range=$start-$end" >&2
    fi
    sleep $((attempt * 5))
  done
  echo "FATAL: could not fetch range $start-$end of $url" >&2
  return 1
}

# ------------------------------------------------------------ license evidence
readme="$DOWNLOAD_DIR/README_Pham_2024.txt"
if ! { [[ -f "$readme" ]] && echo "$README_SHA256  $readme" | sha256sum -c --status -; }; then
  rm -f "$readme.part"
  "${CURL[@]}" --max-filesize 100000 --output "$readme.part" "$README_URL"
  echo "$README_SHA256  $readme.part" | sha256sum -c --status - || {
    echo "FATAL: README sha256 mismatch (got $(sha256sum "$readme.part" | cut -c1-64))" >&2; exit 1; }
  mv "$readme.part" "$readme"
fi
grep -qF 'this dataset is licensed under a Creative Commons Attribution 4.0 International Licence' "$readme" \
  || { echo "FATAL: README lacks the CC BY 4.0 statement" >&2; exit 1; }
grep -qF '4-chip Merlin/Medipix pixelated electron counting STEM detector' "$readme" \
  || { echo "FATAL: README lacks the detector description" >&2; exit 1; }
landing="$DOWNLOAD_DIR/landing_page.html"
"${CURL[@]}" --max-filesize 2000000 --output "$landing.part" "$BASE/"
n_cc="$(grep -oF 'Creative Commons Attribution 4.0 International (CC BY 4.0)' "$landing.part" | wc -l)"
grep -qF '10.5518/1589' "$landing.part" || { echo "FATAL: landing page lacks doi:10.5518/1589" >&2; exit 1; }
(( n_cc >= 4 )) || { echo "FATAL: landing page shows $n_cc CC BY 4.0 file licenses (< 4)" >&2; exit 1; }
mv "$landing.part" "$landing"
echo "license evidence ok: README sha256=$README_SHA256; landing page lists CC BY 4.0 on $n_cc files"

# -------------------------------------------------------- central directories
hdr_expect="scan_id	specimen	session	zip_key	zip_url	zip_size	cd_offset	cd_size	member_name	local_header_offset	compressed_size	uncompressed_size	crc32	prefix_bytes	prefix_sha256"
[[ "$(head -n 1 "$SOURCES")" == "$hdr_expect" ]] || { echo "FATAL: sources.tsv header changed" >&2; exit 1; }
while IFS=$'\t' read -r zkey zurl zsize; do
  tail_file="$TAIL_DIR/$zkey.tail"
  range_get "$zurl" "$((zsize - TAIL_BYTES))" "$((zsize - 1))" "$tail_file.part" "$zsize"
  mv "$tail_file.part" "$tail_file"
  "${PY[@]}" cdcheck "$tail_file" "$zkey" "$zsize" "$SOURCES"
done < <(tail -n +2 "$SOURCES" | cut -f4-6 | sort -u)

# ------------------------------------------------------------- member prefixes
count=0; fetched=0; reused=0; total=0
while IFS=$'\t' read -r -u 3 sid _spec _sess _zkey zurl zsize _cdo _cds member lho csize _usize _crc pin_bytes pin_sha; do
  [[ "$sid" =~ ^[a-z]+_(mg[0-9]+|na)_[0-9]{8}_[0-9]{6}$ ]] || { echo "FATAL: malformed scan id $sid" >&2; exit 1; }
  count=$((count + 1))
  out="$PREFIX_DIR/$sid.zprefix"
  side="$PREFIX_DIR/$sid.json"
  if [[ -f "$out" && -f "$side" ]] && "${PY[@]}" check "$out" "$side" "$sid" "$SOURCES"; then
    reused=$((reused + 1)); total=$((total + $(stat -c %s "$out")))
    echo "[$(date -Is)] $count/$EXPECTED_SCANS $sid reused prefix_bytes=$(stat -c %s "$out")"
    continue
  fi
  rm -f "$out" "$side"
  part="$out.part"
  have=0; [[ -f "$part" ]] && have="$(stat -c %s "$part")"
  name_len="$(printf '%s' "$member" | wc -c)"
  full=$((30 + name_len + csize))
  if [[ "$pin_bytes" != "-" ]]; then
    want="$pin_bytes"
  else
    want=$((30 + name_len + csize * 15 / 100 + 4194304))
  fi
  (( want > full )) && want=$full
  # resume: an interrupted earlier run may already have extended past the
  # initial target (block appends are all-or-nothing, so the part is valid)
  if [[ "$pin_bytes" == "-" ]] && (( have > want )); then want="$have"; fi
  step=$((csize * 3 / 100)); (( step < 8388608 )) && step=8388608
  while :; do
    if (( have > want )); then
      echo "FATAL: $sid partial prefix ($have) longer than the pinned/target length ($want)" >&2; exit 1
    fi
    if (( have < want )); then
      if (( total + want > MAX_TOTAL_BYTES )); then
        echo "FATAL: prefixes would exceed MAX_TOTAL_BYTES=$MAX_TOTAL_BYTES" >&2; exit 1
      fi
      range_get "$zurl" "$((lho + have))" "$((lho + want - 1))" "$SCRATCH/block" "$zsize"
      cat "$SCRATCH/block" >> "$part"
      rm -f "$SCRATCH/block"
      have="$want"
    fi
    res="$("${PY[@]}" probe "$part" "$sid" "$SOURCES")"
    if [[ "$res" == "ok" ]]; then
      break
    fi
    read -r tag full_exact <<< "$res"
    [[ "$tag" == "need" ]] || { echo "FATAL: unexpected probe output '$res'" >&2; exit 1; }
    if [[ "$pin_bytes" != "-" ]]; then
      echo "FATAL: $sid pinned prefix of $pin_bytes bytes no longer covers the target chunks" >&2; exit 1
    fi
    if (( have >= full_exact )); then
      echo "FATAL: $sid whole member fetched but target chunk-row not found" >&2; exit 1
    fi
    want=$((have + step)); (( want > full_exact )) && want=$full_exact
    echo "  $sid prefix $have bytes not yet sufficient, extending to $want"
  done
  "${PY[@]}" finalize "$part" "$side.part" "$sid" "$SOURCES" "$zurl"
  if [[ "$pin_sha" != "-" ]]; then
    echo "$pin_sha  $part" | sha256sum -c --status - || { echo "FATAL: $sid prefix sha256 differs from pinned" >&2; exit 1; }
  fi
  mv "$side.part" "$side"
  mv "$part" "$out"
  fetched=$((fetched + 1)); total=$((total + have))
  echo "[$(date -Is)] $count/$EXPECTED_SCANS $sid prefix_bytes=$have member_bytes=$csize ($((have * 100 / csize))%) total=$total"
done 3< <(tail -n +2 "$SOURCES")

[[ "$count" == "$EXPECTED_SCANS" ]] || { echo "FATAL: scan count $count != $EXPECTED_SCANS" >&2; exit 1; }
n_pref="$(find "$PREFIX_DIR" -maxdepth 1 -name '*.zprefix' | wc -l)"
[[ "$n_pref" == "$EXPECTED_SCANS" ]] || { echo "FATAL: $n_pref prefixes on disk, expected $EXPECTED_SCANS" >&2; exit 1; }
rm -rf "$SCRATCH"
echo "[$(date -Is)] download done dataset=$DATASET_ID scans=$count fetched=$fetched reused=$reused prefix_bytes_total=$total"
