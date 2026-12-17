#!/usr/bin/env bash
# Re-derive selection.tsv from the official MAST Kepler FFI listing using only
# small metadata requests: the directory listing, 17,280-byte primary-header
# range GETs of the 53 science FFIs that have an ffi-cal counterpart (to pick
# the 8 FFIs), then 11,520-byte channel-header range GETs of all 84 channels of
# those 8 FFIs (672 probes, ~7.7 MB) to read each channel's SKYGROUP, from
# which the per-FFI channel sets are chosen (kffi.py select_channels).
# Writes the candidate selection next to the probes and diffs it against the
# committed selection.tsv. Not part of the download/build/verify path.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mast_kepler_ffi_orig_raw_counts_i32"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="$DATA_ROOT/downloads/$DATASET_ID/discovery"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://archive.stsci.edu/missions/kepler/ffi"
UA="openzl-public-datasets/1.0"
mkdir -p "$WORK/probes" "$WORK/channel_probes" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1

curl --fail --silent --show-error --location --retry 5 --connect-timeout 30 --max-time 120 \
  --user-agent "$UA" --output "$WORK/listing.html" "$BASE/"
grep -o 'kplr[0-9]\{13\}_ffi-cal\.fits' "$WORK/listing.html" | sort -u | sed 's/_ffi-cal\.fits$//' > "$WORK/paired_stems.txt"
echo "paired science FFIs: $(wc -l < "$WORK/paired_stems.txt")"
while read -r stem; do
  [[ -s "$WORK/probes/$stem.primary" ]] && continue
  curl --fail --silent --show-error --location --retry 5 --connect-timeout 30 --max-time 120 \
    --user-agent "$UA" --range 0-17279 --dump-header "$WORK/probes/$stem.headers" \
    --output "$WORK/probes/$stem.primary" "$BASE/${stem}_ffi-orig.fits"
done < "$WORK/paired_stems.txt"
python3 -I "$RECIPE_DIR/scripts/kffi.py" pick-ffis --listing "$WORK/listing.html" --probe-dir "$WORK/probes" \
  > "$WORK/picked_ffis.tsv"
echo "picked FFIs:"; cat "$WORK/picked_ffis.tsv"
probe_channel() {  # STEM CHANNEL
  local stem="$1" ch="$2" off target
  off=$((17280 + (ch - 1) * 4858560))
  target="$WORK/channel_probes/$(printf '%s_ch%02d.hdr' "$stem" "$ch")"
  [[ -f "$target" && "$(stat -c %s "$target")" == 11520 ]] && return 0
  curl --fail --silent --show-error --location --retry 5 --retry-all-errors --connect-timeout 30 --max-time 120 \
    --user-agent "$UA" --range "$off-$((off + 11519))" --output "$target.part" "$BASE/${stem}_ffi-orig.fits"
  mv "$target.part" "$target"
}
export -f probe_channel
export WORK UA BASE
cut -f1 "$WORK/picked_ffis.tsv" | while read -r stem; do seq 1 84 | sed "s/^/$stem /"; done \
  | xargs -P 8 -n 2 bash -c 'probe_channel "$0" "$1"'
python3 -I "$RECIPE_DIR/scripts/kffi.py" discover --listing "$WORK/listing.html" --probe-dir "$WORK/probes" \
  --channel-probe-dir "$WORK/channel_probes" > "$WORK/selection.candidate.tsv"
if diff -u "$RECIPE_DIR/selection.tsv" "$WORK/selection.candidate.tsv"; then
  echo "selection.tsv reproduced exactly"
else
  echo "selection differs from committed selection.tsv (see diff above)" >&2
  exit 1
fi
