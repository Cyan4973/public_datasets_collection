#!/usr/bin/env bash
# Fetch the pinned plot archives (plot_B03, plot_B10) of CIRAD Dataverse
# doi:10.18167/DVN1/MK2ZRG, after re-checking the CC BY 4.0 license and the
# pinned sizes/MD5s against the live dataset metadata.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="cirad_cocoa_p4m_nir_raw_frames_u16"
DV="https://dataverse.cirad.fr"
META_URL="$DV/api/datasets/:persistentId/?persistentId=doi:10.18167/DVN1/MK2ZRG"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-cirad-p4m/1.0"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Dataset metadata (small): license must be CC BY 4.0 and the pinned files
#    must be listed, unrestricted, with the pinned size and MD5.
meta="$DOWNLOAD_DIR/dataset_metadata.json"
curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --max-filesize 5000000 \
  -A "$UA" -o "$meta.part" "$META_URL"
mv "$meta.part" "$meta"
plan="$(python3 -I - "$RECIPE_DIR/scripts" "$meta" <<'PY'
import json, sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import p4m_lib as L
d = json.load(open(sys.argv[2], encoding="utf-8"))
if d.get("status") != "OK":
    raise SystemExit("dataset metadata status not OK")
v = d["data"]["latestVersion"]
lic = v.get("license") or {}
if lic.get("name") != "CC BY 4.0" or "creativecommons.org/licenses/by/4.0" not in lic.get("uri", ""):
    raise SystemExit(f"unexpected license: {lic!r}")
if v.get("versionState") != "RELEASED":
    raise SystemExit("dataset version not RELEASED")
files = {f["dataFile"]["id"]: f for f in v["files"]}
for plot, fid, size, md5 in L.PLOTS:
    f = files.get(fid)
    if f is None:
        raise SystemExit(f"datafile {fid} ({plot}) not listed in current version")
    df = f["dataFile"]
    if f.get("restricted"):
        raise SystemExit(f"datafile {fid} is restricted")
    if f.get("label") != f"{plot}.tar.gz" or int(df["filesize"]) != size or df.get("md5") != md5:
        raise SystemExit(f"datafile {fid} metadata differs from pin: {f.get('label')} {df.get('filesize')} {df.get('md5')}")
    print(plot, fid, size, md5)
print(f"license_check=ok CC-BY-4.0 version={v.get('versionNumber')}.{v.get('versionMinorNumber')}", file=sys.stderr)
PY
)"

# 2. Archives: resumable, stall-based abort (no hard --max-time).
fetch() {
  local plot="$1" fid="$2" size="$3" md5="$4"
  local out="$DOWNLOAD_DIR/$plot.tar.gz" part="$DOWNLOAD_DIR/$plot.tar.gz.part"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    echo "cache_hit $plot bytes=$size"
  else
    rm -f "$out"
    local attempt=0 have
    while :; do
      have=0; [ -f "$part" ] && have="$(stat -c %s "$part")"
      if [ "$have" -gt "$size" ]; then
        echo "WARN: $part larger than pinned size; restarting" >&2
        rm -f "$part"; have=0
      fi
      [ "$have" = "$size" ] && break
      attempt=$((attempt + 1))
      if [ "$attempt" -gt 10 ]; then
        echo "FATAL: $plot incomplete after 10 attempts ($have/$size)" >&2
        return 1
      fi
      curl -fL -sS -A "$UA" -C - --retry 10 --retry-delay 5 --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 \
        -o "$part" "$DV/api/access/datafile/$fid" \
        || { echo "WARN: curl attempt $attempt for $plot failed; resuming" >&2; sleep 5; }
    done
    mv "$part" "$out"
  fi
  local got
  got="$(md5sum "$out" | cut -d' ' -f1)"
  if [ "$got" != "$md5" ]; then
    mv "$out" "$out.bad"
    echo "FATAL: $plot md5 $got != pinned $md5 (moved aside as .bad; re-run to refetch)" >&2
    return 1
  fi
  echo "fetched $plot bytes=$size md5=$got"
}

while read -r plot fid size md5; do
  [ -n "$plot" ] || continue
  fetch "$plot" "$fid" "$size" "$md5"
done <<< "$plan"

# 3. Semantic check: each archive is a gzip'd tar whose first file member is a
#    P4M band TIFF of that plot (1600x1300, 16-bit, uncompressed, DJI XMP).
python3 -I - "$RECIPE_DIR/scripts" "$DOWNLOAD_DIR" <<'PY'
import sys, tarfile
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import p4m_lib as L
dl = Path(sys.argv[2])
for plot, fid, size, md5 in L.PLOTS:
    with tarfile.open(dl / f"{plot}.tar.gz", "r|gz") as tf:
        for m in tf:
            if not m.isfile():
                continue
            mm = L.MEMBER_RE.match(m.name)
            if not mm or mm.group(1) != plot:
                raise SystemExit(f"{plot}: first file member is not a band TIFF: {m.name!r}")
            data = tf.extractfile(m).read()
            hdr = L.frame_header(data)
            L.validate_nir_layout(data, hdr["tags"])
            if hdr["xmp"]["drone_id"] == "" or hdr["xmp"]["band_name"] == "":
                raise SystemExit(f"{plot}: DJI XMP band metadata missing in {m.name}")
            print(f"semantic_check=ok {plot} first={m.name} band={hdr['xmp']['band_name']}")
            break
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
