#!/usr/bin/env bash
# Fetch the 200 pinned MSL ChemCam LIBS CCS products (cl5_*ccs_*p3.csv,
# CCOPS 3.1, sols 1425-4954) listed in sources.tsv (602,210,261 bytes) plus
# the DataCite rights record of the data set, and validate every product
# against its pinned size, the volume MD5 manifest value and a full CCS parse
# (header policy, column row, 6144 rows on the pinned wavelength grid). The
# host answers bad names with an HTTP 200 HTML page, so transport success
# alone is never trusted. Resumable: re-runs keep validated files and resume
# partial .part files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="pds_msl_chemcam_libs_ccs_calibrated_spectra_f64"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_DIR/downloads/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
PARALLEL="${DOWNLOAD_PARALLEL:-4}"
EXPECTED_PRODUCTS=200
EXPECTED_BYTES=602210261
EXPECTED_SOURCES_SHA256="7b41064d3fa5462961a61d28c80101df681e9d4039cfa5f3c4bc353b5ec2afce"
DATACITE_URL="https://api.datacite.org/dois/10.17189/1519485"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start candidate=$CANDIDATE_ID"

actual_sha="$(sha256sum "$SOURCES" | cut -d' ' -f1)"
[[ "$actual_sha" == "$EXPECTED_SOURCES_SHA256" ]] || { echo "sources.tsv SHA-256 changed: $actual_sha" >&2; exit 1; }

# Validate the source plan before any network I/O.
python3 -I - "$SOURCES" "$EXPECTED_PRODUCTS" "$EXPECTED_BYTES" <<'PY'
import csv, re, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""), delimiter="\t"))
if len(rows) != int(sys.argv[2]) or [int(r["ordinal"]) for r in rows] != list(range(1, len(rows) + 1)):
    raise SystemExit("pinned product count or order changed")
if sum(int(r["file_bytes"]) for r in rows) != int(sys.argv[3]):
    raise SystemExit("pinned byte total changed")
prefix = "https://pds-geosciences.wustl.edu/msl/msl-m-chemcam-libs-4_5-rdr-v1/mslccm_1xxx/data/sol"
for r in rows:
    name = r["csv_filename"]
    if not re.fullmatch(r"cl5_\d{9}ccs_f\d{7}ccam\d{5}p3\.csv", name):
        raise SystemExit(f"unsafe or non-CCS product name {name}")
    if r["csv_url"] != f"{prefix}{int(r['sol']):05d}/{name}":
        raise SystemExit(f"non-official or inconsistent URL for {name}")
    if not re.fullmatch(r"[0-9a-f]{32}", r["md5"]) or not 300000 < int(r["file_bytes"]) < 20000000:
        raise SystemExit(f"bad pinned MD5 or size for {name}")
    if r["ccops_version"] != "3.1" or int(r["sol"]) < 1418:
        raise SystemExit(f"product outside the pinned CCOPS 3.1 generation: {name}")
if len({r["csv_filename"] for r in rows}) != len(rows):
    raise SystemExit("duplicate product")
print(f"source_plan=ok products={len(rows)} bytes={sum(int(r['file_bytes']) for r in rows)}")
PY

# Rights evidence: DataCite record of MSL-M-CHEMCAM-LIBS-4/5-RDR-V1.0.
curl -fsSL --retry 5 --retry-delay 5 --max-time 120 -o "$DOWNLOAD_DIR/datacite_10.17189_1519485.json.part" "$DATACITE_URL"
python3 -I - "$DOWNLOAD_DIR/datacite_10.17189_1519485.json.part" <<'PY'
import json, sys
a = json.load(open(sys.argv[1], encoding="utf-8"))["data"]["attributes"]
ids = {x.get("alternateIdentifier") for x in a.get("alternateIdentifiers") or []}
if "MSL-M-CHEMCAM-LIBS-4/5-RDR-V1.0" not in ids:
    raise SystemExit(f"DataCite record does not identify the data set: {ids}")
rights = [r.get("rightsIdentifier", "").lower() for r in a.get("rightsList") or []]
if "cc0-1.0" not in rights:
    raise SystemExit(f"DataCite rightsList lacks CC0-1.0: {a.get('rightsList')}")
print(f"datacite=ok title={a['titles'][0]['title']!r} rights={rights}")
PY
mv "$DOWNLOAD_DIR/datacite_10.17189_1519485.json.part" "$DOWNLOAD_DIR/datacite_10.17189_1519485.json"

fetch_one() {
  local name="$1" url="$2" size="$3" md5="$4"
  local target="$DOWNLOAD_DIR/$name"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]] && [[ "$(md5sum "$target" | cut -d' ' -f1)" == "$md5" ]]; then
    echo "cache_hit $name"
    return 0
  fi
  rm -f "$target"
  local attempt
  for attempt in 1 2 3; do
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -ge "$size" ]]; then
      if [[ "$(stat -c %s "$target.part")" != "$size" || "$(md5sum "$target.part" | cut -d' ' -f1)" != "$md5" ]]; then
        rm -f "$target.part"
      fi
    fi
    if [[ ! -f "$target.part" || "$(stat -c %s "$target.part")" -lt "$size" ]]; then
      curl -fL -sS -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        --max-filesize 20000000 -o "$target.part" "$url" || true
    fi
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" == "$size" ]]; then
      if [[ "$(md5sum "$target.part" | cut -d' ' -f1)" == "$md5" ]]; then
        mv "$target.part" "$target"
        echo "fetched $name"
        return 0
      fi
      echo "md5_mismatch attempt=$attempt $name" >&2
      rm -f "$target.part"
    elif [[ -f "$target.part" ]] && head -c 64 "$target.part" | grep -qi '<html\|<!doctype'; then
      echo "html_error_page attempt=$attempt $name" >&2
      rm -f "$target.part"
    fi
  done
  echo "FAILED $name" >&2
  return 1
}
export -f fetch_one
export DOWNLOAD_DIR

tail -n +2 "$SOURCES" | awk -F'\t' '{print $4 "\t" $5 "\t" $6 "\t" $7}' \
  | xargs -P "$PARALLEL" -L 1 bash -c 'fetch_one "$@"' _

# Semantic validation of every payload (full CCS parse + header policy) and a
# durable inventory.
python3 -I - "$SOURCES" "$DOWNLOAD_DIR" "$RECIPE_DIR/scripts" <<'PY'
import csv, hashlib, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[3])
import ccs
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""), delimiter="\t"))
ddir = Path(sys.argv[2])
records = []
for r in rows:
    raw = (ddir / r["csv_filename"]).read_bytes()
    try:
        p = ccs.parse_csv(raw)
    except ccs.CcsError as e:
        raise SystemExit(f"{r['csv_filename']}: {e}")
    h = p["header"]
    why = ccs.policy_reason(h)
    if why:
        raise SystemExit(f"{r['csv_filename']}: outside pinned product family ({why})")
    if p["nshots"] != int(r["nshots"]) or h["SOFTWARE_VERSION_ID"] != r["ccops_version"] or h["TARGET"].strip() != r["target"]:
        raise SystemExit(f"{r['csv_filename']}: header disagrees with sources.tsv")
    records.append({"csv_filename": r["csv_filename"], "bytes": len(raw), "md5": r["md5"],
                    "sha256": hashlib.sha256(raw).hexdigest(), "nshots": p["nshots"]})
inv = {"candidate_id": ccs.DATASET_ID, "products": len(records), "bytes": sum(x["bytes"] for x in records),
       "sources_sha256": hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest(), "records": records}
(ddir / "download_inventory.json").write_text(json.dumps(inv, indent=1, sort_keys=True) + "\n", encoding="utf-8")
print(f"validated_products={inv['products']} bytes={inv['bytes']}")
PY

echo "[$(date -Is)] download done candidate=$CANDIDATE_ID"
