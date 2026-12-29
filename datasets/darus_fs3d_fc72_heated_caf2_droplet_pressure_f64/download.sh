#!/usr/bin/env bash
# Download the 25 FS3D pressure snapshots pres0002, pres0004, ..., pres0050.hdf
# (33,559,536 bytes each, fetched WHOLE so the Dataverse MD5 can be checked)
# of DaRUS doi:10.18419/DARUS-5363 (v1.0), plus the dataset metadata JSON and
# fs3d.xmf.  pres0000 (initial condition), the odd snapshots, and the funs/
# fun3/temp/velv fields, netz_xyz.hdf, images and videos are NOT fetched.
#
# Every request starts from https://darus.uni-stuttgart.de/api/access/datafile/<id>
# with curl -L (Dataverse answers 303 with a pre-signed S3 URL that expires).
# Big files resume with -C - into a .part file, stall-bounded with
# --speed-limit/--speed-time (no --max-time), then are MD5-checked against the
# pinned Dataverse MD5 and semantically checked by scripts/fs3d_h5.py (HDF5
# structure, pressure attribute, time vs fs3d.xmf, solid layers z=0..79
# bitwise zero, fluid block z=80..255 finite/nonzero/in envelope).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="darus_fs3d_fc72_heated_caf2_droplet_pressure_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://darus.uni-stuttgart.de/api"
PERSISTENT_ID="doi:10.18419/DARUS-5363"
XMF_ID=448048
XMF_BYTES=151267
XMF_MD5="dc521755b77401bc38d4ccb42ec90a58"
FILE_SIZE=33559536
UA="openzl-public-datasets-fs3d/1.0"
FILES="$RECIPE_DIR/files.tsv"

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch_whole() {  # fetch_whole FILE_ID SIZE MD5 OUT
  local fid=$1 size=$2 md5=$3 out=$4 part="$4.part" have attempt
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ] \
     && printf '%s  %s\n' "$md5" "$out" | md5sum --check --status; then
    return 0
  fi
  rm -f "$out"
  for attempt in $(seq 1 8); do
    have=0
    [ -f "$part" ] && have=$(stat -c %s "$part")
    if [ "$have" -gt "$size" ]; then rm -f "$part"; have=0; fi
    if [ "$have" -lt "$size" ]; then
      curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 \
        --speed-limit 1024 --speed-time 120 --max-filesize $((size + 4096)) \
        --user-agent "$UA" -o "$part" "$API/access/datafile/$fid" \
        || echo "warn: file $fid attempt $attempt: curl exit $? (have $(stat -c %s "$part" 2>/dev/null || echo 0) of $size bytes)"
      have=0
      [ -f "$part" ] && have=$(stat -c %s "$part")
    fi
    if [ "$have" -eq "$size" ]; then
      if printf '%s  %s\n' "$md5" "$part" | md5sum --check --status; then
        mv "$part" "$out"
        return 0
      fi
      echo "warn: file $fid: md5 mismatch after full transfer; restarting from scratch"
      rm -f "$part"
    elif [ "$have" -gt "$size" ]; then
      echo "warn: file $fid: $have bytes > $size; restarting from scratch"
      rm -f "$part"
    fi
    sleep $((attempt * 5))
  done
  echo "FATAL: could not fetch file $fid ($out) with size $size and md5 $md5"
  return 1
}

# 1. Dataset metadata: license, version, title and the pinned file list.
curl -fsSL --retry 8 --retry-delay 10 --retry-all-errors --connect-timeout 60 --max-time 600 \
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
if d.get("persistentUrl") != "https://doi.org/10.18419/DARUS-5363":
    raise SystemExit(f"FATAL: unexpected persistent URL {d.get('persistentUrl')!r}")
if (v.get("versionNumber"), v.get("versionMinorNumber")) != (1, 0):
    raise SystemExit(f"FATAL: dataset version changed to {v.get('versionNumber')}.{v.get('versionMinorNumber')}")
title = next(f["value"] for f in v["metadataBlocks"]["citation"]["fields"] if f["typeName"] == "title")
want = "Numerical Data for: Numerical simulation of droplet impact onto a smooth heated substrate"
if title != want:
    raise SystemExit(f"FATAL: unexpected title {title!r}")
files = {f["dataFile"]["id"]: (f["dataFile"], f.get("restricted", False)) for f in v["files"]}
pres_live = sorted(df["filename"] for df, _ in files.values() if re.fullmatch(r"pres\d{4}\.hdf", df["filename"]))
if pres_live != [f"pres{n:04d}.hdf" for n in range(51)]:
    raise SystemExit(f"FATAL: live pressure file list changed: {pres_live}")
pinned = list(csv.DictReader(open(sys.argv[2], encoding="utf-8"), delimiter="\t"))
checks = [(int(r["file_id"]), r["filename"], int(r["size_bytes"]), r["md5"]) for r in pinned]
checks.append((int(sys.argv[3]), "fs3d.xmf", int(sys.argv[4]), sys.argv[5]))
for fid, name, size, md5 in checks:
    df, restricted = files.get(fid, ({}, True))
    if restricted or df.get("filename") != name or int(df.get("filesize", -1)) != size or df.get("md5") != md5:
        raise SystemExit(f"FATAL: pinned file {fid} {name} changed upstream: {df.get('filename')} {df.get('filesize')} {df.get('md5')} restricted={restricted}")
print(f"metadata_ok version=1.0 license=CC-BY-4.0 pinned_pres_files={len(pinned)} total_files={len(files)}")
PY

# 2. XDMF descriptor (whole file, MD5-pinned): grid layout and times of pres0000..pres0050.
fetch_whole "$XMF_ID" "$XMF_BYTES" "$XMF_MD5" "$DL/fs3d.xmf"
grep -q 'Attribute Name="pressure\[g/cm s^2\]"' "$DL/fs3d.xmf" || { echo "FATAL: fs3d.xmf lacks pressure[g/cm s^2]"; exit 1; }
echo "pinned_ok fs3d.xmf md5=$XMF_MD5"

# 3. Whole pressure files: MD5 pin + structural/semantic check.
total=$(($(wc -l < "$FILES") - 1))
n=0
while IFS=$'\t' read -r snap fid name size md5 xtime; do
  n=$((n + 1))
  [ "$size" = "$FILE_SIZE" ] || { echo "FATAL: $name pinned size $size != $FILE_SIZE"; exit 1; }
  fetch_whole "$fid" "$size" "$md5" "$DL/$name"
  if ! res=$(python3 -I "$RECIPE_DIR/scripts/fs3d_h5.py" check "$DL/$name" "$xtime"); then
    echo "$res"; echo "FATAL: $name failed the semantic check"; exit 1
  fi
  echo "[$n/$total] ok $name snapshot=$snap id=$fid md5=$md5 $res"
done < <(tail -n +2 "$FILES")

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DL" | cut -f1)"
