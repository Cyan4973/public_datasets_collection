#!/usr/bin/env bash
# Download all DWD CDC hourly weather_phenomena station zips (historical/, the
# quality-controlled annual version: 303 zips, 286,748,057 bytes, all dated
# 10-Jun-2026, listing of 2026-12-16), plus the station list, the dataset
# description, the weather-code description and the terms of use.
# recent/ (rolling 500 days, quality control unfinished, overlaps historical/) is not used.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="dwd_cdc_hourly_present_weather_ww_code_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
ZIP_DIR="$DL_DIR/historical"
mkdir -p "$LOG_DIR" "$ZIP_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

BASE="https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/weather_phenomena"
HIST="$BASE/historical/"
PINNED="$SCRIPT_DIR/scripts/pinned_files.tsv"
CURL_SMALL=(curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 300)
CURL_BIG=(curl -fsSL -C - --retry 10 --retry-delay 5 --connect-timeout 30 --speed-limit 1024 --speed-time 120)

# 1. Small documentation files (checked against 2026-12-16 hashes; drift only warns, except the license text).
"${CURL_SMALL[@]}" -o "$DL_DIR/Terms_of_use.txt" "https://opendata.dwd.de/climate_environment/CDC/Terms_of_use.txt"
"${CURL_SMALL[@]}" -o "$DL_DIR/DESCRIPTION_obsgermany_climate_hourly_weather_phenomena_en.pdf" "$BASE/DESCRIPTION_obsgermany_climate_hourly_weather_phenomena_en.pdf"
"${CURL_SMALL[@]}" -o "$DL_DIR/Wetter_Beschreibung.txt" "$BASE/recent/Wetter_Beschreibung.txt"
"${CURL_SMALL[@]}" -o "$DL_DIR/WW_Stundenwerte_Beschreibung_Stationen.txt" "${HIST}WW_Stundenwerte_Beschreibung_Stationen.txt"
"${CURL_SMALL[@]}" -o "$DL_DIR/historical_listing.html" "$HIST"

grep -q 'Creative Commons BY 4.0' "$DL_DIR/Terms_of_use.txt" || { echo "Terms_of_use.txt does not state CC BY 4.0"; exit 1; }
echo "85a0a5765c179c025c664603f76a5c27584cd716a4ae332c8147a111ea39ae73  $DL_DIR/Terms_of_use.txt" | sha256sum -c - \
  || echo "WARNING: Terms_of_use.txt changed since 2026-12-16 (still states CC BY 4.0); review the license text"
echo "2a1c0e05b2ccc4137a7ff2ef336fc69df8d38fd74b97952a0e9a5f1a2358d8eb  $DL_DIR/DESCRIPTION_obsgermany_climate_hourly_weather_phenomena_en.pdf" | sha256sum -c - \
  || echo "WARNING: dataset description PDF changed since 2026-12-16 (v24.03)"
echo "d1ea53a10a8ecf10898cae9f5e5e74bd0a727f3e3b284b94f02f3811cecadf55  $DL_DIR/Wetter_Beschreibung.txt" | sha256sum -c - \
  || echo "WARNING: Wetter_Beschreibung.txt (weather code table) changed since 2026-12-16"
grep -aq '^-1;Wetter wurde nicht gemeldet;' "$DL_DIR/Wetter_Beschreibung.txt" \
  || { echo "Wetter_Beschreibung.txt no longer defines WW=-1 as 'not reported'"; exit 1; }
head -c 200 "$DL_DIR/WW_Stundenwerte_Beschreibung_Stationen.txt" | grep -q '^Stations_id von_datum bis_datum' \
  || { echo "station list header unexpected"; exit 1; }

# 2. Discover zips from the listing and compare to the pin (name and size).
python3 -I "$SCRIPT_DIR/scripts/discover.py" "$DL_DIR/historical_listing.html" \
  "$DL_DIR/WW_Stundenwerte_Beschreibung_Stationen.txt" "$DL_DIR/discovered_files.tsv"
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
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -ge "$size" ]]; then rm -f "$target.part"; fi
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
plan = [l.split("\t") for l in (dl / "plan.tsv").read_text(encoding="utf-8").splitlines()[1:] if l.strip()]
inv = ["file_name\tsize_bytes\tsha256\tproduct_member\tproduct_rows"]
HEADER = ["STATIONS_ID", "MESS_DATUM", "QN_8", "WW", "WW_Text", "eor"]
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
        prod = [m for m in names if m.startswith("produkt_ww_stunde_") and m.endswith(".txt")]
        param = [m for m in names if m.startswith("Metadaten_Parameter_ww_stunde_") and m.endswith(".txt")]
        if len(prod) != 1 or len(param) != 1:
            sys.exit(f"{name}: expected one product and one parameter metadata member, got {prod} {param}")
        lines = z.read(prod[0]).decode("latin-1").splitlines()
        if not lines or [c.strip() for c in lines[0].split(";")] != HEADER:
            sys.exit(f"{name}: unexpected product header {lines[:1]}")
        if len(lines) < 2:
            sys.exit(f"{name}: empty product file")
        first = lines[1].split(";")
        if len(first) != 6 or int(first[0]) != sid or len(first[1].strip()) != 10:
            sys.exit(f"{name}: first row {lines[1]!r} does not match station {sid}")
        if not z.read(param[0]).decode("latin-1").startswith("Stations_ID;Von_Datum;Bis_Datum;"):
            sys.exit(f"{name}: parameter metadata header unexpected")
    inv.append(f"{name}\t{size}\t{sha}\t{prod[0]}\t{len(lines) - 1}")
(dl / "download_inventory.tsv").write_text("\n".join(inv) + "\n")
print(f"semantic_validation=ok zips={len(plan)}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
