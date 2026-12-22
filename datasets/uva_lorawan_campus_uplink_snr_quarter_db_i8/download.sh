#!/usr/bin/env bash
# Download the pinned UVA Dataverse LoRaWAN deployment files (doi:10.18130/V3/RFTICK, v1.0):
#   * dataset metadata JSON (license + per-file md5/size evidence) and README.md
#   * the 24 per sensor-gateway parquet files with >= 1,000 non-null SNR values (role=link)
#   * the combined parquet (role=crosscheck, used only by verify.sh)
# Every parquet file is checked against its pinned size and md5, then parsed (PAR1 magic,
# footer, writer, schema, row count, footer non-null SNR count).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="uva_lorawan_campus_uplink_snr_quarter_db_i8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://dataverse.lib.virginia.edu"
DOI="doi:10.18130/V3/RFTICK"
META_URL="$BASE/api/datasets/:persistentId/versions/1.0?persistentId=$DOI"
README_ID=102383
README_MD5="98291d86a683b3d704e0b29557c67d63"
RESOURCES_TSV="$RECIPE_DIR/resources.tsv"
UA="openzl-public-datasets-uva-lorawan/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID doi=$DOI version=1.0"

small_fetch() {  # url dest maxbytes
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize "$3" --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# ---- dataset metadata: license + pinned file inventory --------------------------------
META="$DOWNLOAD_DIR/dataset_v1.0.json"
if [ ! -s "$META" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  small_fetch "$META_URL" "$META" 5000000
fi
python3 -I - "$META" "$RESOURCES_TSV" "$README_ID" "$README_MD5" <<'PY'
import json, sys
meta_path, res_path, readme_id, readme_md5 = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
doc = json.load(open(meta_path, encoding="utf-8"))
if doc.get("status") != "OK":
    raise SystemExit("dataset API did not return status OK")
d = doc["data"]
if (d.get("versionNumber"), d.get("versionMinorNumber"), d.get("versionState")) != (1, 0, "RELEASED"):
    raise SystemExit(f"unexpected version {d.get('versionNumber')}.{d.get('versionMinorNumber')} {d.get('versionState')}")
lic = d.get("license") or {}
if lic.get("name") != "CC BY 4.0" or lic.get("uri") != "http://creativecommons.org/licenses/by/4.0":
    raise SystemExit(f"dataset license is no longer CC BY 4.0: {lic}")
if d.get("datasetPersistentId") != "doi:10.18130/V3/RFTICK":
    raise SystemExit("persistent id mismatch")
files = {f["dataFile"]["id"]: f["dataFile"] for f in d["files"]}
pinned = [(readme_id, "README.md", None, readme_md5)]
for line in open(res_path, encoding="utf-8"):
    if not line.strip() or line.startswith("#"):
        continue
    name, fid, size, md5, *_ = line.rstrip("\n").split("\t")
    pinned.append((int(fid), name, int(size), md5))
for fid, name, size, md5 in pinned:
    f = files.get(fid)
    if f is None:
        raise SystemExit(f"datafile {fid} ({name}) not in dataset version 1.0")
    if f.get("filename") != name or f.get("md5") != md5 or (size is not None and f.get("filesize") != size):
        raise SystemExit(f"datafile {fid}: {f.get('filename')}/{f.get('filesize')}/{f.get('md5')} != pinned {name}/{size}/{md5}")
print(f"metadata_validation=ok license=CC-BY-4.0 version=1.0 pinned_files={len(pinned)}")
PY

# ---- README (column docs, license statement) ------------------------------------------
README="$DOWNLOAD_DIR/README.md"
check_readme() {
  python3 -I - "$1" "$README_MD5" <<'PY'
import hashlib, sys
b = open(sys.argv[1], "rb").read()
if hashlib.md5(b).hexdigest() != sys.argv[2]:
    raise SystemExit("README.md md5 mismatch")
t = b.decode("utf-8")
for needle in ("Creative Commons Attribution 4.0 International (CC BY 4.0)", "| SNR (dB)", "10.18130/V3/RFTICK", "sensorXX_gatewayY.parquet"):
    if needle not in t:
        raise SystemExit(f"README.md no longer contains {needle!r}")
print("readme_validation=ok")
PY
}
if [ ! -s "$README" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ] || ! check_readme "$README"; then
  small_fetch "$BASE/api/access/datafile/$README_ID" "$README" 1000000
  check_readme "$README"
fi

# ---- pinned parquet files -------------------------------------------------------------
validate() {  # name path size md5
  python3 -I - "$2" "$3" "$4" <<'PY' || return 1
import hashlib, os, sys
path, size, md5 = sys.argv[1], int(sys.argv[2]), sys.argv[3]
actual = os.path.getsize(path)
if actual != size:
    raise SystemExit(f"{path}: size {actual} != pinned {size}")
h = hashlib.md5()
with open(path, "rb") as fh:
    while block := fh.read(16 << 20):
        h.update(block)
if h.hexdigest() != md5:
    raise SystemExit(f"{path}: md5 {h.hexdigest()} != pinned {md5}")
print(f"checksum=ok {os.path.basename(path)} bytes={size}")
PY
  python3 -I -B "$RECIPE_DIR/scripts/lorawan_snr.py" validate "$2" "$1" --resources "$RESOURCES_TSV"
}

total=0
nfiles=0
while IFS=$'\t' read -r name fid size md5 rows nonnull role; do
  case "$name" in ''|'#'*) continue ;; esac
  case "$role" in link|crosscheck) ;; *) continue ;; esac
  dest="$DOWNLOAD_DIR/$name"
  total=$((total + size))
  nfiles=$((nfiles + 1))
  if [ -s "$dest" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if validate "$name" "$dest" "$size" "$md5"; then
      echo "cache_hit $name"
      continue
    fi
    echo "cached $name failed validation; re-downloading"
    rm -f "$dest"
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$dest" "$dest.part"
  if [ -f "$dest.part" ] && [ "$(wc -c < "$dest.part")" -ge "$size" ]; then rm -f "$dest.part"; fi
  echo "[$(date -Is)] fetching $name (datafile $fid, $size bytes, resumable)"
  curl --fail --location --silent --show-error -C - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$dest.part" "$BASE/api/access/datafile/$fid"
  if ! validate "$name" "$dest.part" "$size" "$md5"; then
    rm -f "$dest.part"
    echo "ERROR: $name failed validation after download" >&2
    exit 1
  fi
  mv "$dest.part" "$dest"
done < "$RESOURCES_TSV"

echo "[$(date -Is)] download done dataset=$DATASET_ID parquet_files=$nfiles pinned_bytes=$total (+ metadata JSON, README)"
