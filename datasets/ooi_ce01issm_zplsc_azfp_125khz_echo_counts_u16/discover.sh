#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (run 2026-12-19). Metadata only:
# fetches the Apache month listings of the eligible deployments' ZPLSC DATA
# directories, applies scripts/select_files.py, and HEADs the selected files.
# No payloads are fetched.
#
# Usage: bash discover.sh > sources.tsv
#   LISTING_CACHE=<dir>  reuse/save listings there (the archive answers each
#                        month listing in ~10 s, ~110 listings in total).
#
# deployments.tsv (deployment windows) was transcribed from the OOI
# asset-management sheet
#   https://raw.githubusercontent.com/oceanobservatories/asset-management/master/deployment/CE01ISSM_Deploy.csv
# (rows CE01ISSM-MFD37-07-ZPLSCC000; sha256 of the fetched CSV on 2026-12-19:
#  f25da519bde04ac5426433bfb47f06233dc0480f86bd4d431518a0a6c6afcf87), and the
# eligible/settings_note columns come from 124-byte header range probes of 3-4
# files per deployment (25/50/75% through each deployment's file list).
#
# The day grid has N_TARGET=120  # grid slots; R00018 slots are dropped -> 109 rows slots over the eligible=yes and
# eligible=grid_only deployments (2,251 (day, deployment) pairs). R00018 is
# grid_only (125 kHz channel at the noise floor, see deployments.tsv): its 11
# grid slots stay in place so the other selections are unchanged, but its rows
# are dropped, leaving 109 files. Re-running select_files.py on the
# 2026-12-19 cached listings reproduces exactly the 109 (deployment, filename)
# rows of sources.tsv; those rows are the 2026-12-19 120-file selection with
# the 11 R00018 rows deleted and every other column (size, ETag,
# Last-Modified, SHA-256, URL) unchanged.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://rawdata.oceanobservatories.org/files/CE01ISSM"
UA="openzl-public-datasets-ooi-zplsc-discover/1.0"
N_TARGET=120  # grid slots; R00018 slots are dropped -> 109 rows
if [[ -n "${LISTING_CACHE:-}" ]]; then
  LIST="$LISTING_CACHE"; mkdir -p "$LIST"
else
  LIST="$(mktemp -d)"; trap 'rm -rf "$LIST"' EXIT
fi

while IFS=$'\t' read -r dep serial data_dir start stop eligible note; do
  [[ "$dep" != "deployment" && ( "$eligible" == "yes" || "$eligible" == "grid_only" ) ]] || continue
  top="$LIST/$dep.$data_dir.data_index.html"
  [[ -s "$top" ]] || curl --silent --show-error --fail --max-time 120 --retry 3 --user-agent "$UA" \
    --output "$top" "$BASE/$dep/instrmts/dcl37/$data_dir/DATA/"
  for m in $(grep -oE 'href="[0-9]{6}/"' "$top" | grep -oE '[0-9]{6}'); do
    f="$LIST/$dep.$data_dir.$m.html"
    if [[ -s "$f" ]] && grep -qi '</html>' "$f"; then continue; fi
    curl --silent --show-error --fail --max-time 180 --retry 3 --user-agent "$UA" \
      --output "$f" "$BASE/$dep/instrmts/dcl37/$data_dir/DATA/$m/"
  done
done < "$RECIPE_DIR/deployments.tsv"

python3 -I "$RECIPE_DIR/scripts/select_files.py" "$RECIPE_DIR/deployments.tsv" "$LIST" "$N_TARGET" > "$LIST/selection.tsv"

printf 'deployment\tserial\tfilename\tsize_bytes\tetag\tlast_modified\tsha256\turl\n'
while IFS=$'\t' read -r dep serial data_dir monthdir filename; do
  [[ "$dep" != "deployment" ]] || continue
  url="$BASE/$dep/instrmts/dcl37/$data_dir/DATA/$monthdir/$filename"
  headers="$(curl --silent --show-error --fail --head --max-time 60 --retry 3 --user-agent "$UA" "$url" | tr -d '\r')"
  size="$(awk -F': ' 'tolower($1)=="content-length"{print $2}' <<<"$headers" | tail -1)"
  etag="$(awk -F': ' 'tolower($1)=="etag"{gsub(/"/,"",$2); print $2}' <<<"$headers" | tail -1)"
  lm="$(awk -F': ' 'tolower($1)=="last-modified"{print $2}' <<<"$headers" | tail -1)"
  if [[ "$size" != "5117760" ]]; then
    echo "unexpected size $size for $url" >&2
    exit 1
  fi
  # sha256 column: OOI publishes no checksums; filled from the first verified
  # download (download_plan.tsv) and enforced by download.sh once present.
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$dep" "$serial" "$filename" "$size" "$etag" "$lm" "" "$url"
done < "$LIST/selection.tsv"
