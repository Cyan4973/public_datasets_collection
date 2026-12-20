#!/usr/bin/env bash
# Fetch the 82 pinned LibreQuake v0.09-beta alias models (lq1/progs/*.mdl) and
# the two license texts from raw.githubusercontent.com at the tag. No GitHub
# API calls (anonymous API is rate-limited to 60 requests/hour).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="librequake_v009_mdl_vertex_frame_z_codes_u8"
BASE="https://raw.githubusercontent.com/lavenderdotpet/LibreQuake/v0.09-beta"
PINS="$RECIPE_DIR/scripts/progs_mdl_pins.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MDL_DIR="$DOWNLOAD_DIR/progs"
DOC_DIR="$DOWNLOAD_DIR/docs"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$MDL_DIR" "$DOC_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE"

# git blob SHA-1 of a file: sha1("blob <size>\0" + content)
blob_sha1() {
  python3 -I -c 'import hashlib,sys; d=open(sys.argv[1],"rb").read(); print(hashlib.sha1(b"blob %d\0" % len(d) + d).hexdigest())' "$1"
}

# fetch <url> <out> <size> <git_blob_sha1>
fetch() {
  local url="$1" out="$2" size="$3" sha="$4"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ] && [ "$(blob_sha1 "$out")" = "$sha" ]; then
    return 0
  fi
  rm -f "$out" "$out.part"
  curl -fsSL --retry 8 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
    --speed-limit 1024 --speed-time 120 -o "$out.part" "$url"
  local got
  got="$(stat -c %s "$out.part")"
  if [ "$got" != "$size" ]; then
    echo "FATAL: $url size $got != pinned $size" >&2
    rm -f "$out.part"
    exit 1
  fi
  if [ "$(blob_sha1 "$out.part")" != "$sha" ]; then
    echo "FATAL: $url git blob SHA-1 differs from pin $sha" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
}

# Liveness: one-byte range GET on one pinned member.
curl -fsSL --max-time 60 -r 0-0 -o /dev/null "$BASE/lq1/progs/player.mdl"

# License texts, pinned by size, git blob SHA-1 and SHA-256.
fetch "$BASE/docs/COPYING" "$DOC_DIR/COPYING" 1697 42e21db929f1ed49d2f7d394ca3c11ced8f4cdf4
fetch "$BASE/docs/README-IMPORTANT-LICENCE-INFO" "$DOC_DIR/README-IMPORTANT-LICENCE-INFO" 706 9cd8605cd80e043b29a405d8618c31d625a41504
printf '%s  %s\n%s  %s\n' \
  c3426ae10fd52ab1a3c3d4de4f2fae60543403e3cfd09ae5dc2ec16ae4717d28 "$DOC_DIR/COPYING" \
  121e4f2bbae888f442be76795c7e1b431bbfce9c7dd968407b4da969ccb50eae "$DOC_DIR/README-IMPORTANT-LICENCE-INFO" \
  | sha256sum --check --quiet
grep -q "Contributors to the LibreQuake project" "$DOC_DIR/COPYING"
grep -q "Redistribution and use in source and binary forms" "$DOC_DIR/COPYING"
grep -q "bsd3 is permissive and is what all the models textures and sounds are under" "$DOC_DIR/README-IMPORTANT-LICENCE-INFO"
grep -q "gpl2 is more restrictive and just applies to the quakec, progs.dat and pop.lmp" "$DOC_DIR/README-IMPORTANT-LICENCE-INFO"
echo "license_texts=ok spdx=BSD-3-Clause"

n=0
total=0
while IFS=$'\t' read -r name size sha; do
  case "$name" in ''|'#'*) continue ;; esac
  fetch "$BASE/lq1/progs/$name" "$MDL_DIR/$name" "$size" "$sha"
  n=$((n + 1))
  total=$((total + size))
done < "$PINS"
echo "fetched models=$n bytes=$total"
if [ "$n" != 82 ] || [ "$total" != 11971958 ]; then
  echo "FATAL: expected 82 models / 11971958 bytes, got $n / $total" >&2
  exit 1
fi

# Semantic validation: every file is a Quake MDL (ident IDPO, version 6) whose
# standard body parses exactly to the end of file or to a QMEX extension block.
python3 -I "$RECIPE_DIR/scripts/lq_mdl.py" check-downloads --pins "$PINS" --mdl-dir "$MDL_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
