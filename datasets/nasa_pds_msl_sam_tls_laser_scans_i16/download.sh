#!/usr/bin/env bash
# Fetch the 4,793 pinned MSL SAM TLS Level-0 science scan products listed in
# sources.tsv (each a 288,025-byte .tab table plus its PDS4 .xml label;
# 1,441,364,765 bytes) and the level0 collection inventory (550,316 bytes).
#
# Validation (the host answers bad names with an HTTP 200 HTML page, so
# transport success is never trusted):
# - every pinned LIDVID must still be listed in the current inventory;
# - every file must have its pinned byte size;
# - every label must pass scripts/tls.py check_label (LID, version_id,
#   file_name, header/table geometry, 1024 records, 7 ASCII_Real fields with
#   the exact upstream names) and every table its header row (fatal);
# - every table body is parsed (1024 CRLF rows x 7 integer tokens, SCAN INDEX
#   0..1023, ADC values within int16). A body failing this is recorded as a
#   content reject (build.sh drops the product); more than 1% of products
#   rejected is fatal.
# Resumable: validated files are kept; partial .part files resume (curl -C -).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_msl_sam_tls_laser_scans_i16"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_DIR/downloads/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
PARALLEL="${DOWNLOAD_PARALLEL:-8}"
INVENTORY_URL="https://pds-geosciences.wustl.edu/msl/msl-m-sam-2-rdr-l0-v1/mslsam_1xxx/data/collection_data_level0_inventory.csv"
PINNED_INVENTORY_SHA256="4572c61ada357e998798e7cf20788b4bba272f87e437b6c3ba9025779aac34ec"
EXPECTED_SOURCES_SHA256="5f8f22d11f114d2ce03b1b1157cf71c78c3b7bddbbe31a1d05b9bce68ad5bb98"
EXPECTED_PRODUCTS=4793
EXPECTED_BYTES=1441364765

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start candidate=$CANDIDATE_ID parallel=$PARALLEL"

actual_sha="$(sha256sum "$SOURCES" | cut -d' ' -f1)"
[[ "$actual_sha" == "$EXPECTED_SOURCES_SHA256" ]] || { echo "sources.tsv SHA-256 changed: $actual_sha" >&2; exit 1; }

# Validate the source plan before any network I/O.
python3 -I -B - "$SOURCES" "$EXPECTED_PRODUCTS" "$EXPECTED_BYTES" <<'PY'
import csv, re, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""), delimiter="\t"))
if len(rows) != int(sys.argv[2]) or [int(r["ordinal"]) for r in rows] != list(range(1, len(rows) + 1)):
    raise SystemExit("pinned product count or order changed")
total = sum(int(r["tab_bytes"]) + int(r["xml_bytes"]) for r in rows)
if total != int(sys.argv[3]):
    raise SystemExit(f"pinned byte total changed: {total}")
base = "https://pds-geosciences.wustl.edu/msl/msl-m-sam-2-rdr-l0-v1/mslsam_1xxx/data/eid"
for r in rows:
    if not re.fullmatch(r"sm(\d{5})f\d{4}rdr0__(adir|spyr|amet)_tls_(co2|h2o|ch4)_\d{3}", r["product"]):
        raise SystemExit(f"unexpected product {r['product']}")
    if r["product"][2:7] != r["eid"] or not re.fullmatch(re.escape(r["product"]) + r"_\d+", r["file_stem"]):
        raise SystemExit(f"inconsistent eid/stem for {r['product']}")
    for ext in ("tab", "xml"):
        if r[f"{ext}_url"] != f"{base}{r['eid']}/level0/{r['file_stem']}.{ext}":
            raise SystemExit(f"non-official URL for {r['product']}")
    if int(r["tab_bytes"]) != 288025 or not 5000 < int(r["xml_bytes"]) < 100000:
        raise SystemExit(f"unexpected pinned size for {r['product']}")
if len({r["product"] for r in rows}) != len(rows):
    raise SystemExit("duplicate product")
print(f"source_plan=ok products={len(rows)} bytes={total}")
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
        --max-filesize 1000000 -o "$target.part" "$url" || true
    fi
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" == "$size" ]]; then
      if head -c 256 "$target.part" | grep -qi '<html\|<!doctype'; then
        echo "html_error_page attempt=$attempt $url" >&2
        rm -f "$target.part"
        continue
      fi
      mv "$target.part" "$target"
      return 0
    fi
    if [[ -f "$target.part" ]] && head -c 256 "$target.part" | grep -qi '<html\|<!doctype'; then
      echo "html_error_page attempt=$attempt $url" >&2
      rm -f "$target.part"
    fi
  done
  echo "FAILED $url" >&2
  return 1
}
export -f fetch_one

tail -n +2 "$SOURCES" | awk -F'\t' -v d="$DOWNLOAD_DIR" '{
  print $10 "\t" d "/eid" $2 "/" $9 ".tab\t" $11
  print $12 "\t" d "/eid" $2 "/" $9 ".xml\t" $13
}' | tr '\t' '\n' | xargs -d '\n' -P "$PARALLEL" -n 3 bash -c 'fetch_one "$@"' _
echo "[$(date -Is)] transfers complete; validating payloads"

python3 -I -B - "$SOURCES" "$DOWNLOAD_DIR" "$RECIPE_DIR/scripts" <<'PY'
import hashlib, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[3])
import tls
rows = tls.read_sources(Path(sys.argv[1]))
ddir = Path(sys.argv[2])
records, rejects, total = [], [], 0
for r in rows:
    tab, xml = tls.local_paths(ddir, r)
    try:
        if xml.stat().st_size != int(r["xml_bytes"]):
            raise ValueError("label size differs from pin")
        meta = tls.check_label(xml.read_bytes(), r)
        raw = tab.read_bytes()
        tls.check_header(raw)
    except (OSError, ValueError) as e:
        raise SystemExit(f"{r['file_stem']}: invalid payload: {e}")
    status = "ok"
    try:
        tls.parse_body(raw)
    except tls.ContentError as e:
        status = f"content_reject: {e}"
        rejects.append({"product": r["product"], "reason": str(e)})
    total += len(raw) + xml.stat().st_size
    records.append({"product": r["product"], "file_stem": r["file_stem"], "status": status,
                    "tab_sha256": hashlib.sha256(raw).hexdigest(), **meta})
limit = int(len(rows) * tls.MAX_CONTENT_REJECT_FRACTION)
if len(rejects) > limit:
    raise SystemExit(f"{len(rejects)} content rejects exceed {limit}: {rejects[:5]}")
inv = {"candidate_id": tls.DATASET_ID, "products": len(records), "bytes": total,
       "content_rejects": rejects,
       "sources_sha256": hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest(), "records": records}
(ddir / "download_inventory.json").write_text(json.dumps(inv, indent=1, sort_keys=True) + "\n", encoding="utf-8")
print(f"validated_products={len(records)} bytes={total} content_rejects={len(rejects)}")
PY

echo "[$(date -Is)] download done candidate=$CANDIDATE_ID"
