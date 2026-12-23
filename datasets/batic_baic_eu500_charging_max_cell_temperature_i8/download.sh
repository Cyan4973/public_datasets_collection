#!/usr/bin/env bash
# Fetch the 20 per-vehicle RAR5 archives (#1.rar .. #20.rar) plus LICENSE,
# README.md and capacity_extract.py from github.com/BatICM/battery-charging-
# data-of-on-road-electric-vehicles at a pinned commit, and reject anything that
# is not exactly the pinned payload: size, git blob SHA-1 (and SHA-256 where
# pinned), RAR5 header CRCs, the single member name / unpacked size / CRC32
# (scripts/members.tsv), the bsdtar listing, and the license / citation text.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="batic_baic_eu500_charging_max_cell_temperature_i8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

command -v curl >/dev/null || { echo "FATAL: curl is required" >&2; exit 1; }
command -v bsdtar >/dev/null || { echo "FATAL: bsdtar (libarchive, RAR5 support) is required" >&2; exit 1; }
command -v python3 >/dev/null || { echo "FATAL: python3 is required" >&2; exit 1; }

COMMIT="36fef4bd99f626561e2d138a40ccff3d1f3ddfc2"
BASE="https://raw.githubusercontent.com/BatICM/battery-charging-data-of-on-road-electric-vehicles/$COMMIT"
MEMBERS="$RECIPE_DIR/scripts/members.tsv"
RAR5="$RECIPE_DIR/scripts/rar5.py"

git_blob_sha1() {
  python3 -I -c '
import hashlib, os, sys
p = sys.argv[1]
h = hashlib.sha1(b"blob %d\0" % os.path.getsize(p))
with open(p, "rb") as f:
    for b in iter(lambda: f.read(1 << 20), b""):
        h.update(b)
print(h.hexdigest())' "$1"
}

valid_file() {  # path size git_sha1 sha256|-
  [[ -f "$1" ]] || return 1
  [[ "$(stat -c %s "$1")" == "$2" ]] || return 1
  [[ "$(git_blob_sha1 "$1")" == "$3" ]] || return 1
  [[ "$4" == "-" || "$(sha256sum "$1" | cut -d' ' -f1)" == "$4" ]]
}

fetch() {  # local_name url_path size git_sha1 sha256|-
  local name="$1" path="$2" size="$3" sha1="$4" sha256="$5"
  local target="$DOWNLOAD_DIR/$name" part="$DOWNLOAD_DIR/$name.part"
  if valid_file "$target" "$size" "$sha1" "$sha256"; then
    echo "reuse $name bytes=$size git_blob_sha1=$sha1"
    return 0
  fi
  rm -f "$target"
  if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size" ]]; then
    echo "discard oversized partial $part"
    rm -f "$part"
  fi
  if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
    echo "fetch $BASE/$path -> $name (expect $size bytes)"
    curl --globoff --fail --location --show-error --silent \
      -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --max-filesize 20000000 --user-agent "openzl-public-datasets/1.0" \
      --output "$part" "$BASE/$path"
  fi
  if ! valid_file "$part" "$size" "$sha1" "$sha256"; then
    echo "FATAL: $name identity mismatch (bytes=$(stat -c %s "$part" 2>/dev/null || echo 0), want $size / git blob $sha1 / sha256 $sha256)" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$target"
  echo "ok $name bytes=$size git_blob_sha1=$sha1"
}

# Repository metadata: license, citation request, authors' column usage.
fetch "LICENSE" "LICENSE" 1069 528e533e94c7fd2f9bf6f8da4959506e22847586 424f4b69ace5e11d273d7be9ac0e714a3c930ff761b2fd276f5c1699b7ba4c15
fetch "README.md" "README.md" 1092 6efbcb180c3c558f7409a1ce7f3ba7558d23b7bb f317feaec92d2f17a51d7a55baa3efd57a96d715552eb0b8165d1ae604d286fa
fetch "capacity_extract.py" "capacity_extract.py" 6727 8d6b99b7a2bb2c743573f6dce71c96fea42ae34b af762c98eeae065a4ba9f00a68fb466bafc88677437280f007a8cb0eb732905e

head -n 1 "$DOWNLOAD_DIR/LICENSE" | grep -qx 'MIT License' || { echo "FATAL: LICENSE is not MIT" >&2; exit 1; }
grep -q 'Copyright (c) 2023 Michael Teng' "$DOWNLOAD_DIR/LICENSE" || { echo "FATAL: LICENSE copyright line changed" >&2; exit 1; }
grep -q 'Permission is hereby granted, free of charge' "$DOWNLOAD_DIR/LICENSE" || { echo "FATAL: LICENSE grant text missing" >&2; exit 1; }
grep -q 'Applied Energy. 2023;339:120954' "$DOWNLOAD_DIR/README.md" || { echo "FATAL: README citation changed" >&2; exit 1; }
grep -q 'BAIC EU500' "$DOWNLOAD_DIR/README.md" || { echo "FATAL: README vehicle description changed" >&2; exit 1; }
grep -q "cha_cut\['max_temperature'\]" "$DOWNLOAD_DIR/capacity_extract.py" || { echo "FATAL: capacity_extract.py no longer reads max_temperature" >&2; exit 1; }

# The 20 vehicle archives. '#' stays percent-encoded (%23) in the URL.
n=0
while IFS=$'\t' read -r pack archive bytes sha1 sha256 member member_bytes member_crc; do
  [[ "$pack" == \#* || -z "$pack" ]] && continue
  fetch "$archive" "%23${archive#\#}" "$bytes" "$sha1" "$sha256"
  python3 -I "$RAR5" "$DOWNLOAD_DIR/$archive" "$member" "$member_bytes" "$member_crc"
  listing="$(bsdtar -tf "$DOWNLOAD_DIR/$archive")"
  if [[ "$listing" != "$member" ]]; then
    echo "FATAL: bsdtar lists '$listing' in $archive, want '$member'" >&2
    exit 1
  fi
  n=$((n + 1))
done < "$MEMBERS"
[[ "$n" == 20 ]] || { echo "FATAL: processed $n archives, want 20" >&2; exit 1; }

{
  printf 'file\tbytes\tgit_blob_sha1\tsha256\n'
  for f in LICENSE README.md capacity_extract.py; do
    printf '%s\t%s\t%s\t%s\n' "$f" "$(stat -c %s "$DOWNLOAD_DIR/$f")" "$(git_blob_sha1 "$DOWNLOAD_DIR/$f")" "$(sha256sum "$DOWNLOAD_DIR/$f" | cut -d' ' -f1)"
  done
  while IFS=$'\t' read -r pack archive bytes sha1 _rest; do
    [[ "$pack" == \#* || -z "$pack" ]] && continue
    printf '%s\t%s\t%s\t%s\n' "$archive" "$bytes" "$sha1" "$(sha256sum "$DOWNLOAD_DIR/$archive" | cut -d' ' -f1)"
  done < "$MEMBERS"
} > "$DOWNLOAD_DIR/inventory.tsv"
cat "$DOWNLOAD_DIR/inventory.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID archives=$n"
