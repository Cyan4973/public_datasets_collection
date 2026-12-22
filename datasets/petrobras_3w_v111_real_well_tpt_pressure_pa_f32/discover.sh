#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (2026-12-21). Not part of the
# download/build path; it needs network access and writes only to a scratch dir.
# The GitHub REST API rate-limits anonymous calls, so the tree is read from a
# blobless shallow git clone (trees only, no file contents), and byte sizes come
# from one HEAD request per raw file.
set -euo pipefail
SCRATCH="${1:-/tmp/autocollect/petrobras_3w_discover}"
COMMIT="d0c412a39809f620a7eb268153f2c89bb537c807"   # tag v1.22.3^{} (3W dataset 1.1.1)
mkdir -p "$SCRATCH"
cd "$SCRATCH"
git ls-remote https://github.com/petrobras/3W.git 'refs/tags/v1.22.3*'
[[ -d repo ]] || git clone --quiet --filter=blob:none --no-checkout --depth 1 \
  --branch v1.22.3 https://github.com/petrobras/3W.git repo
[[ "$(git -C repo rev-parse HEAD)" == "$COMMIT" ]]
# Real instances only: SIMULATED_* and DRAWN_* are excluded by the name filter.
git -C repo ls-tree -r HEAD dataset/ \
  | grep -E 'dataset/[0-9]/WELL-[0-9]{5}_[0-9]{14}\.csv$' \
  | awk '{print $3"\t"$4}' > tree_real.tsv
wc -l tree_real.tsv   # 1019
cut -f2 tree_real.tsv | xargs -P 12 -I{} sh -c \
  'printf "%s\t%s\n" "{}" "$(curl -sIL --max-time 60 https://raw.githubusercontent.com/petrobras/3W/'"$COMMIT"'/{} | tr -d "\r" | awk -F": " "tolower(\$1)==\"content-length\"{v=\$2} END{print v}")"' \
  > sizes.tsv
awk -F'\t' '{s+=$2} END{print s}' sizes.tsv   # 1672272046
# sources.tsv = join(tree_real.tsv, sizes.tsv) sorted by (event class, path):
#   event_class  instance  source_path  size_bytes  git_blob_sha1
