#!/usr/bin/env bash
# Download 48 pinned ATLAS POWHEG ttbar LHE tarballs (CERN Open Data record atlas-160004, CC0).
# Every file is pinned by key, size and the adler32 published in the record's _files list
# (files.tsv). Payloads are rejected unless size, adler32 and the LHE semantic check pass.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cern_opendata_atlas_powheg_ttbar_lhe_parton_mass_px_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API_URL="https://opendata.cern.ch/api/records/atlas-160004"
EOS_BASE="https://opendata.cern.ch/eos/opendata/atlas/rucio/mc15_13TeV"
FILES_TSV="$RECIPE_DIR/files.tsv"
EXTRACT="$RECIPE_DIR/scripts/lhe_extract.py"
UA="openzl-public-datasets-atlas-lhe/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Record metadata (~8.3 MB JSON; lists all 12000 files with size + adler32).
record="$DOWNLOAD_DIR/record_atlas-160004.json"
if [ ! -s "$record" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -f "$record.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 600 --max-filesize 50000000 \
    --user-agent "$UA" --header "Accept: application/json" \
    --output "$record.part" "$API_URL"
  mv "$record.part" "$record"
fi

python3 -I - "$record" "$FILES_TSV" <<'PY'
import json, sys
record = json.load(open(sys.argv[1], encoding="utf-8"))
meta = record.get("metadata") or {}
if str(meta.get("recid")) != "atlas-160004" and str(record.get("id")) != "atlas-160004":
    raise SystemExit(f"unexpected record id {record.get('id')!r}/{meta.get('recid')!r}")
title = str(meta.get("title", ""))
if "ttbar" not in title or "LHE" not in title:
    raise SystemExit(f"record title changed: {title!r}")
lic = (meta.get("license") or {}).get("attribution")
if lic != "CC0-1.0":
    raise SystemExit(f"record license changed: {meta.get('license')!r}")
if meta.get("doi") != "10.7483/OPENDATA.ATLAS.2T7C.UBKU":
    raise SystemExit(f"record DOI changed: {meta.get('doi')!r}")
files = {f.get("key"): f for f in meta.get("_files") or [] if isinstance(f, dict)}
if len(files) != 12000:
    raise SystemExit(f"record lists {len(files)} files, expected 12000")
n = 0
with open(sys.argv[2], encoding="utf-8") as handle:
    next(handle)
    for line in handle:
        if not line.strip():
            continue
        key, size, adler = line.rstrip("\n").split("\t")
        f = files.get(key)
        if f is None:
            raise SystemExit(f"pinned file {key} no longer listed")
        if int(f.get("size") or -1) != int(size):
            raise SystemExit(f"{key}: size changed {f.get('size')} != {size}")
        cks = str(f.get("checksum") or "")
        if not cks.startswith("adler32:") or int(cks[8:], 16) != int(adler, 16):
            raise SystemExit(f"{key}: checksum changed {cks} != adler32:{adler}")
        n += 1
if n != 48:
    raise SystemExit(f"files.tsv pins {n} files, expected 48")
print(f"metadata_validation=ok record=atlas-160004 license=CC0-1.0 pinned_files={n}")
PY

# 2. The pinned LHE tarballs.
total=0
idx=0
while IFS=$'\t' read -r key size adler; do
  [ "$key" = "key" ] && continue
  [ -z "$key" ] && continue
  idx=$((idx + 1))
  stem="${key%.tar.gz.1}"
  out="$DOWNLOAD_DIR/$key"
  part="$out.part"
  if [ -f "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if [ "$(stat -c %s "$out")" = "$size" ] && python3 -I "$EXTRACT" adler32 "$out" "$adler" >/dev/null; then
      echo "cache_hit [$idx/48] $key"
      total=$((total + size))
      continue
    fi
    echo "cached $key failed size/adler32 check; re-downloading"
    mv "$out" "$part"
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out" "$part"
  for attempt in 1 2; do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -gt "$size" ]; then
      rm -f "$part"; have=0
    fi
    if [ "$have" -lt "$size" ]; then
      curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --silent --show-error --user-agent "$UA" \
        --output "$part" "$EOS_BASE/$key"
    fi
    got="$(stat -c %s "$part")"
    if [ "$got" = "$size" ] && python3 -I "$EXTRACT" adler32 "$part" "$adler"; then
      break
    fi
    echo "WARNING $key: size=$got (pinned $size) or adler32 mismatch on attempt $attempt; restarting from zero"
    rm -f "$part"
    if [ "$attempt" = 2 ]; then
      echo "FATAL: $key could not be fetched with the pinned size/adler32" >&2
      exit 1
    fi
  done
  # Semantic check: one ustar member <stem>.events holding closed POWHEG LHE 3.0 text with events.
  python3 -I "$EXTRACT" validate "$part" "$stem"
  mv "$part" "$out"
  total=$((total + size))
  echo "[$(date -Is)] fetched [$idx/48] $key bytes=$size"
done < "$FILES_TSV"

if [ "$idx" != 48 ]; then
  echo "FATAL: processed $idx files, expected 48" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$idx bytes=$total"
