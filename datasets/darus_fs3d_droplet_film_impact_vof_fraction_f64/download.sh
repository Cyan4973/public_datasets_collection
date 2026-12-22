#!/usr/bin/env bash
# Download the 86 FS3D VoF files funs0000..funs0085.hdf (8,390,656 bytes each)
# and the XDMF descriptor fs3d.xmf of DaRUS doi:10.18419/DARUS-3102 (v1.0).
# The 86 velv*.hdf velocity files and netz_xyz.hdf are NOT fetched.
#
# Every transfer starts from https://darus.uni-stuttgart.de/api/access/datafile/<id>
# with curl -L: Dataverse answers 303 with a pre-signed S3 URL that expires, so
# the redirect target is never cached; partial files resume with -C - into a
# .part file and are stall-bounded with --speed-limit/--speed-time.
# Each file is checked against the pinned size and Dataverse MD5 (files.tsv)
# and its HDF5 structure is validated (fs3d_h5.py check) before it is kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="darus_fs3d_droplet_film_impact_vof_fraction_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://darus.uni-stuttgart.de/api"
PERSISTENT_ID="doi:10.18419/DARUS-3102"
XMF_ID=142464
XMF_BYTES=93854
XMF_MD5="0c81d9891ccd2becfddf7126de1b3b92"
UA="openzl-public-datasets-fs3d/1.0"
FILES="$RECIPE_DIR/files.tsv"

mkdir -p "$DL/funs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

md5_ok() {  # md5_ok FILE MD5
  [ -f "$1" ] && printf '%s  %s\n' "$2" "$1" | md5sum --check --status
}

fetch() {  # fetch FILE_ID OUT SIZE MD5
  local fid=$1 out=$2 size=$3 md5=$4 part="$2.part" have attempt
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ] && md5_ok "$out" "$md5"; then
    return 0
  fi
  rm -f "$out"
  for attempt in 1 2 3; do
    have=0
    [ -f "$part" ] && have=$(stat -c %s "$part")
    if [ "$have" -gt "$size" ]; then rm -f "$part"; have=0; fi
    if [ "$have" -lt "$size" ]; then
      curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 \
        --speed-limit 1024 --speed-time 120 --max-filesize $((size + 4096)) \
        --user-agent "$UA" -sS -o "$part" "$API/access/datafile/$fid" \
        || echo "warn: curl attempt $attempt for file $fid ended with status $?; resuming"
    fi
    have=0
    [ -f "$part" ] && have=$(stat -c %s "$part")
    if [ "$have" = "$size" ]; then
      if md5_ok "$part" "$md5"; then
        mv "$part" "$out"
        return 0
      fi
      echo "warn: md5 mismatch for file $fid; discarding and refetching"
      rm -f "$part"
    fi
    sleep 5
  done
  echo "FATAL: could not fetch file $fid ($out) with size $size and md5 $md5"
  return 1
}

# 1. Dataset metadata: license, version, title and the pinned file list.
curl -fsSL --retry 8 --retry-delay 5 --retry-all-errors --connect-timeout 60 --max-time 600 \
  --max-filesize 5000000 --user-agent "$UA" -o "$DL/dataset.json.part" \
  "$API/datasets/:persistentId/?persistentId=$PERSISTENT_ID"
mv "$DL/dataset.json.part" "$DL/dataset.json"
python3 -I - "$DL/dataset.json" "$FILES" "$XMF_ID" "$XMF_BYTES" "$XMF_MD5" <<'PY'
import csv, json, re, sys
d = json.load(open(sys.argv[1]))["data"]
v = d["latestVersion"]
lic = v.get("license") or {}
if lic.get("name") != "CC BY 4.0" or "creativecommons.org/licenses/by/4.0" not in lic.get("uri", ""):
    raise SystemExit(f"FATAL: dataset license changed: {lic!r}")
if d.get("persistentUrl") != "https://doi.org/10.18419/DARUS-3102":
    raise SystemExit(f"FATAL: unexpected persistent URL {d.get('persistentUrl')!r}")
if (v.get("versionNumber"), v.get("versionMinorNumber")) != (1, 0):
    raise SystemExit(f"FATAL: dataset version changed to {v.get('versionNumber')}.{v.get('versionMinorNumber')}")
title = next(f["value"] for f in v["metadataBlocks"]["citation"]["fields"] if f["typeName"] == "title")
if title != "Simulation Results of a Droplet Impact onto a Liquid Film":
    raise SystemExit(f"FATAL: unexpected title {title!r}")
files = {f["dataFile"]["id"]: (f["dataFile"], f.get("restricted", False)) for f in v["files"]}
funs_live = sorted(df["filename"] for df, _ in files.values() if re.fullmatch(r"funs\d{4}\.hdf", df["filename"]))
pinned = list(csv.DictReader(open(sys.argv[2], encoding="utf-8"), delimiter="\t"))
if funs_live != [r["filename"] for r in pinned]:
    raise SystemExit(f"FATAL: live funs file list differs from files.tsv ({len(funs_live)} live, {len(pinned)} pinned)")
checks = [(int(r["file_id"]), r["filename"], int(r["size_bytes"]), r["md5"]) for r in pinned]
checks.append((int(sys.argv[3]), "fs3d.xmf", int(sys.argv[4]), sys.argv[5]))
for fid, name, size, md5 in checks:
    df, restricted = files.get(fid, ({}, True))
    if restricted or df.get("filename") != name or int(df.get("filesize", -1)) != size or df.get("md5") != md5:
        raise SystemExit(f"FATAL: pinned file {fid} {name} changed upstream: {df.get('filename')} {df.get('filesize')} {df.get('md5')} restricted={restricted}")
print(f"metadata_ok version=1.0 license=CC-BY-4.0 funs_files={len(pinned)} total_files={len(files)}")
PY

# 2. XDMF descriptor (timestep list and times used to cross-check the HDF5 attribute t).
fetch "$XMF_ID" "$DL/fs3d.xmf" "$XMF_BYTES" "$XMF_MD5"
grep -q 'Attribute Name="vof-function\[-\]"' "$DL/fs3d.xmf" || { echo "FATAL: fs3d.xmf lacks the vof-function attribute"; exit 1; }
echo "pinned_ok fs3d.xmf md5=$XMF_MD5"

# 3. The 86 funs files, in timestep order.
total=$(($(wc -l < "$FILES") - 1))
n=0
while IFS=$'\t' read -r ts fid name size md5 xtime; do
  n=$((n + 1))
  out="$DL/funs/$name"
  fetch "$fid" "$out" "$size" "$md5"
  head -c 8 "$out" | cmp -s - <(printf '\211HDF\r\n\032\n') || { echo "FATAL: $name lacks the HDF5 signature"; rm -f "$out"; exit 1; }
  if ! res=$(python3 -I "$RECIPE_DIR/scripts/fs3d_h5.py" check "$out" "$xtime"); then
    echo "$res"; rm -f "$out"; exit 1
  fi
  echo "[$n/$total] ok $name timestep=$ts id=$fid bytes=$size md5=$md5 $res"
done < <(tail -n +2 "$FILES")

count=$(find "$DL/funs" -maxdepth 1 -name 'funs*.hdf' | wc -l)
[ "$count" -eq "$total" ] || { echo "FATAL: expected $total funs files, found $count"; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$(du -sb "$DL" | cut -f1)"
