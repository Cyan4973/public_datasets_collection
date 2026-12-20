#!/usr/bin/env bash
# Fetch the pinned BC840 (Boulder, CO) Digisonde DPS-4D 2023 compressed
# ionograms (.MMM) whose sources.tsv status is 'selected' from NOAA NCEI,
# resumably, then validate every file against the pinned 1.00-18.95 MHz
# program (exact size 49152 = 12 x 4096-byte blocks, preface byte1 0x3C,
# preface date/time matching the file name, upper-frequency and program pins,
# 360 BCD group frequencies rising by 0.05 MHz, block tail 0E 00..00,
# non-degenerate amplitudes). A file that breaks a pinned SHA-256 is fatal;
# an unpinned file failing the layout is removed and listed in
# downloads/<id>/rejected.tsv (fatal when more than 5% fail). Also re-fetches
# the NCEI ISO 19115 record carrying the rights text.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_digisonde_bc840_mmm_ionogram_amplitude_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
HELPER="$RECIPE_DIR/scripts/mmm.py"
ISO_URL="https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.ngdc.stp.ionosonde:G10145/xml"
URL_PREFIX="https://data.ngdc.noaa.gov/instruments/remote-sensing/active/profilers-sounders/ionosonde/data/BC840/2023/individual/"
UA="openzl-public-datasets-digisonde-mmm/1.0"
FILE_SIZE=49152
MAX_PASSES="${MAX_PASSES:-8}"

mkdir -p "$DOWNLOAD_DIR/license" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$HELPER" selftest

# Rights evidence: NCEI ISO 19115-2 record 'Ionosonde Stations' (G10145),
# which lists MMM among the distributed ionosonde file types.
iso="$DOWNLOAD_DIR/license/ncei_iso_ionosonde_stations_G10145.xml"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
  --connect-timeout 30 --max-time 300 --max-filesize 5000000 \
  --user-agent "$UA" --output "$iso.part" "$ISO_URL"
python3 -I - "$iso.part" <<'EOF'
import re, sys
text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", open(sys.argv[1], encoding="utf-8", errors="replace").read()))
needles = ["gov.noaa.ngdc.stp.ionosonde:G10145", "Ionosonde Stations", "MMM",
           "Access Constraints: None", "Use Constraints: None"]
missing = [n for n in needles if n not in text]
if missing:
    sys.exit(f"FATAL: NCEI ISO record lacks expected rights/scope text: {missing}")
print("license evidence ok: G10145 'Ionosonde Stations' lists MMM; 'Use Constraints: None', 'Access Constraints: None'")
EOF
mv "$iso.part" "$iso"

# Selected rows: doy, filename, url. Check every URL against the pinned prefix.
SEL="$DOWNLOAD_DIR/selected.tsv"
awk -F'\t' 'NR > 1 && $7 == "selected" {print $1 "\t" $3 "\t" $4 "\t" $8}' "$SOURCES" > "$SEL"
total="$(wc -l < "$SEL")"
[ "$total" -gt 0 ] || { echo "FATAL: no selected rows in sources.tsv" >&2; exit 1; }
while IFS=$'\t' read -r doy fname url size; do
  [ "$url" = "${URL_PREFIX}${doy}/ionogram/${fname}" ] || { echo "FATAL: unexpected URL $url" >&2; exit 1; }
  [ "$size" = "$FILE_SIZE" ] || { echo "FATAL: sources.tsv size $size for $fname" >&2; exit 1; }
done < "$SEL"
echo "selected files: $total"

# Batched resumable passes: one curl process per pass with connection reuse;
# files already at the exact size are skipped, short ones resume with -C -,
# oversized ones restart. Stalls abort via --speed-limit/--speed-time.
pass=0
while :; do
  cfg="$DOWNLOAD_DIR/curl_pass.cfg"
  : > "$cfg"
  need=0
  while IFS=$'\t' read -r doy fname url size; do
    out="$DOWNLOAD_DIR/$doy/$fname"
    have=0
    [ -f "$out" ] && have="$(stat -c %s "$out")"
    [ "$have" -eq "$FILE_SIZE" ] && continue
    [ "$have" -gt "$FILE_SIZE" ] && rm -f "$out"
    mkdir -p "$DOWNLOAD_DIR/$doy"
    printf 'url = "%s"\noutput = "%s"\n' "$url" "$out" >> "$cfg"
    need=$((need + 1))
  done < "$SEL"
  [ "$need" -eq 0 ] && break
  pass=$((pass + 1))
  if [ "$pass" -gt "$MAX_PASSES" ]; then
    echo "FATAL: $need files still incomplete after $MAX_PASSES passes" >&2
    exit 1
  fi
  echo "[$(date -Is)] pass $pass: fetching $need files"
  set +e
  curl --fail --location --silent --show-error -C - \
    --retry 10 --retry-delay 5 --connect-timeout 60 \
    --speed-limit 1024 --speed-time 120 \
    --max-filesize "$((FILE_SIZE + 65536))" \
    --user-agent "$UA" --config "$cfg"
  rc=$?
  set -e
  [ "$rc" -ne 0 ] && echo "curl pass $pass exit $rc; re-checking sizes" && sleep $((pass * 10))
done
rm -f "$DOWNLOAD_DIR/curl_pass.cfg"

python3 -I "$HELPER" validate-all --sources "$SOURCES" --downloads "$DOWNLOAD_DIR"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
