#!/usr/bin/env bash
# Fetch the 3,887 pinned MSL ChemCam cl0 EDR candidate products listed in
# sources.tsv (~200 MB; ~51,400 bytes each) and validate each against its
# volume-manifest MD5 and its attached ODL label (FILE_RECORDS x 2056 size,
# PRODUCT_ID, DATA_SET_ID). The host answers bad names with an HTTP 200 HTML
# page and has returned HTTP 416 to range requests, so files are fetched whole
# (no curl -C - resume): a failed or invalid attempt deletes the .part file and
# retries. Re-runs keep already validated files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_msl_chemcam_cl0_libs_75shot_sum_spectra_u32"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_DIR/downloads/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
PARALLEL="${DOWNLOAD_PARALLEL:-4}"
EXPECTED_CANDIDATES=3887
EXPECTED_SOURCES_SHA256="3ce443063255fa8e0273ed728e01c50a5b36185ab1dd9d86f5c5eace1be47491"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start candidate=$CANDIDATE_ID"

actual_sha="$(sha256sum "$SOURCES" | cut -d' ' -f1)"
[[ "$actual_sha" == "$EXPECTED_SOURCES_SHA256" ]] || { echo "sources.tsv SHA-256 changed: $actual_sha" >&2; exit 1; }

# Validate the source plan before any network I/O.
python3 -I - "$SOURCES" "$EXPECTED_CANDIDATES" <<'PY'
import csv, re, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""), delimiter="\t"))
if len(rows) != int(sys.argv[2]):
    raise SystemExit("pinned candidate count changed")
prefix = "https://pds-geosciences.wustl.edu/msl/msl-m-chemcam-libs-2-edr-v1/mslccm_0xxx/data/sol"
for r in rows:
    name = r["dat_filename"]
    if not re.fullmatch(r"cl0_\d{9}edr_f\d{7}ccam\d{5}m\d\.dat", name) or name != r["product"] + ".dat":
        raise SystemExit(f"unsafe or inconsistent product name {name}")
    if r["dat_url"] != f"{prefix}{int(r['sol']):05d}/{name}":
        raise SystemExit(f"non-official or inconsistent URL for {name}")
    if not re.fullmatch(r"[0-9a-f]{32}", r["md5"]):
        raise SystemExit(f"bad pinned MD5 for {name}")
if len({r["dat_filename"] for r in rows}) != len(rows):
    raise SystemExit("duplicate product")
print(f"source_plan=ok candidates={len(rows)} slots={len({r['slot'] for r in rows})}")
PY

fetch_one() {
  local name="$1" url="$2" md5="$3"
  local target="$DOWNLOAD_DIR/$name"
  if [[ -f "$target" ]] && [[ "$(md5sum "$target" | cut -d' ' -f1)" == "$md5" ]]; then
    echo "cache_hit $name"
    return 0
  fi
  rm -f "$target"
  local attempt
  for attempt in 1 2 3 4 5; do
    rm -f "$target.part"
    curl -fL -sS --retry 5 --retry-delay 5 --connect-timeout 60 --speed-limit 512 --speed-time 120 \
      --max-filesize 2000000 -o "$target.part" "$url" || true
    if [[ -f "$target.part" ]]; then
      if [[ "$(md5sum "$target.part" | cut -d' ' -f1)" == "$md5" ]]; then
        mv "$target.part" "$target"
        echo "fetched $name"
        return 0
      fi
      if head -c 64 "$target.part" | grep -qi '<html\|<!doctype'; then
        echo "html_error_page attempt=$attempt $name" >&2
      else
        echo "md5_mismatch attempt=$attempt $name size=$(stat -c %s "$target.part")" >&2
      fi
      rm -f "$target.part"
    fi
    sleep $((attempt * 3))
  done
  echo "FAILED $name" >&2
  return 1
}
export -f fetch_one
export DOWNLOAD_DIR

tail -n +2 "$SOURCES" | awk -F'\t' '{print $8 "\t" $9 "\t" $10}' \
  | xargs -P "$PARALLEL" -L 1 bash -c 'fetch_one "$@"' _

# Semantic validation of every payload (ODL label, size, identity) and a
# durable inventory.
python3 -I - "$SOURCES" "$DOWNLOAD_DIR" "$RECIPE_DIR/scripts" <<'PY'
import csv, hashlib, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[3])
import cl0
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""), delimiter="\t"))
ddir = Path(sys.argv[2])
records = []
for r in rows:
    raw = (ddir / r["dat_filename"]).read_bytes()
    try:
        cl0.check_transport(raw, r)
    except ValueError as e:
        raise SystemExit(f"{r['dat_filename']}: {e}")
    records.append({"dat_filename": r["dat_filename"], "bytes": len(raw), "md5": r["md5"],
                    "sha256": hashlib.sha256(raw).hexdigest()})
inv = {"candidate_id": cl0.DATASET_ID, "products": len(records), "bytes": sum(x["bytes"] for x in records),
       "sources_sha256": hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest(), "records": records}
(ddir / "download_inventory.json").write_text(json.dumps(inv, indent=1, sort_keys=True) + "\n", encoding="utf-8")
print(f"validated_products={inv['products']} bytes={inv['bytes']}")
PY

echo "[$(date -Is)] download done candidate=$CANDIDATE_ID"
