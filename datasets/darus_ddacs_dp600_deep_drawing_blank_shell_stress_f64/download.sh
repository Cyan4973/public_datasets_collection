#!/usr/bin/env bash
# Download the 96 selected DDACS simulation files (<index>.h5, STORED members of
# the 18 ZIP64 corner packages on DaRUS doi:10.18419/DARUS-4801) by HTTP range
# requests, never the whole 18-44 GB archives.
#
# Every request starts from https://darus.uni-stuttgart.de/api/access/datafile/<id>
# with curl -L: Dataverse answers 303 with a signed S3 URL that expires after
# ~48 h, so the S3 URL is never cached.  Range fetches resume manually (the
# next request asks for the remaining bytes and appends), are stall-bounded
# with --speed-limit/--speed-time, and are guarded with --max-filesize so a
# server that ignored the Range header could not stream a whole archive.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="darus_ddacs_dp600_deep_drawing_blank_shell_stress_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://darus.uni-stuttgart.de/api"
PERSISTENT_ID="doi:10.18419/DARUS-4801"
PARAMS_FILE_ID=566626
PARAMS_SHA256="2cf53a0316f4240dd87b163be574169b8376f7f7274389d8b596826bea04bff0"
PARAMS_BYTES=2154304
META_FILE_ID=568623
META_SHA256="94057820971cebcea090c9a26da338190a60e6c848940a54214fe067fe9c648b"
META_BYTES=88079
TAIL_BYTES=524288
UA="openzl-public-datasets-ddacs/1.0"
SEL="$RECIPE_DIR/selection.tsv"
PY="$RECIPE_DIR/scripts"

mkdir -p "$DL/cd" "$DL/h5" "$DL/tmp" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

small_get() {  # small_get URL OUT MAXBYTES
  curl -fsSL --retry 8 --retry-delay 5 --retry-all-errors --connect-timeout 60 \
    --max-time 900 --max-filesize "$3" --user-agent "$UA" -o "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. Dataset metadata: license, version, and the pinned file ids/sizes/md5s.
small_get "$API/datasets/:persistentId/?persistentId=$PERSISTENT_ID" "$DL/dataset.json" 5000000
python3 -I - "$DL/dataset.json" "$SEL" "$PARAMS_FILE_ID" "$META_FILE_ID" <<'PY'
import csv, json, sys
d = json.load(open(sys.argv[1]))["data"]
v = d["latestVersion"]
lic = v.get("license") or {}
if lic.get("name") != "CC BY 4.0" or "creativecommons.org/licenses/by/4.0" not in lic.get("uri", ""):
    raise SystemExit(f"FATAL: dataset license changed: {lic!r}")
if d.get("persistentUrl") != "https://doi.org/10.18419/DARUS-4801":
    raise SystemExit(f"FATAL: unexpected persistent URL {d.get('persistentUrl')!r}")
title = next(f["value"] for f in v["metadataBlocks"]["citation"]["fields"] if f["typeName"] == "title")
if "DDACS" not in title:
    raise SystemExit(f"FATAL: unexpected title {title!r}")
files = {f["dataFile"]["id"]: f["dataFile"] for f in v["files"]}
pinned = {int(sys.argv[3]): "3e2ec52775b10779725c9d4bc3bf9610", int(sys.argv[4]): "a707aedf8482d350b196c46dfbeec6a1"}
for fid, md5 in pinned.items():
    if fid not in files or files[fid].get("md5") != md5:
        raise SystemExit(f"FATAL: pinned file {fid} missing or md5 changed")
zips = {}
for row in csv.DictReader(open(sys.argv[2], encoding="utf-8"), delimiter="\t"):
    zips[int(row["zip_file_id"])] = (row["zip_name"], int(row["zip_size"]), row["zip_md5"])
for fid, (name, size, md5) in zips.items():
    df = files.get(fid)
    if not df or df["filename"] != name or int(df["filesize"]) != size or df.get("md5") != md5:
        raise SystemExit(f"FATAL: corner package {fid} {name} changed upstream: {df and (df['filename'], df['filesize'], df.get('md5'))}")
print(f"metadata_ok version={v['versionNumber']}.{v['versionMinorNumber']} license=CC-BY-4.0 corner_zips={len(zips)}")
PY

# 2. Pinned side files: process parameters (original CSV) and Croissant metadata.
for spec in "$PARAMS_FILE_ID?format=original process_parameters.csv $PARAMS_BYTES $PARAMS_SHA256" \
            "$META_FILE_ID metadata.json $META_BYTES $META_SHA256"; do
  read -r fid name bytes sha <<< "$spec"
  if [ ! -s "$DL/$name" ] || ! printf '%s  %s\n' "$sha" "$DL/$name" | sha256sum --check --status; then
    small_get "$API/access/datafile/$fid" "$DL/$name" $((bytes + 1024))
  fi
  printf '%s  %s\n' "$sha" "$DL/$name" | sha256sum --check --status || { echo "FATAL: $name sha256 mismatch"; exit 1; }
  echo "pinned_ok $name sha256=$sha"
done

# 3. Central directories of the corner packages (one tail range each), then
#    re-derive the selection from the parameter table and compare.
python3 -I - "$SEL" > "$DL/tmp/zips.txt" <<'PY'
import csv, sys
seen = {}
for row in csv.DictReader(open(sys.argv[1], encoding="utf-8"), delimiter="\t"):
    seen[row["zip_file_id"]] = row["zip_size"]
for fid, size in sorted(seen.items()):
    print(fid, size)
PY
while read -r fid size; do
  if [ -s "$DL/cd/$fid.cd.tsv" ]; then continue; fi
  start=$((size - TAIL_BYTES))
  curl -fsSL --retry 8 --retry-delay 5 --retry-all-errors --connect-timeout 60 --max-time 900 \
    --max-filesize $((TAIL_BYTES + 1024)) --user-agent "$UA" --range "$start-$((size - 1))" \
    -D "$DL/tmp/$fid.tail.hdr" -o "$DL/tmp/$fid.tail" "$API/access/datafile/$fid"
  grep -qiE "^content-range: bytes $start-$((size - 1))/$size" "$DL/tmp/$fid.tail.hdr" \
    || { echo "FATAL: tail range of $fid not honoured"; exit 1; }
  python3 -I "$PY/ddacs_zip.py" tail-entries "$DL/tmp/$fid.tail" "$start" "$size" "$DL/cd/$fid.cd.tsv.part"
  mv "$DL/cd/$fid.cd.tsv.part" "$DL/cd/$fid.cd.tsv"
  rm -f "$DL/tmp/$fid.tail" "$DL/tmp/$fid.tail.hdr"
done < "$DL/tmp/zips.txt"
python3 -I "$PY/select_sims.py" "$DL/dataset.json" "$DL/process_parameters.csv" "$DL/cd" "$DL/tmp/selection.rederived.tsv"
cmp -s "$DL/tmp/selection.rederived.tsv" "$SEL" || { echo "FATAL: re-derived selection differs from selection.tsv"; diff "$DL/tmp/selection.rederived.tsv" "$SEL" | head; exit 1; }
echo "selection_ok rows=$(($(wc -l < "$SEL") - 1))"

# 4. Range-fetch each selected member, validate local header + CRC32, keep the .h5.
fetch_range() {  # fetch_range FILE_ID START END OUT
  local fid=$1 start=$2 end=$3 out=$4 expected have attempt status
  expected=$((end - start + 1))
  for attempt in $(seq 1 30); do
    have=0
    [ -f "$out" ] && have=$(stat -c %s "$out")
    if [ "$have" -eq "$expected" ]; then return 0; fi
    if [ "$have" -gt "$expected" ]; then rm -f "$out"; continue; fi
    rm -f "$out.seg" "$out.hdr"
    if ! curl -fsSL --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --max-filesize $((expected - have + 4096)) --user-agent "$UA" \
        --range "$((start + have))-$end" -D "$out.hdr" -o "$out.seg" "$API/access/datafile/$fid"; then
      echo "warn: attempt $attempt for $fid range $((start + have))-$end failed; resuming"
    fi
    if [ -s "$out.seg" ]; then
      status=$(grep -E '^HTTP/' "$out.hdr" | tail -1 | awk '{print $2}')
      if [ "$status" = "206" ] && grep -qiE "^content-range: bytes $((start + have))-$end/" "$out.hdr"; then
        cat "$out.seg" >> "$out"
      else
        echo "warn: unexpected response (status=$status) for $fid; discarding segment"
      fi
    fi
    rm -f "$out.seg" "$out.hdr"
    sleep 3
  done
  echo "FATAL: could not fetch $fid range $start-$end"
  return 1
}

n=0
total=$(($(wc -l < "$SEL") - 1))
while IFS=$'\t' read -r idx _g _c _b _w _m _t _f _bh _s fid zname zsize _md5 member crc msize lho; do
  n=$((n + 1))
  out="$DL/h5/$member"
  if [ -s "$out" ] && [ "$(stat -c %s "$out")" = "$msize" ] \
     && python3 -I -c "import sys,zlib;d=open(sys.argv[1],'rb').read();sys.exit(0 if '%08x'%(zlib.crc32(d)&0xffffffff)==sys.argv[2] else 1)" "$out" "$crc"; then
    echo "[$n/$total] cached $member"
    continue
  fi
  read -r rs re < <(python3 -I "$PY/ddacs_zip.py" member-range "$DL/cd/$fid.cd.tsv" "$member" "$zsize")
  [ "$rs" = "$lho" ] || { echo "FATAL: $member local header offset changed ($rs != $lho)"; exit 1; }
  fetch_range "$fid" "$rs" "$re" "$DL/tmp/$member.range"
  python3 -I "$PY/ddacs_zip.py" extract "$DL/tmp/$member.range" "$rs" "$DL/cd/$fid.cd.tsv" "$member" "$out"
  [ "$(stat -c %s "$out")" = "$msize" ] || { echo "FATAL: $member size mismatch"; exit 1; }
  head -c 8 "$out" | cmp -s - <(printf '\211HDF\r\n\032\n') || { echo "FATAL: $member lacks HDF5 signature"; exit 1; }
  rm -f "$DL/tmp/$member.range"
  echo "[$n/$total] ok $member from $zname bytes=$msize crc32=$crc"
done < <(tail -n +2 "$SEL")

count=$(find "$DL/h5" -maxdepth 1 -name '*.h5' | wc -l)
[ "$count" -eq "$total" ] || { echo "FATAL: expected $total h5 files, found $count"; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID members=$count bytes=$(du -sb "$DL" | cut -f1)"
