#!/usr/bin/env bash
# Fetch the pinned MSL SAM gas-chromatograph raw TCD Level-0 products listed
# in sources.tsv: all 65 PDS3 .lbl labels (418,097 bytes) and the .tab tables
# of the 56 products whose label does not say "no TCD" (459,719,216 bytes),
# plus the level0 collection inventory (~555 KB). Total ~460.7 MB.
#
# Validation (the host answers bad names with an HTTP 200 HTML page, so
# transport success is never trusted):
# - sources.tsv must match its pinned SHA-256 and internal consistency rules;
# - every pinned LIDVID must still be listed in the current inventory;
# - every label must match its pinned SHA-256 and pass scripts/samgc.py
#   check_label (product id, experiment id, sol, GC column, FILE_RECORDS,
#   46-byte fixed records, 5 columns with the exact upstream names, GC1 at
#   START_BYTE 15 / BYTES 5);
# - every table must have its pinned size (= FILE_RECORDS x 46, rejecting
#   truncation), the exact header row, and every record must have the fixed
#   comma/CRLF layout with GC1 an unsigned decimal integer in 0..65535.
#   Any failure is fatal.
# Resumable: validated files are kept; partial .part files resume (curl -C -).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_msl_sam_gc_tcd_raw_chromatogram_u16"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_DIR/downloads/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
PARALLEL="${DOWNLOAD_PARALLEL:-4}"
INVENTORY_URL="https://pds-geosciences.wustl.edu/msl/msl-m-sam-2-rdr-l0-v1/mslsam_1xxx/data/collection_data_level0_inventory.csv"
PINNED_INVENTORY_SHA256="3db3cbc0de0d1e6e70d781c639fe7d89b4880b6812fde6ffe909a1d5f2b24313"
EXPECTED_SOURCES_SHA256="e9eb78e85a671f92a6afc2d6fe75b0b13110f8ea079b4cd273d32174863efa4c"
EXPECTED_PRODUCTS=65
EXPECTED_TABS=56
EXPECTED_BYTES=460137313

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start candidate=$CANDIDATE_ID parallel=$PARALLEL"

actual_sha="$(sha256sum "$SOURCES" | cut -d' ' -f1)"
[[ "$actual_sha" == "$EXPECTED_SOURCES_SHA256" ]] || { echo "sources.tsv SHA-256 changed: $actual_sha" >&2; exit 1; }

# Validate the source plan before any network I/O.
python3 -I -B - "$SOURCES" "$EXPECTED_PRODUCTS" "$EXPECTED_TABS" "$EXPECTED_BYTES" <<'PY'
import csv, re, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""), delimiter="\t"))
if len(rows) != int(sys.argv[2]) or [int(r["ordinal"]) for r in rows] != list(range(1, len(rows) + 1)):
    raise SystemExit("pinned product count or order changed")
fetch = [r for r in rows if r["fetch_tab"] == "1"]
if len(fetch) != int(sys.argv[3]):
    raise SystemExit("pinned table count changed")
total = sum(int(r["tab_bytes"]) for r in fetch) + sum(int(r["lbl_bytes"]) for r in rows)
if total != int(sys.argv[4]):
    raise SystemExit(f"pinned byte total changed: {total}")
base = "https://pds-geosciences.wustl.edu/msl/msl-m-sam-2-rdr-l0-v1/mslsam_1xxx/data/eid"
for r in rows:
    if not re.fullmatch(r"sm(\d{5})f\d{4}rdr0__(spyr|sder|csol)_gc__rawxxxx", r["product"]):
        raise SystemExit(f"unexpected product {r['product']}")
    if r["product"][2:7] != r["eid"] or not re.fullmatch(re.escape(r["product"]) + r"_\d", r["file_stem"]):
        raise SystemExit(f"inconsistent eid/stem for {r['product']}")
    for ext in ("tab", "lbl"):
        if r[f"{ext}_url"] != f"{base}{r['eid']}/level0/{r['file_stem']}.{ext}":
            raise SystemExit(f"non-official URL for {r['product']}")
    if int(r["tab_bytes"]) != 46 * int(r["file_records"]):
        raise SystemExit(f"pinned table size != FILE_RECORDS x 46 for {r['product']}")
    if (r["fetch_tab"] == "0") != ("no TCD" in r["gc_column_description"]):
        raise SystemExit(f"fetch_tab flag inconsistent with label for {r['product']}")
if len({r["product"] for r in rows}) != len(rows):
    raise SystemExit("duplicate product")
print(f"source_plan=ok products={len(rows)} tables={len(fetch)} bytes={total}")
PY

# Inventory: small, re-fetched every run; all pinned LIDVIDs must be present.
curl -fsS --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
  -o "$DOWNLOAD_DIR/collection_data_level0_inventory.csv.part" "$INVENTORY_URL"
mv "$DOWNLOAD_DIR/collection_data_level0_inventory.csv.part" "$DOWNLOAD_DIR/collection_data_level0_inventory.csv"
inv_sha="$(sha256sum "$DOWNLOAD_DIR/collection_data_level0_inventory.csv" | cut -d' ' -f1)"
[[ "$inv_sha" == "$PINNED_INVENTORY_SHA256" ]] || echo "note: inventory changed upstream since pinning (sha256 $inv_sha); checking pinned LIDVIDs only"
python3 -I -B - "$SOURCES" "$DOWNLOAD_DIR/collection_data_level0_inventory.csv" <<'PY'
import csv, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""), delimiter="\t"))
inv = set(l.strip() for l in open(sys.argv[2], encoding="ascii", errors="replace"))
missing = [r["product"] for r in rows
           if f"P,urn:nasa:pds:msl_sam:data_level0:{r['product']}::{r['version_id']}" not in inv]
if missing:
    raise SystemExit(f"{len(missing)} pinned LIDVIDs no longer in the inventory, e.g. {missing[:3]}")
print(f"inventory=ok pinned_lidvids={len(rows)}")
PY

fetch_one() {
  local url="$1" target="$2" size="$3"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    return 0
  fi
  rm -f "$target"
  mkdir -p "$(dirname "$target")"
  local attempt
  for attempt in 1 2 3; do
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$size" ]]; then
      rm -f "$target.part"
    fi
    if [[ ! -f "$target.part" || "$(stat -c %s "$target.part")" -lt "$size" ]]; then
      curl -fL -sS -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        --max-filesize 50000000 -o "$target.part" "$url" || true
    fi
    if [[ -f "$target.part" ]] && head -c 256 "$target.part" | grep -qi '<html\|<!doctype'; then
      echo "html_error_page attempt=$attempt $url" >&2
      rm -f "$target.part"
      continue
    fi
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" == "$size" ]]; then
      mv "$target.part" "$target"
      return 0
    fi
  done
  echo "FAILED $url" >&2
  return 1
}
export -f fetch_one

# Columns: 2 eid, 7 file_stem, 12 fetch_tab, 13 tab_url, 14 tab_bytes, 15 lbl_url, 16 lbl_bytes
tail -n +2 "$SOURCES" | awk -F'\t' -v d="$DOWNLOAD_DIR" '{
  print $15 "\t" d "/eid" $2 "/" $7 ".lbl\t" $16
  if ($12 == "1") print $13 "\t" d "/eid" $2 "/" $7 ".tab\t" $14
}' | tr '\t' '\n' | xargs -d '\n' -P "$PARALLEL" -n 3 bash -c 'fetch_one "$@"' _
echo "[$(date -Is)] transfers complete; validating payloads"

python3 -I -B - "$SOURCES" "$DOWNLOAD_DIR" "$RECIPE_DIR/scripts" <<'PY'
import hashlib, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[3])
import samgc
rows = samgc.read_sources(Path(sys.argv[1]))
ddir = Path(sys.argv[2])
records, total = [], 0
for r in rows:
    tab, lbl = samgc.local_paths(ddir, r)
    try:
        lraw = lbl.read_bytes()
        if hashlib.sha256(lraw).hexdigest() != r["lbl_sha256"]:
            raise ValueError("label SHA-256 differs from pin")
        meta = samgc.check_label(lraw, r)
        total += len(lraw)
        rec = {"product": r["product"], "file_stem": r["file_stem"], "fetch_tab": r["fetch_tab"], **meta}
        if r["fetch_tab"] == "1":
            raw = tab.read_bytes()
            if len(raw) != int(r["tab_bytes"]):
                raise ValueError(f"table size {len(raw)} differs from pin {r['tab_bytes']}")
            gc1, _ = samgc.parse_table(raw, int(r["file_records"]))
            total += len(raw)
            rec.update({"tab_sha256": hashlib.sha256(raw).hexdigest(), "gc1_values": len(gc1),
                        "gc1_min": min(gc1), "gc1_max": max(gc1)})
    except (OSError, ValueError) as e:
        raise SystemExit(f"{r['file_stem']}: invalid payload: {e}")
    records.append(rec)
inv = {"candidate_id": samgc.DATASET_ID, "products": len(records),
       "tables": sum(1 for r in rows if r["fetch_tab"] == "1"), "bytes": total,
       "sources_sha256": hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest(), "records": records}
(ddir / "download_inventory.json").write_text(json.dumps(inv, indent=1, sort_keys=True) + "\n", encoding="utf-8")
print(f"validated_products={len(records)} tables={inv['tables']} bytes={total}")
PY

echo "[$(date -Is)] download done candidate=$CANDIDATE_ID"
