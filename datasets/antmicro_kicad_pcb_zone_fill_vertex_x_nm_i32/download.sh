#!/usr/bin/env bash
# Download the 44 pinned Antmicro KiCad 6+ board files (+ each repo's LICENSE)
# listed in sources.tsv from raw.githubusercontent.com at pinned commits.
# Every file is checked for byte size and git blob SHA-1 (which also rules out
# Git LFS pointer stubs); boards must start with a "(kicad_pcb (version N)"
# header with N >= 20211014, licences must be the Apache License 2.0 text.
# No GitHub API calls are made here.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="antmicro_kicad_pcb_zone_fill_vertex_x_nm_i32"
SOURCE_DIR="$DATA_ROOT/downloads/$DATASET_ID/repos"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-antmicro-kicad-download/1.0"
EXPECTED_FILES=88
EXPECTED_BYTES=982788401

mkdir -p "$SOURCE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

git_blob_sha1() {
  { printf 'blob %d\0' "$(stat -c %s "$1")"; cat "$1"; } | sha1sum | awk '{print $1}'
}

count=0
total=0
while IFS=$'\t' read -r kind repo commit relpath size_bytes blob_sha kicad_version url; do
  [[ "$kind" != "kind" ]] || continue
  case "$repo/$relpath" in
    *..*|/*) echo "unsafe path in sources.tsv: $repo/$relpath" >&2; exit 1 ;;
  esac
  expected_url="https://raw.githubusercontent.com/antmicro/$repo/$commit/$relpath"
  if [[ "$url" != "$expected_url" ]]; then
    echo "url does not match repo/commit/path: $url" >&2; exit 1
  fi
  target="$SOURCE_DIR/$repo/$relpath"
  mkdir -p "$(dirname "$target")"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size_bytes" ]] \
     && [[ "$(git_blob_sha1 "$target")" = "$blob_sha" ]]; then
    echo "cache_hit bytes=$size_bytes file=$repo/$relpath"
  else
    rm -f "$target"
    if [[ -e "$target.part" && "$(stat -c %s "$target.part")" -gt "$size_bytes" ]]; then
      rm -f "$target.part"
    fi
    echo "fetch bytes=$size_bytes file=$repo/$relpath"
    if [[ ! -s "$target.part" || "$(stat -c %s "$target.part")" != "$size_bytes" ]]; then
      curl --globoff --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --max-filesize 100000000 --user-agent "$UA" \
        --output "$target.part" "$url"
    fi
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "size mismatch file=$repo/$relpath expected=$size_bytes actual=$actual" >&2
      exit 1
    fi
    actual_sha="$(git_blob_sha1 "$target.part")"
    if [[ "$actual_sha" != "$blob_sha" ]]; then
      rm -f "$target.part"
      echo "git blob SHA-1 mismatch file=$repo/$relpath expected=$blob_sha actual=$actual_sha" >&2
      exit 1
    fi
    mv "$target.part" "$target"
  fi
  if [[ "$kind" = "board" ]]; then
    if head -c 200 "$target" | grep -q 'git-lfs'; then
      echo "Git LFS pointer instead of board: $repo/$relpath" >&2; exit 1
    fi
    version="$(head -c 400 "$target" | tr '\n\t' '  ' | sed -n 's/^ *(kicad_pcb *(version \([0-9]*\)).*/\1/p')"
    if [[ -z "$version" || "$version" != "$kicad_version" || "$version" -lt 20211014 ]]; then
      echo "bad KiCad header file=$repo/$relpath version='$version' expected=$kicad_version" >&2
      exit 1
    fi
  elif [[ "$kind" = "license" ]]; then
    if ! grep -q 'Apache License' "$target" || ! grep -q 'Version 2.0, January 2004' "$target"; then
      echo "LICENSE is not the Apache License 2.0: $repo/$relpath" >&2; exit 1
    fi
  else
    echo "unknown kind $kind" >&2; exit 1
  fi
  count=$((count + 1))
  total=$((total + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

if [[ "$count" != "$EXPECTED_FILES" || "$total" != "$EXPECTED_BYTES" ]]; then
  echo "unexpected totals files=$count bytes=$total (expected $EXPECTED_FILES / $EXPECTED_BYTES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
