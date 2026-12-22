#!/usr/bin/env bash
# Fetch the USGS ScienceBase data release "An Updated Catalog of Low-Frequency
# Earthquakes Along the San Andreas Fault Near Parkfield, California"
# (Shelly 2024, doi:10.5066/P13CPJFU, ScienceBase item 67069991d34ef5df0d802308):
#   - item JSON (license 'rights' field + file list with MD5/size), small
#   - SanAndreas_LFEcatalog.xml (FGDC metadata: column definitions, use
#     constraints), 16,051 bytes, MD5 5507cb79fcf5e0824ce5a265e751ec5e
#   - LFEcat_Apr2001-Apr2024.csv (the catalog), 129,028,547 bytes,
#     MD5 ab7c20aa07c8cb4b51c1d3991688de0c
# The ScienceBase file server ignores Range requests (returns 200 with the
# whole body), so `curl -C -` resume may restart from zero; the transfer is
# still stall-bounded (no hard --max-time) and written to .part, then renamed
# only after size + MD5 + header validation. sha256 of every file is recorded
# in download_inventory.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_shelly_parkfield_lfe_detection_time_ms_i64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-usgs-lfe/1.0"
export PYTHONDONTWRITEBYTECODE=1

ITEM_ID="67069991d34ef5df0d802308"
ITEM_URL="https://www.sciencebase.gov/catalog/item/${ITEM_ID}?format=json"
XML_URL="https://www.sciencebase.gov/catalog/file/get/${ITEM_ID}?f=__disk__9d%2Ff2%2F2e%2F9df22ea6322504b00f030453cc5567721e96fad3"
CSV_URL="https://www.sciencebase.gov/catalog/file/get/${ITEM_ID}?f=__disk__b0%2F3f%2F4f%2Fb03f4f333e893612a27c4b900311093bbaa207e0"
XML_NAME="SanAndreas_LFEcatalog.xml"
XML_SIZE=16051
XML_MD5="5507cb79fcf5e0824ce5a265e751ec5e"
CSV_NAME="LFEcat_Apr2001-Apr2024.csv"
CSV_SIZE=129028547
CSV_MD5="ab7c20aa07c8cb4b51c1d3991688de0c"
CSV_HEADER="year,month,day,s_of_day,hr,min,sec,ccsum,meancc,med_cc,seqday,ID,latitude,longitude,depth,n_chan"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Item JSON (always refreshed; small). Must still list the pinned files and
#    the CC0 rights statement.
curl -fsSL --retry 8 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
  --max-time 120 -A "$UA" -o "$DOWNLOAD_DIR/item.json.part" "$ITEM_URL"
mv "$DOWNLOAD_DIR/item.json.part" "$DOWNLOAD_DIR/item.json"
python3 -I - "$DOWNLOAD_DIR/item.json" "$XML_NAME" "$XML_SIZE" "$XML_MD5" "$CSV_NAME" "$CSV_SIZE" "$CSV_MD5" <<'EOF'
import json, sys
path, xn, xs, xm, cn, cs, cm = sys.argv[1:]
d = json.load(open(path))
assert d.get("id") == "67069991d34ef5df0d802308", "unexpected item id"
rights = d.get("rights") or ""
assert "Creative Commons Zero" in rights, f"rights field changed: {rights!r}"
files = {f["name"]: f for f in d.get("files", [])}
for name, size, md5 in ((xn, xs, xm), (cn, cs, cm)):
    f = files.get(name)
    assert f is not None, f"item no longer lists {name}"
    assert int(f["size"]) == int(size), f"{name}: listed size {f['size']} != pinned {size}"
    assert f["checksum"]["value"] == md5, f"{name}: listed MD5 {f['checksum']['value']} != pinned {md5}"
print("item_json=ok rights=CC0 files_pinned=2")
EOF

fetch_pinned() {  # url name size md5 [stall-bounded]
  local url="$1" name="$2" size="$3" md5="$4"
  local target="$DOWNLOAD_DIR/$name" part="$DOWNLOAD_DIR/$name.part"
  if [[ -f "$target" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    if [[ "$(stat -c %s "$target")" == "$size" && "$(md5sum "$target" | cut -d' ' -f1)" == "$md5" ]]; then
      echo "cached $name ok"
      return 0
    fi
    echo "cached $name failed size/MD5; refetching"
    rm -f "$target"
  fi
  local attempt=0
  while :; do
    attempt=$((attempt + 1))
    # The server ignores Range; if a partial .part exists, curl -C - may get a
    # full 200 body. Drop a partial whose resume would corrupt the file.
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") >= size )); then rm -f "$part"; fi
    if curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --max-filesize 200000000 -sS -A "$UA" -o "$part" "$url"; then
      if [[ "$(stat -c %s "$part")" == "$size" && "$(md5sum "$part" | cut -d' ' -f1)" == "$md5" ]]; then
        mv "$part" "$target"
        echo "fetched $name bytes=$size md5=$md5"
        return 0
      fi
      echo "attempt $attempt: $name size=$(stat -c %s "$part") md5=$(md5sum "$part" | cut -d' ' -f1) mismatch; discarding"
    else
      echo "attempt $attempt: curl failed for $name"
    fi
    rm -f "$part"
    if (( attempt >= 4 )); then
      echo "FATAL: $name failed after $attempt attempts" >&2
      exit 1
    fi
    sleep $((15 * attempt))
  done
}

fetch_pinned "$XML_URL" "$XML_NAME" "$XML_SIZE" "$XML_MD5"
fetch_pinned "$CSV_URL" "$CSV_NAME" "$CSV_SIZE" "$CSV_MD5"

# 2. Semantic validation: FGDC XML is the expected metadata; CSV has the exact
#    header, 16 fields per row, parseable time fields on the 0.05 s lattice.
python3 -I - "$DOWNLOAD_DIR/$XML_NAME" "$DOWNLOAD_DIR/$CSV_NAME" "$CSV_HEADER" <<'EOF'
import re, sys
xml_path, csv_path, header = sys.argv[1:]
x = open(xml_path, encoding="utf-8").read()
assert "Low-Frequency Earthquakes" in x and "<useconst>" in x, "FGDC XML content unexpected"
assert "s_of_day" in x and "Family identifier code" in x, "FGDC XML lacks column definitions"
rows = 0
fams = set()
with open(csv_path, "rb") as f:
    first = f.readline().decode("ascii").rstrip("\r\n")
    assert first == header, f"CSV header changed: {first!r}"
    for line in f:
        p = line.rstrip(b"\r\n").split(b",")
        assert len(p) == 16, f"row {rows + 2}: {len(p)} fields"
        ip, _, fp = p[3].partition(b".")
        assert ip.isdigit() and (fp == b"" or fp.isdigit()), f"row {rows + 2}: bad s_of_day {p[3]!r}"
        cs = int(ip) * 100 + int((fp + b"00")[:2])
        assert len(fp) <= 2 or set(fp[2:]) <= {48}, f"row {rows + 2}: s_of_day precision {p[3]!r}"
        assert cs % 5 == 0, f"row {rows + 2}: s_of_day off 0.05 s lattice {p[3]!r}"
        fams.add(p[11])
        rows += 1
assert rows > 1_000_000, f"only {rows} rows"
assert len(fams) >= 50, f"only {len(fams)} families"
print(f"csv_validation=ok rows={rows} families={len(fams)}")
EOF

{
  printf 'file\tbytes\tmd5\tsha256\n'
  for n in item.json "$XML_NAME" "$CSV_NAME"; do
    printf '%s\t%s\t%s\t%s\n' "$n" "$(stat -c %s "$DOWNLOAD_DIR/$n")" \
      "$(md5sum "$DOWNLOAD_DIR/$n" | cut -d' ' -f1)" "$(sha256sum "$DOWNLOAD_DIR/$n" | cut -d' ' -f1)"
  done
} > "$DOWNLOAD_DIR/download_inventory.tsv"
cat "$DOWNLOAD_DIR/download_inventory.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
