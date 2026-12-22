#!/usr/bin/env bash
# Fetch, for one SPHEREx QR2 Level-2 detector-1 exposure per 2025 ISO week (34 week groups,
# candidates pinned in sources.tsv), two byte ranges of the FITS file via HTTP Range GETs
# guarded by If-Match on the pinned S3 ETag:
#   1. the PRIMARY + IMAGE headers (bytes 0 .. image_data_offset-1, ~23 KB), for the regime checks
#   2. the complete FLAGS extension HDU (header + 16,646,400-byte data unit)
# The IMAGE, VARIANCE, ZODI, PSF and WCS-WAVE data units are never fetched.
# Rank 0 of each group is fetched first; a valid file that fails the content rule (modal word
# share >= 0.80) is recorded in rejected.tsv, deleted, and the next rank is fetched instead.
# Also fetches the license / acknowledgement pages as rights evidence.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="irsa_spherex_qr2_l2_flags_bitfield_word_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
HDR_DIR="$DOWNLOAD_DIR/headers"
FLAGS_DIR="$DOWNLOAD_DIR/flags_hdu"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
EXPECTED_GROUPS=34
LICENSE_URL="https://science.data.nasa.gov/about/license"
IRSA_URL="https://irsa.ipac.caltech.edu/Missions/spherex.html"
UA="openzl-public-datasets-spherex-qr2-flags/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$HDR_DIR" "$FLAGS_DIR" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Rights evidence (best effort on transport; a fetched page with changed terms is fatal).
fetch_evidence() {
  local url="$1" out="$2" mode="$3"
  if curl --fail --silent --show-error --location --retry 3 --retry-delay 3 \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" --output "$out.part" "$url"; then
    mv "$out.part" "$out"
    python3 "$CHECK" "$mode" "$out"
  else
    rm -f "$out.part"
    echo "WARNING evidence_unavailable url=$url (transport failure); rights rest on the README citation"
  fi
}
fetch_evidence "$LICENSE_URL" "$DOWNLOAD_DIR/evidence/nasa_science_data_license.html" evidence-license
fetch_evidence "$IRSA_URL" "$DOWNLOAD_DIR/evidence/irsa_spherex.html" evidence-irsa

# Liveness: one-byte range GET on the first pinned object.
first_url="$(awk -F'\t' 'NR==2 {print $5}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$first_url"
echo "liveness_ok url=$first_url"

# Resumable range fetch of bytes [lo, lo+len) into $out; each pass requests the missing tail and
# appends whatever arrives (a contiguous continuation, even from a failed transfer). If-Match
# pins the S3 object so a reprocessed object yields HTTP 412 rather than mixed bytes.
fetch_range() {
  local url="$1" etag="$2" lo="$3" len="$4" out="$5"
  local part="$out.part" chunk="$out.chunk" attempt=0 have
  [[ -f "$part" ]] || : > "$part"
  if (( $(stat -c %s "$part") > len )); then : > "$part"; fi
  while (( $(stat -c %s "$part") < len )); do
    attempt=$((attempt + 1))
    if (( attempt > 8 )); then
      echo "FATAL could not complete $out after $((attempt - 1)) passes" >&2
      exit 1
    fi
    have="$(stat -c %s "$part")"
    rm -f "$chunk"
    if ! curl --fail --silent --show-error --location \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --range "$((lo + have))-$((lo + len - 1))" --header "If-Match: \"$etag\"" \
      --user-agent "$UA" --output "$chunk" "$url" </dev/null; then
      echo "WARNING partial transfer $(basename "$out") pass=$attempt; resuming"
    fi
    if [[ -s "$chunk" ]]; then
      if (( have + $(stat -c %s "$chunk") > len )); then
        echo "FATAL server returned more than the requested range for $out" >&2
        rm -f "$chunk" "$part"
        exit 1
      fi
      cat "$chunk" >> "$part"
    fi
    rm -f "$chunk"
  done
  mv "$part" "$out"
}

plan="$DOWNLOAD_DIR/download_plan.tsv"
rejected="$DOWNLOAD_DIR/rejected.tsv"
[[ -f "$rejected" ]] || printf 'week_group\trank\tname\tetag\tmodal_word\tmodal_share\tzero_share\n' > "$rejected"
printf 'week_group\trank\tname\tetag\theaders_sha256\tflags_sha256\tmodal_word\tmodal_share\tzero_share\n' > "$plan.part"

groups=0
bytes=0
fetched=0
for group in $(awk -F'\t' 'NR > 1 && $2 == 0 {print $1}' "$SOURCES"); do
  selected=""
  while IFS='|' read -r rank name url etag hdr_len flags_lo flags_len; do
    if awk -F'\t' -v n="$name" -v e="$etag" '$3 == n && $4 == e {found=1} END {exit !found}' "$rejected"; then
      echo "skip_rejected group=$group rank=$rank file=$name (content rule, see rejected.tsv)"
      continue
    fi
    stem="${name%.fits}"
    hdr="$HDR_DIR/$stem.primary_image_hdr.fits"
    flags="$FLAGS_DIR/$stem.flags_hdu.fits"
    if [[ ! -s "$hdr" ]] || [[ "$(stat -c %s "$hdr")" != "$hdr_len" ]]; then
      rm -f "$hdr"
      fetch_range "$url" "$etag" 0 "$hdr_len" "$hdr"
    fi
    if ! python3 "$CHECK" headers "$hdr" "$SOURCES" "$name" >/dev/null </dev/null; then
      echo "FATAL header validation failed file=$name" >&2
      rm -f "$hdr"
      exit 1
    fi
    if [[ -s "$flags" ]] && [[ "$(stat -c %s "$flags")" == "$flags_len" ]]; then
      echo "cached file=$name"
    else
      rm -f "$flags"
      fetch_range "$url" "$etag" "$flags_lo" "$flags_len" "$flags"
      fetched=$((fetched + 1))
    fi
    rc=0
    line="$(python3 "$CHECK" flags "$hdr" "$flags" "$SOURCES" "$name" </dev/null)" || rc=$?
    if [[ "$rc" == 0 ]]; then
      IFS=$'\t' read -r hsha fsha mword mshare zshare <<< "$line"
      printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$group" "$rank" "$name" "$etag" "$hsha" "$fsha" \
        "$mword" "$mshare" "$zshare" >> "$plan.part"
      echo "selected group=$group rank=$rank file=$name modal_word=$mword modal_share=$mshare zero_share=$zshare"
      selected="$name"
      bytes=$((bytes + flags_len + hdr_len))
      break
    elif [[ "$rc" == 3 ]]; then
      IFS=$'\t' read -r hsha fsha mword mshare zshare <<< "$line"
      printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$group" "$rank" "$name" "$etag" "$mword" "$mshare" "$zshare" >> "$rejected"
      echo "content_rule_reject group=$group rank=$rank file=$name modal_word=$mword modal_share=$mshare; trying next rank"
      rm -f "$hdr" "$flags"
    else
      echo "FATAL FLAGS validation failed file=$name" >&2
      rm -f "$flags"
      exit 1
    fi
  done < <(awk -F'\t' -v g="$group" 'NR > 1 && $1 == g {print $2 "|" $3 "|" $5 "|" $6 "|" $9 "|" $10 "|" $12}' "$SOURCES" | sort -t'|' -k1,1n)
  if [[ -z "$selected" ]]; then
    echo "FATAL group=$group: every pinned candidate failed the content rule" >&2
    exit 1
  fi
  groups=$((groups + 1))
done
mv "$plan.part" "$plan"

if [[ "$groups" != "$EXPECTED_GROUPS" ]]; then
  echo "FATAL unexpected selection totals groups=$groups (expected $EXPECTED_GROUPS)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID groups=$groups kept_bytes=$bytes fetched_now=$fetched rejected=$(($(wc -l < "$rejected") - 1))"
