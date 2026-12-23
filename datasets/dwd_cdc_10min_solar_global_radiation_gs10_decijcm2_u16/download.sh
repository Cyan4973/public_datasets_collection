#!/usr/bin/env bash
# Download the DWD CDC 10-minute solar station files (historical/) that carry
# GS_10 global radiation, for the 2010-2019 and 2020-2025 windows, plus the
# per-station metadata zips used to select them, the station list, the
# dataset description and the terms of use.
# On 2026-12-23: 246 zips, 494,788,685 bytes (+ ~1.7 MB metadata zips).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="dwd_cdc_10min_solar_global_radiation_gs10_decijcm2_u16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
ZIP_DIR="$DL_DIR/historical"
META_DIR="$DL_DIR/meta_data"
mkdir -p "$LOG_DIR" "$ZIP_DIR" "$META_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

BASE="https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/10_minutes/solar"
HIST="$BASE/historical/"
META="$BASE/meta_data/"
PINNED="$SCRIPT_DIR/scripts/pinned_files.tsv"
CURL_SMALL=(curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 300)
CURL_BIG=(curl -fsSL -C - --retry 10 --retry-delay 5 --connect-timeout 30 --speed-limit 1024 --speed-time 120)

# 1. Documentation, license, listings.
"${CURL_SMALL[@]}" -o "$DL_DIR/Terms_of_use.txt" "https://opendata.dwd.de/climate_environment/CDC/Terms_of_use.txt"
"${CURL_SMALL[@]}" -o "$DL_DIR/DESCRIPTION_obsgermany_climate_10min_solar_en.pdf" "$BASE/DESCRIPTION_obsgermany_climate_10min_solar_en.pdf"
"${CURL_SMALL[@]}" -o "$DL_DIR/zehn_min_sd_Beschreibung_Stationen.txt" "${HIST}zehn_min_sd_Beschreibung_Stationen.txt"
"${CURL_SMALL[@]}" -o "$DL_DIR/historical_listing.html" "$HIST"
"${CURL_SMALL[@]}" -o "$DL_DIR/meta_data_listing.html" "$META"

grep -q 'Creative Commons BY 4.0' "$DL_DIR/Terms_of_use.txt" || { echo "Terms_of_use.txt does not state CC BY 4.0"; exit 1; }
echo "85a0a5765c179c025c664603f76a5c27584cd716a4ae332c8147a111ea39ae73  $DL_DIR/Terms_of_use.txt" | sha256sum -c - \
  || echo "WARNING: Terms_of_use.txt changed since 2026-12-23 (still states CC BY 4.0); review the license text"
echo "727ce34c811e3e93604d8041da093c969b9f9cd24210a06d459a3cc63265d5b3  $DL_DIR/DESCRIPTION_obsgermany_climate_10min_solar_en.pdf" | sha256sum -c - \
  || echo "WARNING: dataset description PDF changed since 2026-12-23"
head -c 5 "$DL_DIR/DESCRIPTION_obsgermany_climate_10min_solar_en.pdf" | grep -q '%PDF' || { echo "description is not a PDF"; exit 1; }
head -c 200 "$DL_DIR/zehn_min_sd_Beschreibung_Stationen.txt" | grep -q '^Stations_id von_datum bis_datum' \
  || { echo "station list header unexpected"; exit 1; }

# 2. Per-station metadata zips (small; Metadaten_Parameter states GS_10 intervals).
python3 -I "$SCRIPT_DIR/scripts/discover.py" meta-plan "$DL_DIR/meta_data_listing.html" "$DL_DIR/meta_plan.tsv"
nm=0
while IFS=$'\t' read -r name size _rest; do
  [[ "$name" == "file_name" || -z "$name" ]] && continue
  target="$META_DIR/$name"
  if [[ ! -f "$target" || "$(stat -c %s "$target")" != "$size" ]]; then
    "${CURL_SMALL[@]}" -o "$target.part" "$META$name"
    got="$(stat -c %s "$target.part")"
    [[ "$got" == "$size" ]] || { echo "size mismatch for $name: got $got expected $size"; rm -f "$target.part"; exit 1; }
    mv "$target.part" "$target"
  fi
  nm=$((nm + 1))
done < "$DL_DIR/meta_plan.tsv"
echo "meta_zips_present=$nm"
python3 -I - "$DL_DIR" <<'PY'
import sys, zipfile
from pathlib import Path
dl = Path(sys.argv[1])
names = [l.split("\t")[0] for l in (dl / "meta_plan.tsv").read_text().splitlines()[1:] if l.strip()]
for n in names:
    with zipfile.ZipFile(dl / "meta_data" / n) as z:
        if z.testzip():
            sys.exit(f"{n}: CRC error")
print(f"meta_zip_validation=ok n={len(names)}")
PY

# 3. Select the GS_10 files from the listing (names, dates and sizes are
#    discovered, never hard-coded; the 2020-2025 files are refreshed yearly).
python3 -I "$SCRIPT_DIR/scripts/discover.py" select "$DL_DIR/historical_listing.html" "$META_DIR" "$DL_DIR/discovered_files.tsv"
if ! cmp -s <(cut -f1,2 "$PINNED") <(cut -f1,2 "$DL_DIR/discovered_files.tsv"); then
  echo "NOTE: selection differs from scripts/pinned_files.tsv (resolved 2026-12-23):"
  diff <(cut -f1,2 "$PINNED") <(cut -f1,2 "$DL_DIR/discovered_files.tsv") | head -40 || true
  if [[ "${STRICT_PIN:-0}" == "1" ]]; then
    echo "STRICT_PIN=1: refusing to continue with a drifted selection"; exit 1
  fi
  echo "Using the discovered selection (set STRICT_PIN=1 to refuse drift); update the pin and manifest after the build."
fi
cp "$DL_DIR/discovered_files.tsv" "$DL_DIR/plan.tsv"

# 4. Fetch the selected zips (resumable), exact size check; drop files no longer planned.
python3 -I - "$DL_DIR" <<'PY'
import sys
from pathlib import Path
dl = Path(sys.argv[1])
keep = {l.split("\t")[0] for l in (dl / "plan.tsv").read_text().splitlines()[1:] if l.strip()}
for p in (dl / "historical").iterdir():
    base = p.name[:-5] if p.name.endswith(".part") else p.name
    if base not in keep:
        print(f"removing unplanned {p.name}")
        p.unlink()
PY
n=0; total=0
while IFS=$'\t' read -r name size _rest; do
  [[ "$name" == "file_name" || -z "$name" ]] && continue
  target="$ZIP_DIR/$name"
  if [[ ! -f "$target" || "$(stat -c %s "$target")" != "$size" ]]; then
    rm -f "$target"
    "${CURL_BIG[@]}" -o "$target.part" "$HIST$name"
    got="$(stat -c %s "$target.part")"
    if [[ "$got" != "$size" ]]; then
      echo "size mismatch for $name: got $got expected $size"; rm -f "$target.part"; exit 1
    fi
    mv "$target.part" "$target"
  fi
  n=$((n + 1)); total=$((total + size))
  (( n % 25 == 0 )) && echo "[$(date -Is)] fetched $n zips ($total bytes)"
done < "$DL_DIR/plan.tsv"
echo "zips_present=$n zip_bytes=$total"

# 5. Semantic validation of every zip (CRC, product member, header, station id,
#    first timestamp inside the decade window); sha256 inventory (DWD publishes no checksums).
python3 -I - "$DL_DIR" <<'PY'
import hashlib, re, sys, zipfile
from pathlib import Path

dl = Path(sys.argv[1])
lines = (dl / "plan.tsv").read_text().splitlines()
head = lines[0].split("\t")
plan = [dict(zip(head, l.split("\t"))) for l in lines[1:] if l.strip()]
HEADER = ["STATIONS_ID", "MESS_DATUM", "QN", "DS_10", "GS_10", "SD_10", "LS_10", "eor"]
inv = ["file_name\tsize_bytes\tsha256\tproduct_member\tproduct_rows"]
for r in plan:
    name, sid = r["file_name"], int(r["station_id"])
    p = dl / "historical" / name
    data = p.read_bytes()
    if len(data) != int(r["size_bytes"]):
        sys.exit(f"{name}: size {len(data)} != {r['size_bytes']}")
    with zipfile.ZipFile(p) as z:
        bad = z.testzip()
        if bad:
            sys.exit(f"{name}: CRC error in member {bad}")
        prod = [m for m in z.namelist() if re.fullmatch(r"produkt_zehn_min_sd_\d{8}_\d{8}_\d{5}\.txt", m)]
        if len(prod) != 1:
            sys.exit(f"{name}: expected one produkt_zehn_min_sd member, got {z.namelist()}")
        text = z.read(prod[0]).decode("latin-1")
    rows = text.splitlines()
    if [x.strip() for x in rows[0].split(";")] != HEADER:
        sys.exit(f"{name}: unexpected product header {rows[0]!r}")
    if len(rows) < 2:
        sys.exit(f"{name}: empty product file")
    first = [x.strip() for x in rows[1].split(";")]
    if int(first[0]) != sid or len(first[1]) != 12 or first[1][:4] < r["window"][:4]:
        sys.exit(f"{name}: first row {rows[1]!r} does not match station/period")
    inv.append(f"{name}\t{len(data)}\t{hashlib.sha256(data).hexdigest()}\t{prod[0]}\t{len(rows) - 1}")
(dl / "download_inventory.tsv").write_text("\n".join(inv) + "\n")
print(f"semantic_validation=ok zips={len(plan)}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
