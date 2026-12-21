#!/usr/bin/env bash
# Fetch the 13 annual event-metadata CSVs of the GeoNet Seismic Benchmark
# Dataset (GNS Science / Earth Sciences NZ, AWS Open Data bucket
# s3://geonet-open-data, CC BY 3.0 NZ):
#   https://geonet-open-data.s3-ap-southeast-2.amazonaws.com/seismic-products/benchmark-dataset/event_dataset/metadata/metadata_events_<YYYY>.csv?versionId=<pinned>
# The bucket is versioned; every URL pins the S3 versionId observed on
# 2026-12-21 (objects last modified 2026-11-16), so a later republication
# cannot silently change the bytes. Each file is checked against its pinned
# size and multipart ETag (recomputed locally over 8 MiB parts, i.e. a full
# content check), its exact 63-column header and a final newline.
#
# Transport notes: through the proxy this S3 host ignores Range requests and
# answers 200 with the full body, so liveness/size checks use HEAD (curl -I),
# never a one-byte range GET. curl -C - is used, but when the server refuses
# to resume (curl exit 33) the partial file is discarded and the object is
# refetched from byte 0 (objects are 47-202 MB). Stall-bounded, no --max-time.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="geonet_benchmark_seismic_phase_pick_arrival_time_us_i64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/download_helper.py"
BASE="https://geonet-open-data.s3-ap-southeast-2.amazonaws.com"
PREFIX="seismic-products/benchmark-dataset/event_dataset/metadata"
UA="openzl-public-datasets-geonet-benchmark/1.0"
export PYTHONDONTWRITEBYTECODE=1

# year  versionId  size_bytes  multipart_etag   (ListObjectsV2 + HEAD, 2026-12-21)
PINS="2013 Araeu7BZg2BEJp1ycIvyxpcNXlMrKZXs 70372553 580d16e3233af28fa3908937d7c2594f-9
2014 MVdv0XiPdqcIdwc8fZEVqfew1pxkMfuB 46994749 13cd4691389221edc5ca5780ef7757ad-6
2015 Z8JXcRW3hAF53C90X5GCUMH8qIbz6sel 75933506 dd7aa8bba2bd213c111d95a9867f76d8-10
2016 xklv4cCwx6h5IeBRrf_SFHRaKpjnXoq5 146507917 ee8b97b712767394deb0848fcaeea8c4-18
2017 H9odrz.Qyhi70uJ5voP.O9KfmOQ9_D_V 110047922 2ed3e73d2e237d6801d7405df8edbf96-14
2018 Sm8NMPpofHU_PSJL.1KpJ5IErEZF8bBz 71996554 906bcecc02b6422b2b720cf54c9e6a0e-9
2019 Hf8o34Vsgn_Jm1nfwrypOwshnxfVy.hk 177622428 b575c5fe0ba6591627e87f6b1af981b6-22
2020 MIzg2gL_ijeAeFHLFfec4eYbPfwlZsqN 184545500 8ba9fb745bebf607dbad161ad83d8a41-22
2021 qHoujqhTGZ69yGn0oNw7Jz5MiVPI_JWm 187910819 1a04da5e96fa046e6940828dc5ed4535-23
2022 H9Z0XBD4Z3gVXDvw4RDYnEl8YEqXgenQ 155940440 21a8c43b070e02e56070d22d9cf1d4b7-19
2023 ICWcThmp87_8nZoR.jdjaTTOX9k6EHFC 145549350 b0c8b380338877715536081923bbe2b1-18
2024 56yPpIDdPfPy8EPB5FcprMVgRXH79ggH 184624557 66d192906e3e9450a178d9db51b6535b-23
2025 1pDrL59zB1XgeUs.s431S4mD4rTuG.iE 202304334 4c24c7f396ee8d2716a8bfe19fb21027-25"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"
printf '%s\n' "$PINS" > "$DOWNLOAD_DIR/pins.txt"

# Informational drift check of the current (unversioned) listing. The pinned
# versionIds keep the recipe reproducible, so drift is a loud warning only.
curl -fsS --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 120 -A "$UA" \
  -o "$DOWNLOAD_DIR/listing.xml.part" "$BASE/?list-type=2&prefix=$PREFIX/"
mv "$DOWNLOAD_DIR/listing.xml.part" "$DOWNLOAD_DIR/listing.xml"
python3 -I - "$DOWNLOAD_DIR/listing.xml" "$DOWNLOAD_DIR/pins.txt" <<'EOF'
import re, sys
s = open(sys.argv[1]).read()
cur = {m.group(1): (m.group(2), m.group(3)) for m in re.finditer(
    r"<Key>[^<]*metadata_events_(\d{4})\.csv</Key>.*?<ETag>(?:&quot;|\")(.*?)(?:&quot;|\")</ETag>.*?<Size>(\d+)</Size>", s)}
cur = {y: (e, int(z)) for y, (e, z) in cur.items()}
drift = 0
for line in open(sys.argv[2]).read().splitlines():
    y, _v, size, etag = line.split()
    if cur.get(y) != (etag, int(size)):
        drift += 1
        print(f"WARNING: current listing for {y} is {cur.get(y)}, pinned ({etag}, {size}); using pinned versionId")
extra = sorted(set(cur) - {l.split()[0] for l in open(sys.argv[2]).read().splitlines()})
if extra:
    print(f"WARNING: listing has unpinned years {extra} (not fetched)")
print(f"listing years={len(cur)} drifted={drift}")
EOF

fetched=0
cached=0
while read -r year version size etag <&3; do
  target="$DOWNLOAD_DIR/metadata_events_$year.csv"
  part="$target.part"
  unverified="$target.unverified"
  url="$BASE/$PREFIX/metadata_events_$year.csv?versionId=$version"
  if [[ -f "$target" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    if rows="$(python3 -I "$HELPER" validate "$target" "$size" "$etag")"; then
      cached=$((cached + 1)); echo "cached $year rows=$rows"; continue
    fi
    echo "cached $target failed validation; refetching"
    rm -f "$target"
  fi
  # A previous run that downloaded the full size but failed the ETag check
  # keeps the bytes here so a fixed validator does not need a refetch.
  if [[ -f "$unverified" ]]; then
    if rows="$(python3 -I "$HELPER" validate "$unverified" "$size" "$etag")"; then
      mv "$unverified" "$target"; fetched=$((fetched + 1)); echo "revalidated $year rows=$rows"; continue
    fi
    rm -f "$unverified"
  fi

  # Liveness and pin check by HEAD on the versioned URL.
  head_out="$(curl -fsSI --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 60 -A "$UA" "$url" | tr -d '\r')"
  head_len="$(printf '%s\n' "$head_out" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  head_etag="$(printf '%s\n' "$head_out" | awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' | tr -d '"')"
  if [[ "$head_len" != "$size" || "$head_etag" != "$etag" ]]; then
    echo "FATAL: HEAD $year gave length=$head_len etag=$head_etag, pinned $size $etag" >&2
    exit 1
  fi

  attempt=0
  while :; do
    attempt=$((attempt + 1))
    rc=0
    curl -fL -C - --retry 10 --retry-delay 5 --connect-timeout 30 \
      --speed-limit 1024 --speed-time 120 -sS -A "$UA" -o "$part" "$url" || rc=$?
    if [[ "$rc" -eq 0 ]]; then
      break
    fi
    if [[ "$rc" -eq 33 || "$rc" -eq 36 ]]; then
      echo "server refused to resume $year (curl rc=$rc); restarting from byte 0"
      rm -f "$part"
    else
      echo "curl rc=$rc for $year (attempt $attempt)"
    fi
    if (( attempt >= 4 )); then
      echo "FATAL: $year failed after $attempt attempts" >&2
      rm -f "$part"
      exit 1
    fi
    sleep $((10 * attempt))
  done
  got="$(stat -c %s "$part")"
  if [[ "$got" != "$size" ]]; then
    echo "FATAL: $year transferred $got bytes, pinned $size" >&2
    rm -f "$part"
    exit 1
  fi
  if ! rows="$(python3 -I "$HELPER" validate "$part" "$size" "$etag")"; then
    mv "$part" "$unverified"
    echo "FATAL: $year failed content validation (kept as $unverified)" >&2
    exit 1
  fi
  mv "$part" "$target"
  fetched=$((fetched + 1))
  echo "fetched $year rows=$rows bytes=$size"
done 3< "$DOWNLOAD_DIR/pins.txt"
echo "fetched=$fetched cached=$cached"

python3 -I "$HELPER" inventory "$DOWNLOAD_DIR" "$DOWNLOAD_DIR/pins.txt" > "$DOWNLOAD_DIR/download_inventory.tsv.tmp"
mv "$DOWNLOAD_DIR/download_inventory.tsv.tmp" "$DOWNLOAD_DIR/download_inventory.tsv"
awk -F'\t' 'NR>1{n++; b+=$3; r+=$6} END{printf "inventory files=%d bytes=%d data_lines=%d\n", n, b, r; if (n != 13) exit 1}' \
  "$DOWNLOAD_DIR/download_inventory.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
