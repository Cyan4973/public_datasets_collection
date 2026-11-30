#!/usr/bin/env bash
# Download the two fault-free Tennessee Eastman .RData files (Rieth et al. 2017,
# Harvard Dataverse doi:10.7910/DVN/6C3JR1, v1.0). The Faulty files
# (0.5-0.8 GB each) are deliberately never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="rieth_tep_faultfree_process_variables_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
META_URL="https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/6C3JR1"
ACCESS_BASE="https://dataverse.harvard.edu/api/access/datafile"
UA="openzl-public-datasets-tep-faultfree/1.0"

# file_id  file_name  size_bytes  md5  R_object_name
FILES=(
  "3031241 TEP_FaultFree_Training.RData 24678017 ec126484534331f85001d8c4ebce6d17 fault_free_training"
  "3031240 TEP_FaultFree_Testing.RData 47327663 38ad9810fc871026157086ae2c2f0ee9 fault_free_testing"
)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Dataset metadata: version, public-domain terms, file identities.
meta="$DOWNLOAD_DIR/dataset_metadata.json"
rm -f "$meta.part"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --output "$meta.part" "$META_URL"
mv "$meta.part" "$meta"

python3 -I - "$meta" "${FILES[@]}" <<'PY'
import json
import sys

meta = json.load(open(sys.argv[1], encoding="utf-8"))
if meta.get("status") != "OK":
    raise SystemExit(f"Dataverse API status {meta.get('status')!r}")
data = meta["data"]
if data.get("persistentUrl") != "https://doi.org/10.7910/DVN/6C3JR1":
    raise SystemExit(f"unexpected persistent id {data.get('persistentUrl')!r}")
v = data["latestVersion"]
if (v.get("versionNumber"), v.get("versionMinorNumber"), v.get("versionState")) != (1, 0, "RELEASED"):
    raise SystemExit(f"dataset version changed: {v.get('versionNumber')}.{v.get('versionMinorNumber')} {v.get('versionState')}")
terms = v.get("termsOfUse") or ""
if "dedicated the work to the public domain" not in terms:
    raise SystemExit("terms of use no longer contain the public-domain dedication")
files = {str(f["dataFile"]["id"]): f["dataFile"] for f in v["files"]}
for spec in sys.argv[2:]:
    fid, name, size, md5, _obj = spec.split()
    df = files.get(fid)
    if df is None or df.get("filename") != name or int(df.get("filesize", -1)) != int(size) or df.get("md5") != md5:
        raise SystemExit(f"file metadata changed for {fid} {name}: {df and (df.get('filename'), df.get('filesize'), df.get('md5'))}")
print("metadata_validation=ok version=1.0 terms=public_domain_dedication files=" + ",".join(s.split()[1] for s in sys.argv[2:]))
PY

validate_payload() {
  # $1 path, $2 size, $3 md5, $4 R object name
  local path="$1" size="$2" md5="$3" obj="$4"
  local actual_size
  actual_size="$(stat -c %s "$path")"
  if [ "$actual_size" != "$size" ]; then
    echo "size mismatch for $path: $actual_size != $size" >&2
    return 1
  fi
  if ! printf '%s  %s\n' "$md5" "$path" | md5sum --check --status; then
    echo "md5 mismatch for $path" >&2
    return 1
  fi
  python3 -I - "$path" "$obj" <<'PY'
import gzip
import struct
import sys

path, obj = sys.argv[1], sys.argv[2]
with open(path, "rb") as fh:
    if fh.read(2) != b"\x1f\x8b":
        raise SystemExit(f"{path}: not gzip-compressed RData")
with gzip.open(path, "rb") as fh:
    head = fh.read(64)
if head[:7] != b"RDX2\nX\n":
    raise SystemExit(f"{path}: not an R XDR (RDX2) workspace: {head[:7]!r}")
pos = 7 + 12
cell, sym, charsxp, n = struct.unpack_from(">4i", head, pos)
name = head[pos + 16 : pos + 16 + n].decode("ascii", "replace")
if cell & 0xFF != 2 or sym != 1 or name != obj:
    raise SystemExit(f"{path}: expected object {obj!r}, found {name!r}")
df_flags, ncol = struct.unpack_from(">2i", head, pos + 16 + n)
if df_flags & 0xFF != 19 or ncol != 55:
    raise SystemExit(f"{path}: object is not a 55-column list/data.frame")
print(f"payload_validation=ok file={path.rsplit('/', 1)[-1]} object={obj} ncol={ncol}")
PY
}

# 2. Payloads (resumable; the access URL 303-redirects to a signed S3 URL).
for spec in "${FILES[@]}"; do
  read -r fid name size md5 obj <<<"$spec"
  out="$DOWNLOAD_DIR/$name"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if validate_payload "$out" "$size" "$md5" "$obj"; then
      echo "cache_hit file=$name"
      continue
    fi
    echo "cached file invalid, re-downloading: $name"
    rm -f "$out"
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out" "$out.part"
  part_size=0
  [ -f "$out.part" ] && part_size="$(stat -c %s "$out.part")"
  if [ "$part_size" -gt "$size" ]; then
    rm -f "$out.part"
    part_size=0
  fi
  if [ "$part_size" -lt "$size" ]; then
    echo "fetch file=$name id=$fid bytes=$size resume_from=$part_size"
    curl --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((size + 1024))" --user-agent "$UA" \
      --output "$out.part" "$ACCESS_BASE/$fid"
  fi
  if ! validate_payload "$out.part" "$size" "$md5" "$obj"; then
    rm -f "$out.part"
    echo "FATAL: invalid payload for $name (removed partial file)" >&2
    exit 1
  fi
  mv "$out.part" "$out"
done

echo "[$(date -Is)] download done dataset=$DATASET_ID"
