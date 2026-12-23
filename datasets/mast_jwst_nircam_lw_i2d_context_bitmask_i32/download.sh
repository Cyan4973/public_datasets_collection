#!/usr/bin/env bash
# Range-read, from the anonymous MAST public bucket (stpubdata, version-pinned objects), only the
# bytes needed to decode the CON (drizzle context) extension of the pinned JWST NIRCam LW
# calwebb_image3 *_i2d.fits mosaics listed in sources.tsv, and best-effort the MAST data-use
# policy page as rights evidence.
#
# Per file (offsets pinned in sources.tsv column hdu_layout, re-checked by an EXTNAME walk):
#   h_<offset>.bin = every HDU header from PRIMARY through HDRTAB (the HDRTAB row count is the
#                    number of input exposures, i.e. the number of context bits)
#   con.bin        = [con_data_offset, con_data_offset + NAXIS1*NAXIS2*4)  the CON plane only
# con.bin is fetched in 8 MiB sub-ranges appended to a .part file (resumable at sub-range
# granularity). Every response must be HTTP 206 with the exact Content-Range, the pinned ETag and
# the pinned x-amz-version-id; --max-filesize forbids a whole-file fallback (mosaics are ~0.3 GB).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mast_jwst_nircam_lw_i2d_context_bitmask_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
PIECE_ROOT="$DOWNLOAD_DIR/pieces"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
CHUNK=8388608
EVIDENCE_URL="https://archive.stsci.edu/publishing/data-use"
UA="openzl-public-datasets-jwst-nircam-i2d-con/1.0"

mkdir -p "$PIECE_ROOT" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I -B "$RECIPE_DIR/scripts/selftest.py"
EXPECTED_FILES="$(awk 'NR > 1 && NF' "$SOURCES" | wc -l)"

# Rights evidence (best effort: a transport failure warns, a changed page is fatal).
evidence="$DOWNLOAD_DIR/evidence/mast_data_use.html"
if curl --fail --silent --show-error --location --retry 3 --retry-delay 3 \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --output "$evidence.part" "$EVIDENCE_URL"; then
  mv "$evidence.part" "$evidence"
  python3 -I -B "$CHECK" evidence "$evidence"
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
      && python3 -I -B "$CHECK" response "$out.hdr" "$out.body" "$SOURCES" "$filename" "$start" "$end"; then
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

fetch_file() {  # <filename> <url> <hdu_layout> <con_data_offset> <con_bytes>
  local filename="$1" url="$2" layout="$3" con_off="$4" con_bytes="$5"
  local dir="$PIECE_ROOT/${filename%.fits}" item name off len have s e
  mkdir -p "$dir"
  IFS=';' read -r -a items <<< "$layout"
  for item in "${items[@]}"; do
    IFS=':' read -r name off len <<< "$item"
    [[ -s "$dir/h_$off.bin" ]] || get_range "$filename" "$url" "$off" $((off + len - 1)) "$dir/h_$off.bin"
  done
  if [[ ! -s "$dir/con.bin" ]]; then
    have=0
    [[ -f "$dir/con.bin.part" ]] && have="$(stat -c %s "$dir/con.bin.part")"
    if (( (have % CHUNK != 0 && have != con_bytes) || have > con_bytes )); then
      rm -f "$dir/con.bin.part"
      have=0
    fi
    while (( have < con_bytes )); do
      s=$((con_off + have))
      e=$((s + CHUNK - 1))
      (( e > con_off + con_bytes - 1 )) && e=$((con_off + con_bytes - 1))
      get_range "$filename" "$url" "$s" "$e" "$dir/chunk.bin"
      cat "$dir/chunk.bin" >> "$dir/con.bin.part"
      rm -f "$dir/chunk.bin"
      have="$(stat -c %s "$dir/con.bin.part")"
    done
    if [[ "$have" != "$con_bytes" ]]; then
      echo "FATAL $filename con.bin.part has $have bytes, expected NAXIS1*NAXIS2*4 = $con_bytes" >&2
      exit 1
    fi
    mv "$dir/con.bin.part" "$dir/con.bin"
  fi
}

# Prune piece directories of mosaics no longer listed in sources.tsv (e.g. dropped by the
# dither-template / near-duplicate rules), so only declared resources stay on disk.
for d in "$PIECE_ROOT"/*/; do
  [[ -d "$d" ]] || continue
  stem="$(basename "$d")"
  if ! awk -F'\t' -v f="$stem.fits" 'NR > 1 && $1 == f {found = 1} END {exit !found}' "$SOURCES"; then
    echo "prune unlisted pieces $stem"
    rm -rf "$d"
  fi
done

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'filename\tversion_id\tcon_bytes\tcon_sha256\tsummary\n' > "$plan.part"
count=0
bytes=0
fetched=0
while IFS='|' read -r filename url layout con_off con_bytes version; do
  dir="$PIECE_ROOT/${filename%.fits}"
  out=""
  if [[ -s "$dir/con.bin" ]]; then
    if out="$(python3 -I -B "$CHECK" file "$dir" "$SOURCES" "$filename" </dev/null)"; then
      echo "cached file=$filename $out"
    else
      echo "invalid cached pieces for $filename; refetching"
      rm -rf "$dir"
      out=""
    fi
  fi
  if [[ -z "$out" ]]; then
    fetch_file "$filename" "$url" "$layout" "$con_off" "$con_bytes"
    if ! out="$(python3 -I -B "$CHECK" file "$dir" "$SOURCES" "$filename" </dev/null)"; then
      echo "FATAL semantic validation failed for $filename" >&2
      rm -rf "$dir"
      exit 1
    fi
    fetched=$((fetched + 1))
    echo "fetched file=$filename $out"
  fi
  size="$(stat -c %s "$dir/con.bin")"
  printf '%s\t%s\t%s\t%s\n' "$filename" "$version" "$size" "$out" >> "$plan.part"
  count=$((count + 1))
  bytes=$((bytes + $(du -sb "$dir" | cut -f1)))
done < <(awk -F'\t' 'NR == 1 {for (i = 1; i <= NF; i++) c[$i] = i; next}
  NF {print $c["filename"] "|" $c["url"] "|" $c["hdu_layout"] "|" $c["con_data_offset"] "|" $c["con_bytes"] "|" $c["version_id"]}' "$SOURCES")
mv "$plan.part" "$plan"

if [[ "$count" != "$EXPECTED_FILES" || "$count" -lt 14 ]]; then
  echo "FATAL unexpected selection count files=$count (expected $EXPECTED_FILES, >= 14)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_now=$fetched"
