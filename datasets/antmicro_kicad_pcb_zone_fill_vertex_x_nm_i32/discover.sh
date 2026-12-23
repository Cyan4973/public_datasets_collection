#!/usr/bin/env bash
# Metadata-only discovery (NOT needed for download/build). Documents how
# sources.tsv was resolved on 2026-12-23:
#   1. list github.com/antmicro repositories (7 unauthenticated API pages);
#   2. keep repos whose GitHub-detected licence is Apache-2.0 (CC-BY-SA-4.0,
#      NOASSERTION and unlicensed repos were scanned too and rejected);
#   3. shallow, blobless bare clone of each repo (git trees only, no blobs;
#      large software forks - linux, u-boot, zephyr, mesa, ... - are skipped
#      by name) and `git ls-tree -r HEAD` for *.kicad_pcb paths, giving the
#      pinned commit and git blob SHA-1;
#   4. drop non-Antmicro or non-board files (kicad-make / kicad-automation-
#      scripts test projects, kicanvas test files, the opentitan dualpmod
#      board from lowRISC), then read size (HTTP HEAD) and the "(version N)"
#      header (400-byte range GET) of each remaining board and keep
#      N >= 20211014 (KiCad 6.0+);
#   5. read LICENSE at the pinned commit and require the Apache 2.0 text.
# The result is compared with the committed sources.tsv. Upstream HEADs move,
# so a mismatch on commit/blob only means newer revisions exist.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="antmicro_kicad_pcb_zone_fill_vertex_x_nm_i32"
OUT_DIR="$DATA_ROOT/discovery/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-antmicro-kicad-discovery/1.0"

mkdir -p "$OUT_DIR/clones" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discovery start dataset=$DATASET_ID"

: > "$OUT_DIR/repos.tsv"
for page in 1 2 3 4 5 6 7 8; do
  curl --fail --silent --show-error --location --max-time 120 --user-agent "$UA" \
    "https://api.github.com/orgs/antmicro/repos?per_page=100&page=$page" \
    | python3 -I -c 'import json,sys
for r in json.load(sys.stdin):
    print(r["name"], (r.get("license") or {}).get("spdx_id") or "none", sep="\t")' >> "$OUT_DIR/repos.tsv"
done
awk -F'\t' '$2=="Apache-2.0"{print $1}' "$OUT_DIR/repos.tsv" > "$OUT_DIR/apache_repos.txt"
echo "repos=$(wc -l < "$OUT_DIR/repos.tsv") apache=$(wc -l < "$OUT_DIR/apache_repos.txt")"

: > "$OUT_DIR/boards.tsv"
while read -r repo; do
  case "$repo" in
    *linux*|*u-boot*|mesa|ecos*|*android*|*gcc*|*llvm*|*qemu*|*zephyr*|*tensorflow*|*buildroot*|meta-*) continue ;;
    kicad-make|kicad-automation-scripts|kicanvas|opentitan) continue ;;
  esac
  d="$OUT_DIR/clones/$repo.git"
  [[ -d "$d" ]] || timeout 300 git clone -q --bare --depth 1 --filter=blob:none \
      "https://github.com/antmicro/$repo" "$d" </dev/null || { echo "clone failed $repo"; continue; }
  commit="$(git -C "$d" rev-parse HEAD)"
  git -C "$d" ls-tree -r HEAD | awk -F'\t' '$2 ~ /\.kicad_pcb$/ {split($1,a," "); print a[3] "\t" $2}' |
  while IFS=$'\t' read -r blob relpath; do
    url="https://raw.githubusercontent.com/antmicro/$repo/$commit/$relpath"
    size="$(curl -sIL --max-time 60 "$url" | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
    version="$(curl -sfL --max-time 60 -r 0-399 "$url" | tr '\n\t' '  ' | sed -n 's/^ *(kicad_pcb *(version \([0-9]*\)).*/\1/p')"
    printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$repo" "$commit" "$relpath" "$size" "$blob" "$version" >> "$OUT_DIR/boards.tsv"
  done
done < "$OUT_DIR/apache_repos.txt"

awk -F'\t' 'BEGIN{OFS="\t"} $6>=20211014 {print "board",$1,$2,$3,$4,$5,$6,"https://raw.githubusercontent.com/antmicro/"$1"/"$2"/"$3}' \
  "$OUT_DIR/boards.tsv" | sort > "$OUT_DIR/boards_selected.tsv"
awk -F'\t' '$1=="board"' "$RECIPE_DIR/sources.tsv" | sort > "$OUT_DIR/boards_pinned.tsv"
if cmp -s "$OUT_DIR/boards_selected.tsv" "$OUT_DIR/boards_pinned.tsv"; then
  echo "board selection matches committed sources.tsv"
else
  echo "board selection differs from committed sources.tsv (upstream moved?):"
  diff "$OUT_DIR/boards_pinned.tsv" "$OUT_DIR/boards_selected.tsv" || true
fi
echo "[$(date -Is)] discovery done"
