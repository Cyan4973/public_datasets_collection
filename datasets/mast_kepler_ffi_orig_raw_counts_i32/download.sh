#!/usr/bin/env bash
# Fetch, by HTTP byte range, the 84 pinned channel HDUs (one per sky group, 10-11 per FFI, 8 FFIs)
# of Kepler prime-mission ffi-orig files from the official MAST archive, plus
# each FFI's primary header and the NASA science-data license page.
# Every piece is size-checked and schema-checked (FITS header + data sanity);
# its SHA-256 is recorded in downloads/<id>/download_inventory.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mast_kepler_ffi_orig_raw_counts_i32"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
HDU_DIR="$DOWNLOAD_DIR/hdu"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/selection.tsv"
INVENTORY="$DOWNLOAD_DIR/download_inventory.tsv"
BASE="https://archive.stsci.edu/missions/kepler/ffi"
LICENSE_URL="https://science.data.nasa.gov/about/license"
KFFI="$RECIPE_DIR/scripts/kffi.py"
EXPECTED_PIECES=84
PIECE_BYTES=4856480
PRIMARY_BYTES=17280
FILE_BYTES=408136320
UA="openzl-public-datasets/1.0"

mkdir -p "$HDU_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

[[ -s "$SELECTION" ]] || { echo "missing pinned selection $SELECTION" >&2; exit 1; }
rows="$(($(wc -l < "$SELECTION") - 1))"
[[ "$rows" == "$EXPECTED_PIECES" ]] || { echo "selection has $rows rows, expected $EXPECTED_PIECES" >&2; exit 1; }
[[ "$(head -1 "$SELECTION" | cut -f5)" == "skygroup" ]] || { echo "selection.tsv lacks the skygroup column" >&2; exit 1; }

# Prune channel pieces left over from an earlier selection (generated data only).
tail -n +2 "$SELECTION" | awk -F'\t' '{printf "%s_ch%02d.hdu\n", $1, $4}' | sort > "$DOWNLOAD_DIR/expected_pieces.txt"
for old in "$HDU_DIR"/*.hdu "$HDU_DIR"/*.hdu.part; do
  [[ -e "$old" ]] || continue
  base="$(basename "$old" .part)"
  if ! grep -qxF "$base" "$DOWNLOAD_DIR/expected_pieces.txt"; then
    echo "prune stale piece $(basename "$old")"
    rm -f "$old"
  fi
done

# License evidence (small page; refreshed each run, validated by phrase).
license="$DOWNLOAD_DIR/nasa_science_data_license.html"
curl --fail --silent --show-error --location --retry 5 --retry-all-errors --retry-delay 3 \
  --connect-timeout 30 --max-time 300 --max-filesize 5000000 --user-agent "$UA" \
  --output "$license.part" "$LICENSE_URL"
mv "$license.part" "$license"
python3 -I - "$license" <<'PY'
import html, re, sys
text = re.sub(r"<[^>]+>", " ", html.unescape(open(sys.argv[1], errors="replace").read()))
text = re.sub(r"\s+", " ", text).lower()
for phrase in ("licensed as creative commons zero", "no restrictions on the usage of these data"):
    if phrase not in text:
        raise SystemExit(f"NASA license page lacks expected phrase: {phrase!r}")
print("NASA science data CC0 statement validated")
PY

# fetch_range URL START LENGTH TARGET: resumable byte-range fetch into TARGET.part.
fetch_range() {
  local url="$1" start="$2" length="$3" target="$4"
  local part="$target.part" have attempt
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$length" ]]; then
    return 0
  fi
  rm -f "$target"
  for attempt in 1 2 3 4 5 6 7 8; do
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > length )); then rm -f "$part"; have=0; fi
    if (( have < length )); then
      curl --fail --silent --show-error --location \
        --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" --max-filesize "$length" \
        --range "$((start + have))-$((start + length - 1))" "$url" >> "$part" || true
      have="$(stat -c %s "$part" 2>/dev/null || echo 0)"
    fi
    if (( have == length )); then
      mv "$part" "$target"
      return 0
    fi
    echo "  partial $(basename "$target"): $have/$length bytes (attempt $attempt)"
    sleep 5
  done
  echo "failed to fetch $(basename "$target") ($url bytes $start+$length)" >&2
  return 1
}

# Primary headers: one per FFI; also confirm the whole-file size via Content-Range.
while IFS=$'\t' read -r stem quarter; do
  target="$HDU_DIR/$stem.primary"
  if [[ ! -s "$target" || "$(stat -c %s "$target")" != "$PRIMARY_BYTES" ]]; then
    rm -f "$target"
    curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --max-time 300 --user-agent "$UA" --range "0-$((PRIMARY_BYTES - 1))" \
      --dump-header "$HDU_DIR/$stem.primary.headers" --output "$target.part" "$BASE/${stem}_ffi-orig.fits"
    total="$(grep -i '^content-range:' "$HDU_DIR/$stem.primary.headers" | tail -1 | tr -d '\r' | sed 's#.*/##')"
    [[ "$total" == "$FILE_BYTES" ]] || { echo "$stem: file size $total != $FILE_BYTES" >&2; rm -f "$target.part"; exit 1; }
    mv "$target.part" "$target"
  fi
  python3 -I "$KFFI" check-primary "$target" --quarter "$quarter"
done < <(tail -n +2 "$SELECTION" | cut -f1,2 | sort -u)

printf 'piece\tbytes\tsha256\tsource_url\trange_start\n' > "$INVENTORY.part"
total=0
count=0
while IFS=$'\t' read -r stem quarter season channel skygroup module output file_bytes range_start range_bytes; do
  [[ "$file_bytes" == "$FILE_BYTES" && "$range_bytes" == "$PIECE_BYTES" ]] || { echo "bad selection row $stem ch$channel" >&2; exit 1; }
  name="$(printf '%s_ch%02d.hdu' "$stem" "$channel")"
  target="$HDU_DIR/$name"
  url="$BASE/${stem}_ffi-orig.fits"
  if [[ -f "$target" ]]; then echo "reuse $name"; else echo "fetch $name (Q$quarter channel $channel skygroup $skygroup, bytes $range_start+$range_bytes)"; fi
  fetch_range "$url" "$range_start" "$range_bytes" "$target"
  if ! python3 -I "$KFFI" check-hdu "$target" --channel "$channel" --skygroup "$skygroup"; then
    echo "semantic check failed for $name; removed" >&2
    rm -f "$target"
    exit 1
  fi
  sha="$(sha256sum "$target" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\n' "$name" "$range_bytes" "$sha" "$url" "$range_start" >> "$INVENTORY.part"
  total=$((total + range_bytes))
  count=$((count + 1))
done < <(tail -n +2 "$SELECTION")

[[ "$count" == "$EXPECTED_PIECES" ]] || { echo "fetched $count pieces, expected $EXPECTED_PIECES" >&2; exit 1; }
[[ "$total" == "$((EXPECTED_PIECES * PIECE_BYTES))" ]] || { echo "piece bytes $total unexpected" >&2; exit 1; }
mv "$INVENTORY.part" "$INVENTORY"
echo "downloaded_pieces=$count piece_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
