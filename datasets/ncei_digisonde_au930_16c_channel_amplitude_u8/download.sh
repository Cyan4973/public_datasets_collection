#!/usr/bin/env bash
# Fetch the 263 pinned AU930 (Austin, TX) Digisonde DPS-4D 2023 16-channel raw
# ionograms (.16C) listed in sources.tsv from NOAA NCEI, resumably, and reject
# any payload that is not a valid sounding of the pinned program: exact size
# 778240 bytes (190 x 4096-byte frequency blocks), record type 12 in every
# block, preface date/time matching the file name and frequency field equal
# to (10 + block) x 100 kHz in every block, amplitude/phase alternation check
# (no amplitude code below 8, phase bytes spread over 0-255). The pinned
# SHA-256 is enforced when sources.tsv has one; otherwise the SHA-256 of each
# validated file is recorded in downloads/<id>/sha256.tsv.
# Also re-fetches the NCEI ISO 19115 record carrying the rights text.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_digisonde_au930_16c_channel_amplitude_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
HELPER="$RECIPE_DIR/scripts/dgs16c.py"
ISO_URL="https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.ngdc.stp.ionosonde:G10145/xml"
UA="openzl-public-datasets-digisonde-16c/1.0"
FILE_SIZE=778240
MAX_ATTEMPTS="${MAX_ATTEMPTS:-10}"

mkdir -p "$DOWNLOAD_DIR/license" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Rights evidence: NCEI ISO 19115-2 record 'Ionosonde Stations' (G10145), which
# lists 16C among the ionosonde file types and states the constraints.
iso="$DOWNLOAD_DIR/license/ncei_iso_ionosonde_stations_G10145.xml"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
  --connect-timeout 30 --max-time 300 --max-filesize 5000000 \
  --user-agent "$UA" --output "$iso.part" "$ISO_URL"
python3 - "$iso.part" <<'EOF'
import re, sys
text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", open(sys.argv[1], encoding="utf-8", errors="replace").read()))
needles = [
    "gov.noaa.ngdc.stp.ionosonde:G10145",
    "Ionosonde Stations",
    "16C",
    "Access Constraints: None",
    "Use Constraints: None",
]
missing = [n for n in needles if n not in text]
if missing:
    sys.exit(f"FATAL: NCEI ISO record lacks expected rights/scope text: {missing}")
print("license evidence ok: G10145 'Ionosonde Stations' lists 16C; 'Use Constraints: None', 'Access Constraints: None'")
EOF
mv "$iso.part" "$iso"

# fetch_file URL OUT: resumable whole-file download into OUT.part. Stalls
# abort via --speed-limit/--speed-time (never a hard --max-time) and the next
# attempt resumes with -C -.
fetch_file() {
  local url="$1" out="$2" part="$2.part" attempt=0 have rc
  while :; do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    [ "$have" -eq "$FILE_SIZE" ] && break
    if [ "$have" -gt "$FILE_SIZE" ]; then
      echo "partial $part is larger than $FILE_SIZE bytes; restarting"
      rm -f "$part"
      have=0
    fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt "$MAX_ATTEMPTS" ]; then
      echo "FATAL: $(basename "$out") incomplete after $MAX_ATTEMPTS attempts ($have/$FILE_SIZE bytes)" >&2
      return 1
    fi
    [ "$attempt" -gt 1 ] && echo "fetch attempt=$attempt have=$have/$FILE_SIZE $(basename "$out")"
    set +e
    curl --fail --location --silent --show-error -C - \
      --retry 10 --retry-delay 5 --connect-timeout 60 \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((FILE_SIZE + 65536))" \
      --user-agent "$UA" --output "$part" "$url"
    rc=$?
    set -e
    if [ "$rc" -ne 0 ]; then
      echo "curl exit $rc for $(basename "$out"); retrying"
      sleep $((attempt * 5 < 60 ? attempt * 5 : 60))
    fi
  done
  mv "$part" "$out"
}

SHA_TSV="$DOWNLOAD_DIR/sha256.tsv"
: > "$SHA_TSV.tmp"
count=0
while IFS=$'\t' read -r target doy hour filename url size lm t0 t120 sha; do
  [ "$target" = "target_date" ] && continue
  [ -n "$target" ] || continue
  if [ "$size" != "$FILE_SIZE" ]; then
    echo "FATAL: sources.tsv size $size for $filename is not $FILE_SIZE" >&2
    exit 1
  fi
  case "$url" in
    https://data.ngdc.noaa.gov/instruments/remote-sensing/active/profilers-sounders/ionosonde/data/AU930/2023/individual/"$doy"/raw/"$filename") ;;
    *) echo "FATAL: unexpected URL $url" >&2; exit 1 ;;
  esac
  mkdir -p "$DOWNLOAD_DIR/$doy"
  out="$DOWNLOAD_DIR/$doy/$filename"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" -eq "$FILE_SIZE" ]; then
    echo "cache_hit $filename"
  else
    rm -f "$out"
    fetch_file "$url" "$out"
  fi
  if ! python3 "$HELPER" validate --file "$out" --sha256 "$sha"; then
    echo "FATAL: $filename failed 16C validation; removing it so a rerun refetches" >&2
    rm -f "$out"
    exit 1
  fi
  sha256sum "$out" | awk -v f="$filename" '{print $1 "\t" f}' >> "$SHA_TSV.tmp"
  count=$((count + 1))
done < "$SOURCES"

expected="$(($(grep -c . "$SOURCES") - 1))"
if [ "$count" -ne "$expected" ]; then
  echo "FATAL: validated $count files, expected $expected" >&2
  exit 1
fi
mv "$SHA_TSV.tmp" "$SHA_TSV"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count"
