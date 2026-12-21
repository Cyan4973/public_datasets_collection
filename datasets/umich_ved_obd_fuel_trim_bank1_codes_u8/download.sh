#!/usr/bin/env bash
# Fetch the two VED Dynamic Data 7z archives plus README.md and LICENSE from
# github.com/gsoh/VED at the pinned commit, and reject anything that is not
# exactly the pinned payload (size, git blob SHA-1, SHA-256, 7z header CRCs, member
# names/sizes/CRC32s, bsdtar listing, license text).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="umich_ved_obd_fuel_trim_bank1_codes_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

command -v bsdtar >/dev/null || { echo "FATAL: bsdtar (libarchive) is required" >&2; exit 1; }
command -v curl >/dev/null || { echo "FATAL: curl is required" >&2; exit 1; }

COMMIT="6baa4963782d515a67d32a5490bd5d11f5d9bf0d"
BASE="https://raw.githubusercontent.com/gsoh/VED/$COMMIT"
# name|repo path|size bytes|git blob sha1|sha256
RESOURCES=(
  "VED_DynamicData_Part1.7z|Data/VED_DynamicData_Part1.7z|82723769|047f71f8e9d7282d14bb3b94a2113b663e3c2b15|44d53754fd39e196171ec09f123604375d0248d5c06a97d6695ef0e22a948c61"
  "VED_DynamicData_Part2.7z|Data/VED_DynamicData_Part2.7z|93662910|100798b2149fcd0d6f7ab555361001def7e36f91|a235c894e619a9e06b6c28c6e68593e26f4b168265cd2c45a0f3a43e646bc701"
  "README.md|README.md|3044|780198a62846431e460cd423ab52b75e1ad70dda|c0f216828cd727635cea6fe46931033e9cdc823f7066f8b3685364aacb56d3bd"
  "LICENSE|LICENSE|11346|b15b72576c09c4ab38f96790a46e573cc57d71d9|9856fba4809707af8aa4a3a224a881c8dc2a06f487ab4b6644cab5647934c388"
)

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

valid_file() {  # path size sha1 sha256
  [[ -f "$1" ]] || return 1
  [[ "$(stat -c %s "$1")" == "$2" ]] || return 1
  [[ "$(git_blob_sha1 "$1")" == "$3" ]] || return 1
  [[ "$(sha256sum "$1" | cut -d' ' -f1)" == "$4" ]]
}

for entry in "${RESOURCES[@]}"; do
  IFS='|' read -r name path size sha1 sha256 <<<"$entry"
  target="$DOWNLOAD_DIR/$name"
  if valid_file "$target" "$size" "$sha1" "$sha256"; then
    echo "reuse $name bytes=$size git_blob_sha1=$sha1"
    continue
  fi
  rm -f "$target"
  part="$target.part"
  if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size" ]]; then
    echo "discard oversized partial $part"
    rm -f "$part"
  fi
  if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
    echo "fetch $BASE/$path -> $name (expect $size bytes)"
    curl --globoff --fail --location --show-error --silent \
      -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --max-filesize 200000000 --user-agent "openzl-public-datasets/1.0" \
      --output "$part" "$BASE/$path"
  fi
  if ! valid_file "$part" "$size" "$sha1" "$sha256"; then
    echo "FATAL: $name identity mismatch (bytes=$(stat -c %s "$part" 2>/dev/null || echo 0), want $size / git blob $sha1 / sha256 $sha256)" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$target"
  echo "ok $name bytes=$size git_blob_sha1=$sha1"
done

# License evidence: the README's License section applies Apache-2.0 to the repository (Data/ included).
grep -q '^## License' "$DOWNLOAD_DIR/README.md" || { echo "FATAL: README lacks License section" >&2; exit 1; }
grep -q 'License under the \[Apache License 2.0\](LICENSE)' "$DOWNLOAD_DIR/README.md" || { echo "FATAL: README license statement changed" >&2; exit 1; }
grep -q 'Dynamic Data: "VED_DynamicData.7z"' "$DOWNLOAD_DIR/README.md" || { echo "FATAL: README Files section changed" >&2; exit 1; }
head -n 3 "$DOWNLOAD_DIR/LICENSE" | grep -q 'Apache License' || { echo "FATAL: LICENSE is not Apache" >&2; exit 1; }
grep -q 'Version 2.0, January 2004' "$DOWNLOAD_DIR/LICENSE" || { echo "FATAL: LICENSE is not Apache 2.0" >&2; exit 1; }

# Semantic payload checks: 7z start/end header CRCs, single LZMA2 folder, and
# the exact pinned member inventory (names, unpacked sizes, CRC32s).
for part in 1 2; do
  archive="$DOWNLOAD_DIR/VED_DynamicData_Part$part.7z"
  python3 -I "$RECIPE_DIR/scripts/ved7z.py" "$archive" "$RECIPE_DIR/scripts/members.tsv"
done
listing="$( { bsdtar -tf "$DOWNLOAD_DIR/VED_DynamicData_Part1.7z"; bsdtar -tf "$DOWNLOAD_DIR/VED_DynamicData_Part2.7z"; } )"
n_members="$(grep -cE '^VED_[0-9]{6}_week\.csv$' <<<"$listing" || true)"
n_all="$(grep -c . <<<"$listing" || true)"
if [[ "$n_members" != 54 || "$n_all" != 54 ]]; then
  echo "FATAL: bsdtar lists $n_all members ($n_members VED_*_week.csv), want 54" >&2
  exit 1
fi
want_names="$(grep -v '^#' "$RECIPE_DIR/scripts/members.tsv" | cut -f2)"
if [[ "$listing" != "$want_names" ]]; then
  echo "FATAL: bsdtar member listing differs from scripts/members.tsv" >&2
  exit 1
fi
header="$(bsdtar -xOf "$DOWNLOAD_DIR/VED_DynamicData_Part1.7z" VED_171101_week.csv 2>/dev/null | head -n 1 | tr -d '\r' || true)"
for col in DayNum VehId Trip 'Short Term Fuel Trim Bank 1[%]' 'Long Term Fuel Trim Bank 1[%]'; do
  grep -qF "$col" <<<"$header" || { echo "FATAL: first CSV header lacks column $col: $header" >&2; exit 1; }
done
echo "bsdtar listing ok: 54 weekly CSV members; header ok"

{
  printf 'file\tbytes\tgit_blob_sha1\tsha256\n'
  for entry in "${RESOURCES[@]}"; do
    IFS='|' read -r name path size sha1 _ <<<"$entry"
    printf '%s\t%s\t%s\t%s\n' "$name" "$size" "$sha1" "$(sha256sum "$DOWNLOAD_DIR/$name" | cut -d' ' -f1)"
  done
} > "$DOWNLOAD_DIR/inventory.tsv"
cat "$DOWNLOAD_DIR/inventory.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
