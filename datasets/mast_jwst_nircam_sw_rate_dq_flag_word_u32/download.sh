#!/usr/bin/env bash
# Range-read, from the anonymous MAST public bucket (stpubdata, version-pinned objects), only the
# bytes needed to decode the DQ extension of the pinned JWST NIRCam SW *_rate.fits files listed in
# sources.tsv, and best-effort the MAST data-use policy page as rights evidence.
#
# Per file three byte ranges are fetched (offsets pinned in sources.tsv, re-checked by an HDU walk):
#   a.bin  = [0, sci_data_offset)                      PRIMARY header + SCI header
#   b.bin  = [err_header_offset, +err_header_len)      ERR header (proves the DQ offset)
#   dq.bin = [dq_header_offset, dq_data_offset + 16,777,216)   DQ header + DQ data unit
# The DQ piece is fetched in 4 MiB sub-ranges appended to a .part file (resumable at sub-range
# granularity). Every response must be HTTP 206 with the exact Content-Range, the pinned ETag and
# the pinned x-amz-version-id; --max-filesize forbids any whole-file fallback (~84 MB per file).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mast_jwst_nircam_sw_rate_dq_flag_word_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
PIECE_ROOT="$DOWNLOAD_DIR/pieces"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
EXPECTED_FILES=48
DQ_BYTES=16777216
CHUNK=4194304
EVIDENCE_URL="https://archive.stsci.edu/publishing/data-use"
UA="openzl-public-datasets-jwst-nircam-rate-dq/1.0"

mkdir -p "$PIECE_ROOT" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest.py"

# Rights evidence (best effort: a transport failure warns, a changed page is fatal).
evidence="$DOWNLOAD_DIR/evidence/mast_data_use.html"
if curl --fail --silent --show-error --location --retry 3 --retry-delay 3 \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --output "$evidence.part" "$EVIDENCE_URL"; then
  mv "$evidence.part" "$evidence"
  python3 -I "$CHECK" evidence "$evidence"
else
  rm -f "$evidence.part"
  echo "WARNING evidence_unavailable url=$EVIDENCE_URL (transport failure); rights rest on the README citation"
fi

# Liveness: one-byte range GET on the first pinned (version-specific) object.
first_url="$(awk -F'\t' 'NR==2 {print $2}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$first_url"
echo "liveness_ok url=$first_url"

# get_range <filename> <url> <start> <end> <out>: one validated 206 range response into <out>.
get_range() {
  local filename="$1" url="$2" start="$3" end="$4" out="$5" try
  local want=$((end - start + 1))
  for try in 1 2 3 4 5; do
    rm -f "$out.hdr" "$out.body"
    if curl --fail --silent --show-error --location \
      --retry 8 --retry-delay 10 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize $((want + 65536)) \
      --range "$start-$end" --user-agent "$UA" \
      --dump-header "$out.hdr" --output "$out.body" "$url" </dev/null \
      && python3 -I "$CHECK" response "$out.hdr" "$out.body" "$SOURCES" "$filename" "$start" "$end"; then
      mv "$out.body" "$out"
      rm -f "$out.hdr"
      return 0
    fi
    echo "retrying range $start-$end of $filename (attempt $try)"
    sleep $((try * 10))
  done
  rm -f "$out.hdr" "$out.body"
  echo "FATAL range $start-$end of $filename failed" >&2
  return 1
}

fetch_file() {  # <filename> <url> <sci_data_offset> <err_header_offset> <err_header_len> <dq_header_offset> <dq_data_offset>
  local filename="$1" url="$2" sci_data="$3" err_off="$4" err_len="$5" dq_hdr="$6" dq_data="$7"
  local dir="$PIECE_ROOT/${filename%.fits}" total have s e
  mkdir -p "$dir"
  [[ -s "$dir/a.bin" ]] || get_range "$filename" "$url" 0 $((sci_data - 1)) "$dir/a.bin"
  [[ -s "$dir/b.bin" ]] || get_range "$filename" "$url" "$err_off" $((err_off + err_len - 1)) "$dir/b.bin"
  if [[ ! -s "$dir/dq.bin" ]]; then
    total=$((dq_data - dq_hdr + DQ_BYTES))
    have=0
    [[ -f "$dir/dq.bin.part" ]] && have="$(stat -c %s "$dir/dq.bin.part")"
    if (( have % CHUNK != 0 || have > total )); then
      rm -f "$dir/dq.bin.part"
      have=0
    fi
    while (( have < total )); do
      s=$((dq_hdr + have))
      e=$((s + CHUNK - 1))
      (( e > dq_hdr + total - 1 )) && e=$((dq_hdr + total - 1))
      get_range "$filename" "$url" "$s" "$e" "$dir/chunk.bin"
      cat "$dir/chunk.bin" >> "$dir/dq.bin.part"
      rm -f "$dir/chunk.bin"
      have="$(stat -c %s "$dir/dq.bin.part")"
    done
    mv "$dir/dq.bin.part" "$dir/dq.bin"
  fi
}

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'filename\tversion_id\tdq_piece_bytes\tdq_piece_sha256\n' > "$plan.part"
count=0
bytes=0
fetched=0
while IFS='|' read -r filename url sci_data err_off err_len dq_hdr dq_data version; do
  dir="$PIECE_ROOT/${filename%.fits}"
  sha=""
  if [[ -s "$dir/dq.bin" ]]; then
    if sha="$(python3 -I "$CHECK" file "$dir" "$SOURCES" "$filename" </dev/null)"; then
      echo "cached file=$filename dq_sha256=$sha"
    else
      echo "invalid cached pieces for $filename; refetching"
      rm -rf "$dir"
      sha=""
    fi
  fi
  if [[ -z "$sha" ]]; then
    fetch_file "$filename" "$url" "$sci_data" "$err_off" "$err_len" "$dq_hdr" "$dq_data"
    if ! sha="$(python3 -I "$CHECK" file "$dir" "$SOURCES" "$filename" </dev/null)"; then
      echo "FATAL semantic validation failed for $filename" >&2
      rm -rf "$dir"
      exit 1
    fi
    fetched=$((fetched + 1))
    echo "fetched file=$filename dq_sha256=$sha"
  fi
  size="$(stat -c %s "$dir/dq.bin")"
  printf '%s\t%s\t%s\t%s\n' "$filename" "$version" "$size" "$sha" >> "$plan.part"
  count=$((count + 1))
  bytes=$((bytes + size + $(stat -c %s "$dir/a.bin") + $(stat -c %s "$dir/b.bin")))
done < <(awk -F'\t' 'NR == 1 {for (i = 1; i <= NF; i++) c[$i] = i; next}
  {print $c["filename"] "|" $c["url"] "|" $c["sci_data_offset"] "|" $c["err_header_offset"] "|" $c["err_header_len"] "|" $c["dq_header_offset"] "|" $c["dq_data_offset"] "|" $c["version_id"]}' "$SOURCES")
mv "$plan.part" "$plan"

if [[ "$count" != "$EXPECTED_FILES" ]]; then
  echo "FATAL unexpected selection count files=$count (expected $EXPECTED_FILES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_now=$fetched"
