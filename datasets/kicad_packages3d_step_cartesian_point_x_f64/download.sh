#!/usr/bin/env bash
# Fetch the pinned KiCad/OCCT-generated STEP models of kicad-packages3D tag
# 10.0.9, one raw file per request, plus the library LICENSE.md.
# Every file is checked against its pinned size and git blob SHA-1 (the oid
# published by the GitLab tree API for the tag) and must start with the
# ISO-10303-21 magic. Re-runs skip verified files and resume partial ones.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="kicad_packages3d_step_cartesian_point_x_f64"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
STEP_DIR="$DL_DIR/step"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REF="10.0.9"
RAW="https://gitlab.com/kicad/libraries/kicad-packages3D/-/raw/$REF"
UA="openzl-public-datasets-kicad-packages3d-download/1.0"
LIST="$RECIPE_DIR/scripts/eligible_step_files.tsv"
LICENSE_OID="314afa8a91e3273f3e90203b8382315bbb40bbfb"
LICENSE_SHA256="45d2bce75e5a4208f5afb01b8fb2c406e700371c4fe2b5f5cd5c443d46db4d8f"
EXPECTED_FILES="1737"
EXPECTED_BYTES="1014786925"

mkdir -p "$STEP_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID ref=$REF"

blob_oid() { # git blob SHA-1: sha1("blob <size>\0" + content)
  local f="$1" sz
  sz="$(stat -c %s "$f")"
  { printf 'blob %s\0' "$sz"; cat "$f"; } | sha1sum | cut -d' ' -f1
}

fetch() { # url target ; resumable, stall-bounded, retried (429/5xx honoured)
  local url="$1" target="$2" attempt
  for attempt in 1 2 3 4 5; do
    if curl --globoff --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        --output "$target.part" "$url"; then
      mv -f "$target.part" "$target"
      return 0
    fi
    echo "retry attempt=$attempt url=$url" >&2
    rm -f "$target.part"   # a failed resume may have left a bad prefix
    sleep $((30 * attempt))
  done
  echo "FATAL: could not fetch $url" >&2
  return 1
}

# 1. License text of the pinned tag (semantic + checksum validation).
LIC="$DL_DIR/LICENSE.md"
if [[ ! -s "$LIC" || "$(blob_oid "$LIC")" != "$LICENSE_OID" ]]; then
  rm -f "$LIC"
  fetch "$RAW/LICENSE.md" "$LIC"
fi
[[ "$(blob_oid "$LIC")" == "$LICENSE_OID" ]] || { echo "FATAL: LICENSE.md blob oid mismatch" >&2; exit 1; }
[[ "$(sha256sum "$LIC" | cut -d' ' -f1)" == "$LICENSE_SHA256" ]] || { echo "FATAL: LICENSE.md sha256 mismatch" >&2; exit 1; }
grep -q 'Creative Commons CC-BY-SA 4.0 License' "$LIC" || { echo "FATAL: LICENSE.md lacks CC-BY-SA 4.0 text" >&2; exit 1; }
grep -q 'waives article 3 of the license' "$LIC" || { echo "FATAL: LICENSE.md lacks the KiCad exception" >&2; exit 1; }
echo "license ok oid=$LICENSE_OID"

# 2. Pinned STEP files. URL-encode the repository paths once.
PLAN="$DL_DIR/download_plan.tsv"
python3 -I -c '
import sys, urllib.parse
src, dst = sys.argv[1], sys.argv[2]
with open(src) as fh, open(dst, "w") as out:
    assert fh.readline().rstrip("\n").split("\t") == ["path", "blob_oid", "size_bytes"]
    for line in fh:
        p, oid, size = line.rstrip("\n").split("\t")
        assert p.endswith(".step") and ".." not in p.split("/") and not p.startswith("/")
        out.write(f"{p}\t{oid}\t{size}\t{urllib.parse.quote(p)}\n")
' "$LIST" "$PLAN"

count=0; bytes=0; fetched=0; hits=0
while IFS=$'\t' read -r path oid size enc; do
  target="$STEP_DIR/$path"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" && "$(blob_oid "$target")" == "$oid" ]]; then
    hits=$((hits + 1))
  else
    mkdir -p "$(dirname "$target")"
    rm -f "$target"
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -ge "$size" ]]; then rm -f "$target.part"; fi
    fetch "$RAW/$enc" "$target"
    actual_size="$(stat -c %s "$target")"
    [[ "$actual_size" == "$size" ]] || { echo "FATAL: size mismatch $path expected=$size actual=$actual_size" >&2; rm -f "$target"; exit 1; }
    actual_oid="$(blob_oid "$target")"
    [[ "$actual_oid" == "$oid" ]] || { echo "FATAL: blob oid mismatch $path expected=$oid actual=$actual_oid" >&2; rm -f "$target"; exit 1; }
    fetched=$((fetched + 1))
    sleep 0.2
  fi
  [[ "$(head -c 13 "$target")" == "ISO-10303-21;" ]] || { echo "FATAL: not an ISO-10303-21 file: $path" >&2; exit 1; }
  count=$((count + 1)); bytes=$((bytes + size))
  if (( count % 200 == 0 )); then echo "[$(date -Is)] progress files=$count bytes=$bytes fetched=$fetched cache_hits=$hits"; fi
done < "$PLAN"

[[ "$count" == "$EXPECTED_FILES" ]] || { echo "FATAL: file count $count != $EXPECTED_FILES" >&2; exit 1; }
[[ "$bytes" == "$EXPECTED_BYTES" ]] || { echo "FATAL: byte total $bytes != $EXPECTED_BYTES" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched=$fetched cache_hits=$hits"
