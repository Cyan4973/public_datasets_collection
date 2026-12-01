#!/usr/bin/env bash
# Range-extract four water-suppressed sLASER metabolite transients (Ave 4, 12,
# 20, 28) from each of the 90 *_metab_*.dat Siemens TWIX objects of OpenNeuro
# ds006812 (CC0). Whole 70 MB .dat files are never fetched: per object only
# the raid table, the measurement header (parsed for whitelisted acquisition
# parameters and deleted immediately), the 34 MDHs of the readout chain and
# the four selected 1,049,792-byte readout blocks are requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="openneuro_ds006812_slaser_mrs_twix_fid_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://s3.amazonaws.com/openneuro.org"
TOOL="$RECIPE_DIR/scripts/twix_mrs.py"
SELECTION="$RECIPE_DIR/selection.tsv"
UA="openzl-public-datasets-ds006812/1.0"
DESCRIPTION_URL="$BASE_URL/ds006812/dataset_description.json?versionId=.mql9e3uzn.otJ9FXIreXuAsNsC4W48I"
DESCRIPTION_MD5="7559769a72723aa440415f3b68ce2ac2"
RAID_BYTES=10240
LOCATE_BEFORE=4096
LOCATE_AFTER=16
MDH_BYTES=192
READOUT_DMA=1049792
PARALLEL="${PARALLEL:-8}"

mkdir -p "$DOWNLOAD_DIR"/{meta,mdh,readouts,tmp} "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

CURL_SMALL=(curl --fail --silent --show-error --location --retry 5 --retry-delay 5
  --retry-all-errors --max-time 120 --user-agent "$UA")
export UA

py() { python3 -I "$TOOL" "$@"; }

# fetch_range URL START LENGTH OUT: exact byte range, HTTP 206, retried.
fetch_range() {
  local url="$1" start="$2" length="$3" out="$4" code attempt
  for attempt in 1 2 3 4 5 6; do
    rm -f "$out.part"
    code="$(curl --fail --silent --show-error --location --retry 5 --retry-delay 5 \
      --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --range "$start-$((start + length - 1))" \
      --max-filesize "$((length + 1))" --write-out '%{http_code}' \
      --output "$out.part" "$url" || true)"
    if [[ "$code" == "206" && -f "$out.part" && "$(stat -c %s "$out.part")" == "$length" ]]; then
      mv "$out.part" "$out"
      return 0
    fi
    echo "range attempt $attempt failed (http=$code) $url [$start +$length]" >&2
    sleep $((attempt * 5))
  done
  echo "could not fetch exact range $url [$start +$length]" >&2
  return 1
}
export -f fetch_range

py selftest

# 1. License evidence: pinned dataset_description.json object version.
description="$DOWNLOAD_DIR/dataset_description.json"
if [[ ! -f "$description" || "$(md5sum "$description" | awk '{print $1}')" != "$DESCRIPTION_MD5" ]]; then
  "${CURL_SMALL[@]}" --max-filesize 100000 --output "$description.part" "$DESCRIPTION_URL"
  mv "$description.part" "$description"
fi
py check-description --path "$description"

# The text protocol header carries (de-identified) patient fields; it only
# ever lives in tmp/ for the duration of one parse.
rm -rf "$DOWNLOAD_DIR/tmp"
mkdir -p "$DOWNLOAD_DIR/tmp"

files=0
while IFS=$'\t' read -r key version_id size etag; do
  [[ "$key" == "key" || -z "$key" ]] && continue
  files=$((files + 1))
  stem="$(basename "$key" .dat)"
  url="$BASE_URL/$key?versionId=$version_id"
  meta="$DOWNLOAD_DIR/meta/$stem.json"
  mdh="$DOWNLOAD_DIR/mdh/$stem.mdh"
  plan="$DOWNLOAD_DIR/meta/$stem.readouts.tsv"
  tmp="$DOWNLOAD_DIR/tmp/$stem"

  done_count=0
  if [[ -f "$meta" && -f "$mdh" && -f "$plan" ]]; then
    while IFS=$'\t' read -r ave start length; do
      f="$DOWNLOAD_DIR/readouts/${stem}_ave$(printf '%02d' "$ave").twixro"
      [[ -f "$f" && "$(stat -c %s "$f")" == "$READOUT_DMA" ]] && done_count=$((done_count + 1))
    done < "$plan"
  fi
  if [[ "$done_count" -eq 4 ]]; then
    echo "[$files/90] cached $stem"
    continue
  fi

  # a. Object identity: pinned version must report the pinned size and ETag.
  headers="$("${CURL_SMALL[@]}" --head "$url" | tr -d '\r')"
  length="$(printf '%s\n' "$headers" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  got_etag="$(printf '%s\n' "$headers" | awk 'tolower($1)=="etag:"{v=$2} END{gsub(/"/,"",v); print v}')"
  if [[ "$length" != "$size" || "$got_etag" != "$etag" ]]; then
    echo "object identity changed for $key: length=$length etag=$got_etag" >&2
    exit 1
  fi

  mkdir -p "$tmp"
  # b. Raid table -> declared offset/length of the last (sLASER) measurement.
  fetch_range "$url" 0 "$RAID_BYTES" "$tmp/raid.bin"
  raid_out="$(py raid --raid "$tmp/raid.bin" --key "$key" --file-size "$size")"
  IFS=$'\t' read -r raid_offset meas_length protocol <<< "$raid_out"
  rm -f "$tmp/raid.bin"

  # c. Locate the measurement header (normally exactly at the raid offset).
  fetch_range "$url" "$((raid_offset - LOCATE_BEFORE))" "$((LOCATE_BEFORE + LOCATE_AFTER))" "$tmp/window.bin"
  locate_out="$(py locate --window "$tmp/window.bin" \
    --raid-offset "$raid_offset" --meas-length "$meas_length" --file-size "$size")"
  IFS=$'\t' read -r meas_offset header_length correction <<< "$locate_out"
  rm -f "$tmp/window.bin"
  if [[ "$correction" != "0" ]]; then
    echo "note: $stem measurement header found at raid offset $correction"
  fi

  # d. Measurement header + first MDH: keep whitelisted parameters, delete.
  fetch_range "$url" "$meas_offset" "$((header_length + MDH_BYTES))" "$tmp/header.bin"
  py header --header "$tmp/header.bin" --header-length "$header_length" --key "$key" \
    --version-id "$version_id" --protocol "$protocol" --raid-offset "$raid_offset" \
    --meas-offset "$meas_offset" --meas-length "$meas_length" \
    --out "$meta.part" --mdh-plan "$tmp/mdh_plan.tsv"
  rm -f "$tmp/header.bin"

  # e. Every MDH of the readout chain (192 bytes each, fetched in parallel).
  mkdir -p "$tmp/mdh"
  awk -F'\t' -v d="$tmp/mdh" -v u="$url" '{printf "%s\t%s\t%s\t%s/%04d.bin\n", u, $2, $3, d, $1}' \
    "$tmp/mdh_plan.tsv" > "$tmp/mdh_jobs.tsv"
  tr '\t' '\n' < "$tmp/mdh_jobs.tsv" | xargs -d '\n' -n 4 -P "$PARALLEL" bash -c 'fetch_range "$0" "$1" "$2" "$3"'
  n_mdh="$(wc -l < "$tmp/mdh_plan.tsv")"
  if [[ "$(find "$tmp/mdh" -name '*.bin' | wc -l)" -ne "$n_mdh" ]]; then
    echo "MDH scan incomplete for $stem" >&2
    exit 1
  fi
  cat "$tmp"/mdh/*.bin > "$mdh.part"
  mv "$meta.part" "$meta"
  mv "$mdh.part" "$mdh"
  py chain --meta "$meta" --mdh "$mdh" --plan "$plan"

  # f. The four selected metabolite readout blocks.
  while IFS=$'\t' read -r ave start rlength; do
    f="$DOWNLOAD_DIR/readouts/${stem}_ave$(printf '%02d' "$ave").twixro"
    if [[ -f "$f" && "$(stat -c %s "$f")" == "$READOUT_DMA" ]]; then
      continue
    fi
    fetch_range "$url" "$start" "$rlength" "$tmp/readout.bin"
    py check-readout --meta "$meta" --mdh "$mdh" --path "$tmp/readout.bin" --ave "$ave"
    mv "$tmp/readout.bin" "$f"
  done < "$plan"
  rm -rf "$tmp"
  echo "[$files/90] fetched $stem (header at raid offset $correction)"
done < "$SELECTION"

if [[ "$files" -ne 90 ]]; then
  echo "expected 90 files in selection.tsv, found $files" >&2
  exit 1
fi
rmdir "$DOWNLOAD_DIR/tmp" 2>/dev/null || true

# Full audit: chain, protocol, readout headers, finiteness, distinctness.
py audit --selection "$SELECTION" --download-dir "$DOWNLOAD_DIR"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
