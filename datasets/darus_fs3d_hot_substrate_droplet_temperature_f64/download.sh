#!/usr/bin/env bash
# Download bounded byte ranges of the 10 FS3D temperature snapshots
# temp0001..temp0010.hdf (1,073,746,928 bytes each, never fetched whole) of
# DaRUS doi:10.18419/DARUS-6475 (v1.0), plus the dataset metadata and fs3d.xmf.
#
# Per snapshot:
#   1. head range [0, 8192) and tail range [EOF-4096, EOF): together they hold
#      all HDF5 metadata (FS3D writes the root group's SNOD after the raw data);
#   2. scripts/fs3d_h5.py walks that metadata fail-closed (superblock, root
#      group, dataset header, chunked layout, chunk B-tree) and prints the byte
#      ranges of axis-0 layers [184, 200) inside each of the four
#      (512, 256, 256) chunks -- offsets come from the layout, not arithmetic;
#   3. those four 8 MiB ranges are fetched and checked for finite, physical
#      temperatures.
# temp0000 (two-level initial condition), pres/funs/fun3/velv*.hdf, netz_xyz.hdf
# and the .his files are NOT fetched.
#
# Every request starts from https://darus.uni-stuttgart.de/api/access/datafile/<id>
# with curl -L (Dataverse answers 303 with a pre-signed S3 URL that expires).
# Ranges resume manually: each retry requests only the missing suffix and its
# bytes are appended only if the server answered 206; --max-filesize refuses a
# 200 whole-file answer. Stall-bounded with --speed-limit/--speed-time.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="darus_fs3d_hot_substrate_droplet_temperature_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://darus.uni-stuttgart.de/api"
PERSISTENT_ID="doi:10.18419/DARUS-6475"
XMF_ID=659907
XMF_BYTES=18495
XMF_MD5="a6962887259b70a1c093e1528e1087d3"
FILE_SIZE=1073746928
HEAD_BYTES=8192
TAIL_BYTES=4096
WIN_LO=184
WIN_HI=200
UA="openzl-public-datasets-fs3d/1.0"
FILES="$RECIPE_DIR/files.tsv"

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch_range() {  # fetch_range FILE_ID START LENGTH OUT
  local fid=$1 start=$2 len=$3 out=$4 part="$4.part" have rest code got attempt
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$len" ]; then
    return 0
  fi
  rm -f "$out"
  for attempt in $(seq 1 15); do
    have=0
    [ -f "$part" ] && have=$(stat -c %s "$part")
    if [ "$have" -gt "$len" ]; then rm -f "$part"; have=0; fi
    if [ "$have" -eq "$len" ]; then mv "$part" "$out"; return 0; fi
    rest=$((len - have))
    rm -f "$part.chunk"
    code=$(curl -sS -L -r "$((start + have))-$((start + len - 1))" --connect-timeout 60 \
      --speed-limit 1024 --speed-time 120 --max-filesize $((rest + 4096)) \
      --user-agent "$UA" -o "$part.chunk" -w '%{http_code}' "$API/access/datafile/$fid") || true
    if [ "$code" = "206" ] && [ -f "$part.chunk" ]; then
      got=$(stat -c %s "$part.chunk")
      if [ "$got" -le "$rest" ]; then
        cat "$part.chunk" >> "$part"
      else
        echo "warn: file $fid range at $start returned $got bytes > $rest requested; discarding"
      fi
    else
      echo "warn: file $fid range $((start + have))+$rest attempt $attempt got HTTP '${code}'; retrying"
      sleep $((attempt * 5))
    fi
    rm -f "$part.chunk"
  done
  have=0
  [ -f "$part" ] && have=$(stat -c %s "$part")
  if [ "$have" -eq "$len" ]; then mv "$part" "$out"; return 0; fi
  echo "FATAL: could not fetch $len bytes at $start of file $fid ($out); have $have"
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
if d.get("persistentUrl") != "https://doi.org/10.18419/DARUS-6475":
    raise SystemExit(f"FATAL: unexpected persistent URL {d.get('persistentUrl')!r}")
if (v.get("versionNumber"), v.get("versionMinorNumber")) != (1, 0):
    raise SystemExit(f"FATAL: dataset version changed to {v.get('versionNumber')}.{v.get('versionMinorNumber')}")
title = next(f["value"] for f in v["metadataBlocks"]["citation"]["fields"] if f["typeName"] == "title")
want = "Replication Data for: Local heat flux distribution at the solid-liquid interface during droplet impact and spreading at a hot substrate"
if title != want:
    raise SystemExit(f"FATAL: unexpected title {title!r}")
files = {f["dataFile"]["id"]: (f["dataFile"], f.get("restricted", False)) for f in v["files"]}
temp_live = sorted(df["filename"] for df, _ in files.values() if re.fullmatch(r"temp\d{4}\.hdf", df["filename"]))
if temp_live != [f"temp{n:04d}.hdf" for n in range(11)]:
    raise SystemExit(f"FATAL: live temperature file list changed: {temp_live}")
pinned = list(csv.DictReader(open(sys.argv[2], encoding="utf-8"), delimiter="\t"))
checks = [(int(r["file_id"]), r["filename"], int(r["size_bytes"]), r["md5"]) for r in pinned]
checks.append((int(sys.argv[3]), "fs3d.xmf", int(sys.argv[4]), sys.argv[5]))
for fid, name, size, md5 in checks:
    df, restricted = files.get(fid, ({}, True))
    if restricted or df.get("filename") != name or int(df.get("filesize", -1)) != size or df.get("md5") != md5:
        raise SystemExit(f"FATAL: pinned file {fid} {name} changed upstream: {df.get('filename')} {df.get('filesize')} {df.get('md5')} restricted={restricted}")
print(f"metadata_ok version=1.0 license=CC-BY-4.0 pinned_temp_files={len(pinned)} total_files={len(files)}")
PY

# 2. XDMF descriptor (whole file, MD5-pinned): times of temp0000..temp0009.
fetch_range "$XMF_ID" 0 "$XMF_BYTES" "$DL/fs3d.xmf"
if ! printf '%s  %s\n' "$XMF_MD5" "$DL/fs3d.xmf" | md5sum --check --status; then
  echo "FATAL: fs3d.xmf md5 mismatch"; rm -f "$DL/fs3d.xmf"; exit 1
fi
grep -q 'Attribute Name="temperature\[K\]"' "$DL/fs3d.xmf" || { echo "FATAL: fs3d.xmf lacks temperature[K]"; exit 1; }
echo "pinned_ok fs3d.xmf md5=$XMF_MD5"

# 3. Per snapshot: head + tail, metadata walk, then the four window ranges.
total=$(($(wc -l < "$FILES") - 1))
n=0
while IFS=$'\t' read -r snap fid name size md5 xtime; do
  n=$((n + 1))
  [ "$size" = "$FILE_SIZE" ] || { echo "FATAL: $name pinned size $size != $FILE_SIZE"; exit 1; }
  stem="${name%.hdf}"
  fetch_range "$fid" 0 "$HEAD_BYTES" "$DL/$stem.head.bin"
  fetch_range "$fid" $((FILE_SIZE - TAIL_BYTES)) "$TAIL_BYTES" "$DL/$stem.tail.bin"
  head -c 8 "$DL/$stem.head.bin" | cmp -s - <(printf '\211HDF\r\n\032\n') \
    || { echo "FATAL: $name lacks the HDF5 signature"; rm -f "$DL/$stem.head.bin"; exit 1; }
  if ! ranges=$(python3 -I "$RECIPE_DIR/scripts/fs3d_h5.py" ranges "$DL/$stem.head.bin" "$DL/$stem.tail.bin" "$xtime" "$WIN_LO" "$WIN_HI"); then
    echo "$ranges"; rm -f "$DL/$stem.head.bin" "$DL/$stem.tail.bin"; exit 1
  fi
  [ "$(printf '%s\n' "$ranges" | wc -l)" -eq 4 ] || { echo "FATAL: $name: expected 4 chunk ranges, got: $ranges"; exit 1; }
  while read -r start len; do
    out="$DL/$stem.r${start}_${len}.bin"
    fetch_range "$fid" "$start" "$len" "$out"
    if ! python3 -I - "$out" <<'PY'
import array, math, sys
a = array.array("d")
a.frombytes(open(sys.argv[1], "rb").read())
if sys.byteorder != "little":
    a.byteswap()
bad = [x for x in a if not (math.isfinite(x) and 283.15 <= x <= 343.15)]
if bad or min(a) == max(a):
    raise SystemExit(f"FATAL: {sys.argv[1]}: {len(bad)} non-physical values (first {bad[:3]}), min={min(a)} max={max(a)}")
PY
    then
      rm -f "$out"; exit 1
    fi
  done <<< "$ranges"
  echo "[$n/$total] ok $name snapshot=$snap id=$fid ranges=$(printf '%s' "$ranges" | tr '\n' ';')"
done < <(tail -n +2 "$FILES")

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DL" | cut -f1)"
