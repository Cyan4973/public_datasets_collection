#!/usr/bin/env bash
# Fetch 8 pinned 10-minute FLAC recordings (48 kHz / mono / 24-bit) of the AWI
# FRAM mooring F5-17 Sonovault SV1088 hydrophone from the public NOAA NCEI
# Passive Acoustic Data bucket (gs://noaa-passive-bioacoustic, anonymous HTTPS),
# plus rights/provenance evidence:
#   - the deployment metadata XML and JSON from the same bucket (sha256 pinned;
#     XML <license>CC-BY 4.0</license>, single segment, gain 41.9 dB, 48 kHz/24 bit)
#   - the PANGAEA JSON-LD record of doi:10.1594/PANGAEA.956286 (license CC BY 4.0)
#   - the per-day GCS object listings of the 8 selection dates, which must
#     reproduce the pinned file names, sizes and md5 hashes
# Every FLAC is checked against its pinned size, GCS md5 and STREAMINFO
# (48000 Hz, 1 ch, 24 bps, 28,800,000 samples, MD5 signature).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_pad_awi_fram_f5_sonovault_hydrophone_pcm24_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META_DIR="$DOWNLOAD_DIR/meta"
LISTING_DIR="$DOWNLOAD_DIR/listings"
FLAC_DIR="$DOWNLOAD_DIR/flac"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/fram.py"
PINNED="$RECIPE_DIR/scripts/pinned_files.tsv"
UA="openzl-public-datasets-fram-f5/1.0"
MAX_PASSES="${FRAM_MAX_PASSES:-6}"

BUCKET_BASE="https://storage.googleapis.com/noaa-passive-bioacoustic/fram/audio/fram_f5-17_sv1088"
XML_URL="$BUCKET_BASE/metadata/ARKF05-17_SV1088_1_1.xml"
XML_SHA256="97fd521acc2d778b5303a22205306fd30e7f503ee19a1fab8b6691b507d1f622"
JSON_URL="$BUCKET_BASE/metadata/FRAM_F5-17_SV1088.json"
JSON_SHA256="81cca9d86b5f8ca4fb5e85d0d1582570baab3781cf3a5f134491d05a02c94920"
PANGAEA_URL="https://doi.pangaea.de/10.1594/PANGAEA.956286?format=metadata_jsonld"
API="https://storage.googleapis.com/storage/v1/b/noaa-passive-bioacoustic/o"
PREFIX="fram/audio/fram_f5-17_sv1088/audio/FRAM_F5-17_SV1088_"

mkdir -p "$META_DIR" "$LISTING_DIR" "$FLAC_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$HELPER" selftest

fetch_small() {
  # fetch_small URL OUT MAX_BYTES : small metadata/evidence files, whole-file retries.
  local url="$1" out="$2" max_bytes="$3"
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 10 --retry-all-errors --connect-timeout 30 --max-time 300 \
    --max-filesize "$max_bytes" --user-agent "$UA" --output "$out.part" "$url" </dev/null
  mv "$out.part" "$out"
}

fetch_pinned() {
  # fetch_pinned URL OUT SHA256
  local url="$1" out="$2" sha="$3"
  if ! { [ -s "$out" ] && printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; }; then
    fetch_small "$url" "$out" 2000000
  fi
  printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status || { echo "FATAL: sha256 mismatch for $out" >&2; exit 1; }
}

# 1. Deployment metadata from the bucket (pinned) and the PANGAEA license record.
XML="$META_DIR/ARKF05-17_SV1088_1_1.xml"
fetch_pinned "$XML_URL" "$XML" "$XML_SHA256"
grep -q '<license dtype="str" field_info="license for data usage">CC-BY 4.0</license>' "$XML" \
  || { echo "FATAL: deployment XML lacks the CC-BY 4.0 license field" >&2; exit 1; }
grep -q '<segment_ID dtype="int"[^>]*>1</segment_ID>' "$XML" \
  && grep -q '<analysis_start_datetime[^>]*>2016-07-24 17:53:00<' "$XML" \
  && grep -q '<analysis_end_datetime[^>]*>2017-07-18 16:38:04<' "$XML" \
  || { echo "FATAL: deployment XML segment/analysis window unexpected" >&2; exit 1; }
JSONMETA="$META_DIR/FRAM_F5-17_SV1088.json"
fetch_pinned "$JSON_URL" "$JSONMETA" "$JSON_SHA256"
PANGAEA="$META_DIR/PANGAEA.956286.metadata.jsonld"
fetch_small "$PANGAEA_URL" "$PANGAEA" 2000000
python3 -I - "$PANGAEA" "$JSONMETA" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
if d.get("identifier") != "https://doi.org/10.1594/PANGAEA.956286":
    raise SystemExit(f"FATAL: PANGAEA identifier {d.get('identifier')}")
if d.get("license") != "https://creativecommons.org/licenses/by/4.0/":
    raise SystemExit(f"FATAL: PANGAEA license {d.get('license')}")
if "SV1088" not in d.get("name", "") or "F5-17" not in d.get("name", ""):
    raise SystemExit(f"FATAL: PANGAEA dataset name {d.get('name')}")
m = json.load(open(sys.argv[2], encoding="utf-8"))
ch = m["CHANNELS"]["1"]["SAMPLING_DETAILS"]
if [(s["SAMPLE_RATE"], s["SAMPLE_BITS"]) for s in ch["SAMPLING"]] != [("48000", "24")] or [g["GAIN_dB"] for g in ch["GAIN"]] != ["41.9"]:
    raise SystemExit("FATAL: deployment JSON sampling/gain not a single 48 kHz/24-bit/41.9 dB segment")
print(f"evidence_ok pangaea_license={d['license']} name={d['name']!r} sampling=48000/24 gain_dB=41.9")
PY

# 2. Per-day GCS listings of the 8 selection dates; the selection rule applied to
#    them must reproduce the pinned table (name, size, md5).
for d in $(python3 -I "$HELPER" dates); do
  fetch_small "$API?prefix=${PREFIX}${d}-&fields=items(name,size,md5Hash),nextPageToken&maxResults=1000" \
    "$LISTING_DIR/$d.json" 2000000
done
python3 -I "$HELPER" check-listing --listing-dir "$LISTING_DIR"

# 3. The 8 pinned FLAC files: resumable per-file transfers, validated before
#    promotion. No --max-time on bulk transfers; stalls are caught by
#    --speed-limit/--speed-time and retried, and every pass re-plans.
size_of() { stat -c %s "$1" 2>/dev/null || echo 0; }
pinned_size() { awk -F'\t' -v id="$1" 'NR>1 && $1==id {print $4}' "$PINNED"; }
pass=0
while :; do
  PLAN="$(python3 -I "$HELPER" plan --flac-dir "$FLAC_DIR")"
  if [ -z "$PLAN" ]; then
    break
  fi
  pass=$((pass + 1))
  if [ "$pass" -gt "$MAX_PASSES" ]; then
    echo "FATAL: $(printf '%s\n' "$PLAN" | wc -l) FLAC files still missing after $MAX_PASSES passes" >&2
    exit 1
  fi
  echo "pass=$pass pending=$(printf '%s\n' "$PLAN" | wc -l)"
  while IFS=$'\t' read -r sid url out; do
    part="$out.part"
    want="$(pinned_size "$sid")"
    if [ "$(size_of "$part")" -gt "$want" ]; then
      echo "discard oversized partial $sid"
      rm -f "$part"
    fi
    if [ "$(size_of "$part")" -lt "$want" ]; then
      echo "fetch $sid ($want bytes)"
      if ! curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        --output "$part" "$url" </dev/null; then
        echo "WARN: transfer failed for $sid (will retry next pass)"
        continue
      fi
    fi
    if python3 -I "$HELPER" check-flac "$sid" "$part" </dev/null; then
      mv "$part" "$out"
    else
      echo "WARN: invalid payload for $sid; discarding partial"
      rm -f "$part"
    fi
  done <<< "$PLAN"
done

# 4. Final full validation of every promoted file (size, md5, STREAMINFO).
total=0
count=0
while IFS=$'\t' read -r sid _rest; do
  [ "$sid" = "sample_id" ] && continue
  python3 -I "$HELPER" check-flac "$sid" "$FLAC_DIR/$sid.flac" >/dev/null
  total=$((total + $(size_of "$FLAC_DIR/$sid.flac")))
  count=$((count + 1))
done < "$PINNED"
echo "flac_files_ok count=$count bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
