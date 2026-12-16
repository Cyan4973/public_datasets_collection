#!/usr/bin/env bash
# Fetch the 10 pinned tracks 03, 06, ..., 30 (every third track) of Kimiko Ishizaka's
# CC0 "Open Goldberg Variations" (2012) as the original 96 kHz / stereo /
# 24-bit FLAC files from the Internet Archive item OpenGoldbergVariations, plus
# rights evidence: the IA item metadata (licenseurl CC0 1.0) and two pinned
# Wayback snapshots of the first-party project site opengoldbergvariations.org
# stating the Creative Commons Zero license.
# Every FLAC is checked against its IA md5 and pinned size, and its STREAMINFO
# against the pinned format / total_samples / MD5 signature.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ia_open_goldberg_ishizaka_24bit_piano_pcm_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META_DIR="$DOWNLOAD_DIR/meta"
EVIDENCE_DIR="$DOWNLOAD_DIR/evidence"
FLAC_DIR="$DOWNLOAD_DIR/flac"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/goldberg.py"
PINNED="$RECIPE_DIR/scripts/pinned_files.tsv"
UA="openzl-public-datasets-open-goldberg/1.0"
MAX_PASSES="${GOLDBERG_MAX_PASSES:-6}"

# Wayback raw snapshots of the first-party project site (sha256 pinned).
WB2013_URL="https://web.archive.org/web/20130114000728id_/http://www.opengoldbergvariations.org/"
WB2013_SHA256="0465286c2da22e5c7c9eb140592d7e9eb66ef018f5f3f3e00cbc59485d951541"
WB2024_URL="https://web.archive.org/web/20240207210042id_/https://www.opengoldbergvariations.org/"
WB2024_SHA256="ffd27aef557468fe96dc96c6a155934851907b10353debc98965ed78ce2e1ba9"

mkdir -p "$META_DIR" "$EVIDENCE_DIR" "$FLAC_DIR" "$LOG_DIR"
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
    --max-filesize "$max_bytes" --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

fetch_pinned_evidence() {
  # fetch_pinned_evidence URL OUT SHA256
  local url="$1" out="$2" sha="$3"
  if ! { [ -s "$out" ] && printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; }; then
    fetch_small "$url" "$out" 2000000
  fi
  printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status || { echo "FATAL: sha256 mismatch for $out" >&2; exit 1; }
}

# 1. Internet Archive item metadata: CC0 licenseurl, creator, pinned name/format/size/md5.
fetch_small "https://archive.org/metadata/OpenGoldbergVariations" "$META_DIR/OpenGoldbergVariations.metadata.json" 5000000
python3 -I "$HELPER" check-meta --meta "$META_DIR/OpenGoldbergVariations.metadata.json"

# 2. First-party rights evidence (pinned Wayback snapshots of opengoldbergvariations.org).
WB2013="$EVIDENCE_DIR/opengoldbergvariations_org_20130114.html"
fetch_pinned_evidence "$WB2013_URL" "$WB2013" "$WB2013_SHA256"
grep -q 'href="http://creativecommons.org/publicdomain/zero/1.0/">Creative Commons Zero license</a>, which means that they are a part of the public domain' "$WB2013" \
  || { echo "FATAL: 2013 project-site snapshot lacks the CC0 statement" >&2; exit 1; }
WB2024="$EVIDENCE_DIR/opengoldbergvariations_org_20240207.html"
fetch_pinned_evidence "$WB2024_URL" "$WB2024" "$WB2024_SHA256"
grep -q 'They are governed by the Creative Commons Zero license, which means that they are a part of the public domain' "$WB2024" \
  || { echo "FATAL: 2024 project-site snapshot lacks the CC0 statement" >&2; exit 1; }
echo "evidence_ok project_site=Creative Commons Zero (2013, 2024 snapshots)"

# 3. The 10 pinned FLAC tracks: resumable per-file transfers, validated before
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
