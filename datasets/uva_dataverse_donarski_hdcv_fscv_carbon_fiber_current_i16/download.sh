#!/usr/bin/env bash
# Download the pinned selection of 192 gain-1000 HDCV recordings from UVA
# Dataverse doi:10.18130/V3/CSSH1Y (version 1.0, CC0 1.0). Files are listed in
# files.tsv (datafile id, size, MD5, scan count); local names are <id>.hdcv
# because upstream labels contain spaces.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="uva_dataverse_donarski_hdcv_fscv_carbon_fiber_current_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://dataverse.lib.virginia.edu/api"
PID="doi:10.18130/V3/CSSH1Y"
FILES_TSV="$RECIPE_DIR/files.tsv"
UA="openzl-public-datasets-hdcv-fscv/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

meta="$DOWNLOAD_DIR/dataset.json"
rm -f "$meta.part"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
  --max-time 300 --max-filesize 50000000 --user-agent "$UA" --header "Accept: application/json" \
  --output "$meta.part" "$API/datasets/:persistentId/?persistentId=$PID"
mv "$meta.part" "$meta"

# Validate dataset identity, version, license, and every pinned file's metadata.
python3 -I - "$meta" "$FILES_TSV" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
if d.get("status") != "OK":
    raise SystemExit(f"dataset API status {d.get('status')!r}")
data = d["data"]
if data.get("persistentUrl") != "https://doi.org/10.18130/V3/CSSH1Y":
    raise SystemExit(f"unexpected persistentUrl {data.get('persistentUrl')!r}")
lv = data["latestVersion"]
if (lv.get("versionNumber"), lv.get("versionMinorNumber"), lv.get("versionState")) != (1, 0, "RELEASED"):
    raise SystemExit(f"dataset version changed: {lv.get('versionNumber')}.{lv.get('versionMinorNumber')} {lv.get('versionState')}")
lic = lv.get("license") or {}
if lic.get("name") != "CC0 1.0" or lic.get("rightsIdentifier") != "CC0-1.0":
    raise SystemExit(f"license changed: {lic!r}")
title = " ".join(
    str(f.get("value")) for b in lv.get("metadataBlocks", {}).values() for f in b.get("fields", []) if f.get("typeName") == "title"
)
if "Blue Light" not in title or "Fast-Scan Cyclic Voltammetry" not in title:
    raise SystemExit(f"unexpected title {title!r}")
files = {f["dataFile"]["id"]: f for f in lv["files"]}
lines = open(sys.argv[2], encoding="utf-8").read().splitlines()
hdr = lines[0].split("\t")
n = 0
for ln in lines[1:]:
    r = dict(zip(hdr, ln.split("\t")))
    fid = int(r["datafile_id"])
    f = files.get(fid)
    if f is None:
        raise SystemExit(f"pinned datafile {fid} missing from dataset")
    df = f["dataFile"]
    if f.get("restricted") or df["filesize"] != int(r["filesize"]) or df["md5"] != r["md5"] or f["label"] != r["label"]:
        raise SystemExit(f"pinned datafile {fid} metadata changed")
    n += 1
print(f"metadata_validation=ok version=1.0 license=CC0-1.0 pinned_files={n}")
PY

total=0
count=0
while IFS=$'\t' read -r fid size md5 n_scans directory label; do
  [ "$fid" = "datafile_id" ] && continue
  out="$DOWNLOAD_DIR/$fid.hdcv"
  count=$((count + 1))
  total=$((total + size))
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit $fid ($count)"
    continue
  fi
  part="$out.part"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then
    rm -f "$part"
  fi
  if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" != "$size" ]; then
    curl --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$part" "$API/access/datafile/$fid"
  fi
  actual_size="$(stat -c %s "$part")"
  if [ "$actual_size" != "$size" ]; then
    echo "FATAL: $fid size $actual_size != $size" >&2
    exit 1
  fi
  actual_md5="$(md5sum "$part" | cut -d' ' -f1)"
  if [ "$actual_md5" != "$md5" ]; then
    echo "FATAL: $fid md5 $actual_md5 != $md5" >&2
    rm -f "$part"
    exit 1
  fi
  # Semantic check: HDCV structure, standard gain-1000 config, pinned scan count.
  python3 -I - "$RECIPE_DIR/scripts" "$part" "$n_scans" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import hdcv
buf = open(sys.argv[2], "rb").read()
info = hdcv.locate(buf)
problems = hdcv.config_problems(info["config"])
if problems:
    raise SystemExit(f"config mismatch: {problems}")
if info["n_scans"] != int(sys.argv[3]):
    raise SystemExit(f"scan count {info['n_scans']} != pinned {sys.argv[3]}")
PY
  mv "$part" "$out"
  echo "downloaded $fid bytes=$size scans=$n_scans ($count)"
done < "$FILES_TSV"

echo "files=$count pinned_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
