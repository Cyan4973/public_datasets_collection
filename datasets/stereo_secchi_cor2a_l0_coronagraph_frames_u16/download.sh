#!/usr/bin/env bash
# Download the pinned STEREO-A SECCHI COR2 L0 d4c2A FITS frames and the NASA data-license page.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="stereo_secchi_cor2a_l0_coronagraph_frames_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
FITS_DIR="$DOWNLOAD_DIR/fits"
EVIDENCE_DIR="$DOWNLOAD_DIR/evidence"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
PLAN="$DOWNLOAD_DIR/download_plan.tsv"
LICENSE_URL="https://science.data.nasa.gov/about/license"
UA="openzl-public-datasets-secchi-cor2/1.0"
EXPECTED_PINS="45"

mkdir -p "$FITS_DIR" "$EVIDENCE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# --- license evidence (small; transport failure warns, changed content is fatal) ---
lic="$EVIDENCE_DIR/nasa_science_data_license.html"
if curl -fsS -L --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
     --max-filesize 5000000 --user-agent "$UA" -o "$lic.part" "$LICENSE_URL"; then
  mv "$lic.part" "$lic"
else
  rm -f "$lic.part"
  echo "WARN: could not fetch the NASA science data license page (transport); keeping any earlier copy"
fi
if [ -s "$lic" ]; then
  python3 -I -B - "$lic" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="utf-8", errors="replace").read()
flat = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text))
need = ("Unless the data file is marked with a restrictive notice or license, data that is provided "
        "from a NASA-led mission including observations, engineering, calibration, and auxiliary data "
        "are licensed as Creative Commons Zero")
if need not in flat:
    raise SystemExit("FATAL: NASA science data license page no longer carries the CC0 statement")
print("license_check=ok (NASA-led mission data licensed as Creative Commons Zero)")
PY
fi

# --- frames ---
python3 -I -B - "$SOURCES" <<'PY' > "$DOWNLOAD_DIR/.pins"
import sys
lines = [l for l in open(sys.argv[1], encoding="utf-8").read().splitlines() if l and not l.startswith("#")]
head = lines[0].split("\t")
for line in lines[1:]:
    row = dict(zip(head, line.split("\t")))
    print(row["filename"], row["url"], row["size_bytes"])
PY

n_pins="$(wc -l < "$DOWNLOAD_DIR/.pins" | tr -d ' ')"
[ "$n_pins" = "$EXPECTED_PINS" ] || { echo "FATAL: expected $EXPECTED_PINS pinned frames, found $n_pins"; exit 1; }

: > "$PLAN.part"
i=0
while read -r name url size <&3; do
  i=$((i + 1))
  dest="$FITS_DIR/$name"
  if [ -f "$dest" ] && [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$dest"; fi
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" != "$size" ]; then
    echo "WARN: $name final file has wrong size; re-fetching"
    rm -f "$dest"
  fi
  if [ ! -f "$dest" ]; then
    part="$dest.part"
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -gt "$size" ]; then rm -f "$part"; have=0; fi
    if [ "$have" -lt "$size" ]; then
      echo "[$(date -Is)] fetch $i/$n_pins $name ($size bytes, resume_from=$have)"
      attempt=0
      while :; do
        rc=0
        curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
          --connect-timeout 120 --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
          -sS -o "$part" "$url" || rc=$?
        [ "$rc" = "0" ] && break
        attempt=$((attempt + 1))
        if [ "$attempt" -ge 8 ]; then echo "FATAL: $name download failed repeatedly (curl rc=$rc)"; exit 1; fi
        if [ "$rc" = "33" ]; then
          echo "WARN: server refused to resume $name (curl rc=33); restarting from byte 0"
          rm -f "$part"
        else
          echo "WARN: curl failed for $name (rc=$rc, attempt $attempt); resuming in 30 s"
          sleep 30
        fi
      done
    fi
    got="$(stat -c %s "$part")"
    if [ "$got" != "$size" ]; then
      echo "FATAL: $name size $got != pinned $size"; rm -f "$part"; exit 1
    fi
    if ! python3 -I -B "$RECIPE_DIR/scripts/sccfits.py" check-file "$part"; then
      echo "FATAL: $name failed the header/regime/layout check; removing payload"
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$dest"
  fi
  line="$(python3 -I -B "$RECIPE_DIR/scripts/sccfits.py" check-file "$dest")" || {
    echo "FATAL: $name failed validation"; exit 1; }
  echo "$line"
  sha="${line##*sha256=}"
  printf '%s\t%s\t%s\n' "$name" "$size" "$sha" >> "$PLAN.part"
done 3< "$DOWNLOAD_DIR/.pins"

{ printf 'filename\tsize_bytes\tsha256\n'; cat "$PLAN.part"; } > "$PLAN"
rm -f "$PLAN.part" "$DOWNLOAD_DIR/.pins"
total="$(awk -F'\t' 'NR>1{s+=$2} END{print s}' "$PLAN")"
dups="$(awk -F'\t' 'NR>1{print $3}' "$PLAN" | sort | uniq -d | wc -l)"
[ "$dups" = "0" ] || { echo "FATAL: duplicate payloads in download plan"; exit 1; }
echo "frames=$(($(wc -l < "$PLAN") - 1)) total_bytes=$total plan=$PLAN"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
