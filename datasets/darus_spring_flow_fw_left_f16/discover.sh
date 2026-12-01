#!/usr/bin/env bash
# Regenerate sources.tsv and print the pins used by download.sh (documents
# how the resources were resolved; not part of the download/build path).
# Fetches only the DaRUS metadata JSON, the last 128 KiB of
# train_flow_FW_left.zip and its 664 KB central directory, by range requests
# re-resolved through the DaRUS access URL (the presigned S3 redirect expires).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DARUS_API="https://darus.uni-stuttgart.de/api/datasets/:persistentId/?persistentId=doi:10.18419/darus-3376"
ZIP_URL="https://darus.uni-stuttgart.de/api/access/datafile/199011"
TAIL_BYTES=131072

work="$(mktemp -d "${TMPDIR:-/tmp}/darus_spring_flow_fw_left_f16.discover.XXXXXX")"
trap 'rm -rf "$work"' EXIT
C=(curl -fsSL --retry 5 --max-time 300)

"${C[@]}" -o "$work/ds.json" "$DARUS_API"
python3 -I "$RECIPE_DIR/scripts/check_darus.py" "$work/ds.json"
zip_size="$(python3 -I -c 'import json,sys
d=json.load(open(sys.argv[1]))["data"]["latestVersion"]["files"]
print([f["dataFile"]["filesize"] for f in d if f["dataFile"]["id"]==199011][0])' "$work/ds.json")"
tail_start=$((zip_size - TAIL_BYTES))
"${C[@]}" -r "$tail_start-$((zip_size - 1))" -D "$work/tail.hdr" -o "$work/tail.bin" "$ZIP_URL"
read -r cd_off cd_size n <<< "$(python3 -I "$RECIPE_DIR/scripts/spring_zip.py" eocd "$work/tail.bin" "$tail_start" "$zip_size")"
"${C[@]}" -r "$cd_off-$((cd_off + cd_size - 1))" -o "$work/cd.bin" "$ZIP_URL"
python3 -I "$RECIPE_DIR/scripts/selection.py" "$work/cd.bin" > "$work/sources.tsv"
echo "ZIP_SIZE=$zip_size CD_OFFSET=$cd_off CD_SIZE=$cd_size CD_ENTRIES=$n"
echo "CD_SHA256=$(sha256sum "$work/cd.bin" | cut -c1-64)"
echo "ZIP_ETAG=$(tr -d '\r' < "$work/tail.hdr" | awk 'tolower($1)=="etag:"{v=$2} END{print v}')"
cp "$work/sources.tsv" "$RECIPE_DIR/sources.tsv"
echo "wrote $RECIPE_DIR/sources.tsv ($(($(wc -l < "$work/sources.tsv") - 1)) rows)"
