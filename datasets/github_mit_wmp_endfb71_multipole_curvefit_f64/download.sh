#!/usr/bin/env bash
# Download the pinned MIT CRPG WMP Library v1.1 release tarball plus the
# pinned format/overview/license documents. Rejects size/hash/structure drift.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="github_mit_wmp_endfb71_multipole_curvefit_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-wmp/1.0"

TAR_URL="https://github.com/mit-crpg/WMP_Library/releases/download/v1.1/WMP_Library_v1.1.tar.gz"
TAR_NAME="WMP_Library_v1.1.tar.gz"
TAR_BYTES=12235448
TAR_SHA256="496cf9bffe47f5f99f3dc4d5e385ea7e8dc00c847dcc29d086f5eebf38493573"

# v1.1 tag commit 7dc9b714 (docs as released); LICENSE exists only on master
# (added after v1.1), pinned at master commit 2a7813d6.
TAG_COMMIT="7dc9b714bf2e3648a721f3540e4be1a5c9af41ca"
MASTER_COMMIT="2a7813d6b30b3f37debaf5f72424a8bb6cc020a4"
RAW="https://raw.githubusercontent.com/mit-crpg/WMP_Library"
DOCS=(
  "nuclides.md|$RAW/$TAG_COMMIT/nuclides.md|384bb40c861fedf644fdcfa6e1205852afa136db5f9db52df0e9e9326a841b30"
  "wmp_format.md|$RAW/$TAG_COMMIT/wmp_format.md|277df327885ec4e96dbfcf8e9fbf62134eeee83439912bad8e83d2c4a7ee896f"
  "LICENSE|$RAW/$MASTER_COMMIT/LICENSE|44c5d636349b32896f7d4145bb503ea8eac88c3bc1e4bcb43f51eee073673ed8"
)

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

sha_ok() { [ -s "$1" ] && [ "$(sha256sum "$1" | cut -d' ' -f1)" = "$2" ]; }

for entry in "${DOCS[@]}"; do
  IFS='|' read -r name url sha <<<"$entry"
  if sha_ok "$DL/$name" "$sha"; then
    echo "cache_hit $name"
    continue
  fi
  rm -f "$DL/$name.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 1000000 --user-agent "$UA" -o "$DL/$name.part" "$url"
  if ! sha_ok "$DL/$name.part" "$sha"; then
    echo "FATAL: $name SHA-256 mismatch (got $(sha256sum "$DL/$name.part" | cut -d' ' -f1))" >&2
    exit 1
  fi
  mv "$DL/$name.part" "$DL/$name"
  echo "fetched $name sha256=$sha"
done

grep -q "Permission is hereby granted, free of charge" "$DL/LICENSE" \
  && grep -q "Massachusetts Institute of Technology" "$DL/LICENSE" \
  || { echo "FATAL: LICENSE text is not the expected MIT grant" >&2; exit 1; }

if sha_ok "$DL/$TAR_NAME" "$TAR_SHA256"; then
  echo "cache_hit $TAR_NAME"
else
  if [ -s "$DL/$TAR_NAME" ]; then
    echo "existing $TAR_NAME fails hash; refetching"
    rm -f "$DL/$TAR_NAME"
  fi
  if [ -f "$DL/$TAR_NAME.part" ] && [ "$(stat -c %s "$DL/$TAR_NAME.part")" -gt "$TAR_BYTES" ]; then
    rm -f "$DL/$TAR_NAME.part"
  fi
  curl --fail --location --show-error --silent -C - --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --user-agent "$UA" -o "$DL/$TAR_NAME.part" "$TAR_URL"
  got="$(stat -c %s "$DL/$TAR_NAME.part")"
  if [ "$got" != "$TAR_BYTES" ]; then
    echo "FATAL: $TAR_NAME size $got != $TAR_BYTES" >&2
    exit 1
  fi
  if ! sha_ok "$DL/$TAR_NAME.part" "$TAR_SHA256"; then
    echo "FATAL: $TAR_NAME SHA-256 mismatch; removing partial" >&2
    rm -f "$DL/$TAR_NAME.part"
    exit 1
  fi
  mv "$DL/$TAR_NAME.part" "$DL/$TAR_NAME"
  echo "fetched $TAR_NAME bytes=$TAR_BYTES sha256=$TAR_SHA256"
fi

# Semantic check: 423 HDF5 members under WMP_Library/, one per nuclides.md row.
python3 -I - "$DL/$TAR_NAME" "$DL/nuclides.md" "$RECIPE_DIR/scripts" <<'PY'
import sys, tarfile
from pathlib import Path
sys.path.insert(0, sys.argv[3])
from wmp_common import parse_nuclides_md, MEMBER_PREFIX
table = parse_nuclides_md(Path(sys.argv[2]))
names = set()
with tarfile.open(sys.argv[1], "r:gz") as tar:
    for m in tar.getmembers():
        if m.isdir() and m.name == MEMBER_PREFIX.rstrip("/"):
            continue
        if not m.isfile() or not m.name.startswith(MEMBER_PREFIX):
            raise SystemExit(f"unexpected tar member {m.name!r} type={m.type!r}")
        head = tar.extractfile(m).read(8)
        if head != b"\x89HDF\r\n\x1a\n":
            raise SystemExit(f"{m.name} lacks the HDF5 signature")
        names.add(m.name[len(MEMBER_PREFIX):])
if names != set(table):
    raise SystemExit(f"tar members differ from nuclides.md: {sorted(names ^ set(table))[:10]}")
print(f"tar_validation=ok hdf5_members={len(names)}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
