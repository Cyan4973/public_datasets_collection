#!/usr/bin/env bash
# Download the MeteoSwiss OGD pollen hourly historical CSVs (automatic network,
# 2023-01-01 onward) for the 15 stations of ogd-pollen_meta_stations.csv, plus
# the three metadata CSVs, the STAC item listing (published sha256 multihashes)
# and the MeteoSwiss terms of use.
# On 2026-12-24: 15 station files, 14,016,669 bytes (+ ~0.1 MB metadata/STAC/terms).
# The server ignores HTTP Range, so files are fetched whole (they are < 1 MB each).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="meteoswiss_ogd_pollen_hourly_airborne_concentration_u16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
CSV_DIR="$DL_DIR/hourly"
mkdir -p "$LOG_DIR" "$CSV_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

BASE="https://data.geo.admin.ch/ch.meteoschweiz.ogd-pollen"
STAC="https://data.geo.admin.ch/api/stac/v1/collections/ch.meteoschweiz.ogd-pollen"
TOU="https://opendatadocs.meteoswiss.ch/general/terms-of-use"
PINNED="$SCRIPT_DIR/scripts/pinned_files.tsv"
CURL=(curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 600)

fetch() {  # fetch URL DEST (whole file via .part, atomic rename)
  rm -f "$2.part"
  "${CURL[@]}" -o "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. License page, STAC listing (checksums), metadata CSVs.
fetch "$TOU" "$DL_DIR/terms_of_use.html"
grep -q 'CC BY 4.0' "$DL_DIR/terms_of_use.html" || { echo "terms of use page does not state CC BY 4.0"; exit 1; }
fetch "$STAC" "$DL_DIR/stac_collection.json"
fetch "$STAC/items?limit=100" "$DL_DIR/stac_items.json"
for f in ogd-pollen_meta_stations.csv ogd-pollen_meta_parameters.csv ogd-pollen_meta_datainventory.csv; do
  fetch "$BASE/$f" "$DL_DIR/$f"
done

# 2. Resolve the live published checksum of each pinned file; check metadata.
#    Writes plan.tsv (station, file, expected sha256). Drift from the pin is
#    reported; STRICT_PIN=1 refuses it.
python3 -I - "$DL_DIR" "$PINNED" "${STRICT_PIN:-0}" <<'PY'
import csv, io, json, sys
from pathlib import Path

dl, pinned_path, strict = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3] == "1"
PARAMS = ["kaalnuh0", "kabetuh0", "kacoryh0", "kafaguh0", "kafraxh0", "kaquerh0", "khpoach0"]

coll = json.loads((dl / "stac_collection.json").read_text())
if "CC-BY" not in str(coll.get("license", "")):
    sys.exit(f"STAC collection license unexpected: {coll.get('license')!r}")

lines = pinned_path.read_text().splitlines()
head = lines[0].split("\t")
pinned = [dict(zip(head, l.split("\t"))) for l in lines[1:] if l.strip()]
stations = {p["station_abbr"] for p in pinned}

def read_meta(name):
    text = (dl / name).read_bytes().decode("latin-1")
    return list(csv.DictReader(io.StringIO(text), delimiter=";"))

# Collection-level metadata checksums (multihash 0x12 0x20 = sha256).
import hashlib
for name, asset in coll.get("assets", {}).items():
    p = dl / name
    if p.exists():
        cs = asset.get("file:checksum", "")
        got = hashlib.sha256(p.read_bytes()).hexdigest()
        if cs.startswith("1220") and cs[4:] != got:
            sys.exit(f"{name}: sha256 {got} != STAC {cs[4:]}")

meta_st = {r["station_abbr"] for r in read_meta("ogd-pollen_meta_stations.csv")}
if not stations <= meta_st:
    sys.exit(f"pinned stations missing from ogd-pollen_meta_stations.csv: {sorted(stations - meta_st)}")
if meta_st - stations:
    print(f"NOTE: meta_stations lists stations not in the pin (not collected): {sorted(meta_st - stations)}")

params = {r["parameter_shortname"]: r for r in read_meta("ogd-pollen_meta_parameters.csv")}
for p in PARAMS:
    r = params.get(p)
    if not r or r["parameter_granularity"] != "H" or r["parameter_datatype"] != "Integer" or r["parameter_decimals"] != "0" or not r["parameter_unit"].startswith("No/m"):
        sys.exit(f"parameter {p} missing or not an hourly integer: {r}")

inv = {}
for r in read_meta("ogd-pollen_meta_datainventory.csv"):
    inv[(r["station_abbr"], r["parameter_shortname"])] = r
for s in sorted(stations):
    for p in PARAMS:
        r = inv.get((s, p))
        if not r or not r["data_since"].startswith("01.01.2023"):
            sys.exit(f"datainventory: {s} {p} missing or not starting 01.01.2023: {r}")
print(f"metadata_ok stations={len(stations)} params={len(PARAMS)}")

items = {f["id"]: f for f in json.loads((dl / "stac_items.json").read_text())["features"]}
plan = ["station_abbr\tfile_name\tsha256\tsize_pinned"]
drift = []
for p in pinned:
    item = items.get(p["station_abbr"].lower())
    if item is None or p["file_name"] not in item["assets"]:
        sys.exit(f"STAC listing has no asset {p['file_name']}")
    cs = item["assets"][p["file_name"]].get("file:checksum", "")
    if not cs.startswith("1220") or len(cs) != 68:
        sys.exit(f"{p['file_name']}: unexpected checksum format {cs!r}")
    live = cs[4:]
    if live != p["sha256"]:
        drift.append(p["file_name"])
    plan.append(f"{p['station_abbr']}\t{p['file_name']}\t{live}\t{p['size_bytes']}")
if drift:
    print(f"NOTE: {len(drift)} file(s) republished since the 2026-02-19 pin: {drift}")
    print("The build keeps only 2023-01-01..2025-12-31 rows, so appended 2026 rows do not change output;")
    print("revised values would, and verify.sh would then report a manifest mismatch.")
    if strict:
        sys.exit("STRICT_PIN=1: refusing drifted files")
(dl / "plan.tsv").write_text("\n".join(plan) + "\n")
PY

# 3. Fetch each station file (whole; skipped when already present with the expected sha256).
n=0; total=0
while IFS=$'\t' read -r stn name sha _size; do
  [[ "$stn" == "station_abbr" || -z "$stn" ]] && continue
  target="$CSV_DIR/$name"
  lower="$(echo "$stn" | tr 'A-Z' 'a-z')"
  if [[ ! -f "$target" ]] || ! echo "$sha  $target" | sha256sum -c --status -; then
    fetch "$BASE/$lower/$name" "$target"
    echo "$sha  $target" | sha256sum -c --status - || { echo "sha256 mismatch for $name"; rm -f "$target"; exit 1; }
  fi
  n=$((n + 1)); total=$((total + $(stat -c %s "$target")))
done < "$DL_DIR/plan.tsv"
echo "files_present=$n bytes=$total"

# 4. Semantic validation: header by name, station column, first timestamp,
#    row shape; record the inventory.
python3 -I - "$DL_DIR" <<'PY'
import hashlib, sys
from pathlib import Path

dl = Path(sys.argv[1])
EXPECTED = {"station_abbr", "reference_timestamp", "kaalnuh0", "kabetuh0", "kacoryh0",
            "kafaguh0", "kafraxh0", "kaquerh0", "khpoach0"}
lines = (dl / "plan.tsv").read_text().splitlines()
inv = ["station_abbr\tfile_name\tsize_bytes\tsha256\tdata_rows\tfirst_timestamp\tlast_timestamp"]
for l in lines[1:]:
    if not l.strip():
        continue
    stn, name, sha, _ = l.split("\t")
    data = (dl / "hourly" / name).read_bytes()
    rows = data.decode("latin-1").splitlines()
    header = rows[0].split(";")
    if set(header) != EXPECTED or len(header) != len(EXPECTED):
        sys.exit(f"{name}: unexpected header {rows[0]!r}")
    body = [r for r in rows[1:] if r.strip()]
    if len(body) < 20000:
        sys.exit(f"{name}: only {len(body)} data rows")
    si, ti = header.index("station_abbr"), header.index("reference_timestamp")
    for r in (body[0], body[len(body) // 2], body[-1]):
        f = r.split(";")
        if len(f) != len(header) or f[si] != stn:
            sys.exit(f"{name}: bad row {r!r}")
    first, last = body[0].split(";")[ti], body[-1].split(";")[ti]
    if not first.startswith("01.01.2023"):
        sys.exit(f"{name}: first timestamp {first!r} is not 01.01.2023")
    inv.append(f"{stn}\t{name}\t{len(data)}\t{hashlib.sha256(data).hexdigest()}\t{len(body)}\t{first}\t{last}")
(dl / "download_inventory.tsv").write_text("\n".join(inv) + "\n")
print(f"semantic_validation=ok files={len(inv) - 1}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
