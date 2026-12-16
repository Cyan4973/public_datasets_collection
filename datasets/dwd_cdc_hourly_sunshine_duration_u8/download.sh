#!/usr/bin/env bash
# Download the DWD CDC hourly sunshine-duration station zips (historical/,
# quality-controlled annual version) of the stations whose bis_datum in
# SD_Stundenwerte_Beschreibung_Stationen.txt is 2020 or later (289 zips,
# 247,703,364 bytes on 2026-12-15), plus the station list, the dataset
# description and the terms of use.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="dwd_cdc_hourly_sunshine_duration_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
ZIP_DIR="$DL_DIR/historical"
mkdir -p "$LOG_DIR" "$ZIP_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

BASE="https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/sun"
HIST="$BASE/historical/"
PINNED="$SCRIPT_DIR/scripts/pinned_files.tsv"
CURL_SMALL=(curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 300)
CURL_BIG=(curl -fsSL -C - --retry 10 --retry-delay 5 --connect-timeout 30 --speed-limit 1024 --speed-time 120)

# 1. Small documentation files (terms and description are byte-pinned).
"${CURL_SMALL[@]}" -o "$DL_DIR/Terms_of_use.txt" "https://opendata.dwd.de/climate_environment/CDC/Terms_of_use.txt"
"${CURL_SMALL[@]}" -o "$DL_DIR/DESCRIPTION_obsgermany_climate_hourly_sun_en.pdf" "$BASE/DESCRIPTION_obsgermany_climate_hourly_sun_en.pdf"
"${CURL_SMALL[@]}" -o "$DL_DIR/SD_Stundenwerte_Beschreibung_Stationen.txt" "${HIST}SD_Stundenwerte_Beschreibung_Stationen.txt"
"${CURL_SMALL[@]}" -o "$DL_DIR/historical_listing.html" "$HIST"

grep -q 'Creative Commons BY 4.0' "$DL_DIR/Terms_of_use.txt" || { echo "Terms_of_use.txt does not state CC BY 4.0"; exit 1; }
echo "85a0a5765c179c025c664603f76a5c27584cd716a4ae332c8147a111ea39ae73  $DL_DIR/Terms_of_use.txt" | sha256sum -c - \
  || echo "WARNING: Terms_of_use.txt changed since 2026-12-15 (still states CC BY 4.0); review the license text"
echo "951994ffe04da2bd970aa289d42b74302ea04c265540635e3f17b9106398a270  $DL_DIR/DESCRIPTION_obsgermany_climate_hourly_sun_en.pdf" | sha256sum -c - \
  || echo "WARNING: dataset description PDF changed since 2026-12-15 (v24.03)"
head -c 200 "$DL_DIR/SD_Stundenwerte_Beschreibung_Stationen.txt" | grep -q '^Stations_id von_datum bis_datum' \
  || { echo "station list header unexpected"; exit 1; }

# 2. Discover zips from the listing (end date taken from file names) and compare to the pin.
python3 -I "$SCRIPT_DIR/scripts/discover.py" "$DL_DIR/historical_listing.html" \
  "$DL_DIR/SD_Stundenwerte_Beschreibung_Stationen.txt" "$DL_DIR/discovered_files.tsv"
PLAN="$PINNED"
if ! cmp -s <(cut -f1,2 "$PINNED") <(cut -f1,2 "$DL_DIR/discovered_files.tsv"); then
  echo "Listing differs from scripts/pinned_files.tsv (annual version change?):"
  diff <(cut -f1,2 "$PINNED") <(cut -f1,2 "$DL_DIR/discovered_files.tsv") | head -40 || true
  if [[ "${ALLOW_LISTING_DRIFT:-0}" == "1" ]]; then
    echo "ALLOW_LISTING_DRIFT=1: using the discovered list instead of the pin"
    PLAN="$DL_DIR/discovered_files.tsv"
  else
    echo "Refusing to continue; rerun with ALLOW_LISTING_DRIFT=1 to take the new version (then update the pin and manifest)."
    exit 1
  fi
fi
cp "$PLAN" "$DL_DIR/plan.tsv"

# 3. Fetch zips (resumable), check exact size.
n=0; total=0
while IFS=$'\t' read -r name size _rest; do
  [[ "$name" == "file_name" || -z "$name" ]] && continue
  target="$ZIP_DIR/$name"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    :
  else
    rm -f "$target"
    "${CURL_BIG[@]}" -o "$target.part" "$HIST$name"
    got="$(stat -c %s "$target.part")"
    if [[ "$got" != "$size" ]]; then
      echo "size mismatch for $name: got $got expected $size"; rm -f "$target.part"; exit 1
    fi
    mv "$target.part" "$target"
  fi
  n=$((n + 1)); total=$((total + size))
  (( n % 50 == 0 )) && echo "[$(date -Is)] fetched $n zips ($total bytes)"
done < "$DL_DIR/plan.tsv"
echo "zips_present=$n zip_bytes=$total"

# 4. Semantic validation of every zip (CRC, members, header, station id); sha256 inventory.
python3 -I - "$DL_DIR" <<'PY'
import hashlib, sys, zipfile
from pathlib import Path

dl = Path(sys.argv[1])
zdir = dl / "historical"
plan = [l.split("\t") for l in (dl / "plan.tsv").read_text().splitlines()[1:] if l.strip()]
inv = ["file_name\tsize_bytes\tsha256\tproduct_member\tproduct_rows"]
HEADER = "STATIONS_ID;MESS_DATUM;QN_7;SD_SO;eor"
for name, size, *_ in plan:
    p = zdir / name
    sid = int(name.split("_")[2])
    data = p.read_bytes()
    if len(data) != int(size):
        sys.exit(f"{name}: size {len(data)} != {size}")
    sha = hashlib.sha256(data).hexdigest()
    with zipfile.ZipFile(p) as z:
        bad = z.testzip()
        if bad:
            sys.exit(f"{name}: CRC error in member {bad}")
        names = z.namelist()
        prod = [m for m in names if m.startswith("produkt_sd_stunde_") and m.endswith(".txt")]
        geraete = [m for m in names if m.startswith("Metadaten_Geraete_Stundensumme_Sonnenschein_") and m.endswith(".txt")]
        param = [m for m in names if m.startswith("Metadaten_Parameter_sd_stunde_") and m.endswith(".txt")]
        if len(prod) != 1 or len(geraete) != 1 or len(param) != 1:
            sys.exit(f"{name}: expected one product, one device and one parameter metadata member, got {prod} {geraete} {param}")
        lines = z.read(prod[0]).decode("latin-1").splitlines()
        if not lines or lines[0].strip() != HEADER:
            sys.exit(f"{name}: unexpected product header {lines[:1]}")
        if len(lines) < 2:
            sys.exit(f"{name}: empty product file")
        first = lines[1].split(";")
        if int(first[0]) != sid or len(first[1].strip()) != 10:
            sys.exit(f"{name}: first row {lines[1]!r} does not match station {sid}")
        if not z.read(geraete[0]).decode("latin-1").startswith("Stations_ID;Stationsname;"):
            sys.exit(f"{name}: device metadata header unexpected")
        if not z.read(param[0]).decode("latin-1").startswith("Stations_ID;Von_Datum;Bis_Datum;"):
            sys.exit(f"{name}: parameter metadata header unexpected")
    inv.append(f"{name}\t{size}\t{sha}\t{prod[0]}\t{len(lines) - 1}")
(dl / "download_inventory.tsv").write_text("\n".join(inv) + "\n")
print(f"semantic_validation=ok zips={len(plan)}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
