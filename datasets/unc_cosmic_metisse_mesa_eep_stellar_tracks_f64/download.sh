#!/usr/bin/env bash
# Download the pinned "Standard" COSMIC-METISSE MESA EEP tarball from UNC Dataverse.
# Only Standard.tar.gz (datafile 7561809) is fetched; the NewCBM / NewWinds /
# NewWindsAndNewCBM physics variants are never downloaded.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="unc_cosmic_metisse_mesa_eep_stellar_tracks_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DATASET_API="https://dataverse.unc.edu/api/datasets/:persistentId/?persistentId=doi:10.15139/S3/XXQBXM"
FILE_ID=7561809
FILE_URL="https://dataverse.unc.edu/api/access/datafile/$FILE_ID"
FILE_NAME="Standard.tar.gz"
FILE_BYTES=894820552
FILE_MD5="cd9f76a6c70afd14eea061ea54605119"
UA="openzl-public-datasets-metisse-eep/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Dataset metadata: identity, CC0 license, exact file size and MD5.
meta="$DOWNLOAD_DIR/dataset.json"
rm -f "$meta.part"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --header "Accept: application/json" --output "$meta.part" "$DATASET_API"
mv "$meta.part" "$meta"

python3 -I - "$meta" "$FILE_ID" "$FILE_NAME" "$FILE_BYTES" "$FILE_MD5" <<'PY'
import json, sys
path, file_id, name, size, md5 = sys.argv[1], int(sys.argv[2]), sys.argv[3], int(sys.argv[4]), sys.argv[5]
doc = json.load(open(path, encoding="utf-8"))
if doc.get("status") != "OK":
    raise SystemExit(f"Dataverse API status {doc.get('status')!r}")
data = doc["data"]
if data.get("persistentUrl") != "https://doi.org/10.15139/S3/XXQBXM":
    raise SystemExit(f"unexpected persistent URL {data.get('persistentUrl')!r}")
ver = data["latestVersion"]
lic = ver.get("license") or {}
if lic.get("rightsIdentifier") != "CC0-1.0" and lic.get("name") != "CC0 1.0":
    raise SystemExit(f"license changed: {lic!r}")
title = next(f["value"] for f in ver["metadataBlocks"]["citation"]["fields"] if f["typeName"] == "title")
if "COSMIC-METISSE" not in title:
    raise SystemExit(f"unexpected title {title!r}")
match = [f["dataFile"] for f in ver["files"] if f["dataFile"]["id"] == file_id]
if len(match) != 1:
    raise SystemExit(f"datafile {file_id} not listed")
df = match[0]
if (df["filename"], int(df["filesize"]), df["checksum"]["type"], df["checksum"]["value"]) != (name, size, "MD5", md5):
    raise SystemExit(f"datafile metadata changed: {df['filename']} {df['filesize']} {df['checksum']}")
print(f"metadata_validation=ok version={ver.get('versionNumber')}.{ver.get('versionMinorNumber')} "
      f"license={lic.get('rightsIdentifier')} file={name} bytes={size} md5={md5}")
PY

target="$DOWNLOAD_DIR/$FILE_NAME"

validate_archive() {
  local f="$1"
  local actual
  actual="$(stat -c %s "$f")"
  if [ "$actual" != "$FILE_BYTES" ]; then
    echo "size mismatch: $actual != $FILE_BYTES" >&2
    return 1
  fi
  local md5
  md5="$(md5sum "$f" | cut -d' ' -f1)"
  if [ "$md5" != "$FILE_MD5" ]; then
    echo "md5 mismatch: $md5 != $FILE_MD5" >&2
    return 1
  fi
  # semantic check: gzip'd tar whose leading members are Standard/{hydrogen,helium}/
  python3 -I - "$f" <<'PY'
import sys, tarfile
names = []
with tarfile.open(sys.argv[1], "r|gz") as tar:
    for m in tar:
        names.append(m.name)
        if len(names) >= 6:
            break
if "Standard/hydrogen" not in names or "Standard/helium" not in names:
    raise SystemExit(f"archive does not start with the Standard track sets: {names}")
print("archive_semantic_check=ok leading_members=" + ",".join(names))
PY
  echo "sha256=$(sha256sum "$f" | cut -d' ' -f1)"
}

if [ -s "$target" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  validate_archive "$target"
  echo "cache_hit $target"
else
  rm -f "$target"
  # Dataverse redirects to a time-limited signed S3 URL: always start from the
  # api/access URL with -L; -C - resumes a partial .part file.
  curl --fail --location --show-error --silent -C - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$target.part" "$FILE_URL"
  validate_archive "$target.part"
  mv "$target.part" "$target"
fi

echo "[$(date -Is)] download done dataset=$DATASET_ID"
