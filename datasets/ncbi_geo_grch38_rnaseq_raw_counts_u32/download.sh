#!/usr/bin/env bash
# Download the 262 pinned NCBI GEO raw_counts matrices (one per GSE<k>nnn
# directory, selection rule in README.md, resolved by scripts/discover.py) listed
# in sources.tsv, plus the pinned GeneID annotation table and NCBI README.ftp.
#
# Each .tsv.gz is fetched with resumable curl into a .part file and only renamed
# into place after scripts/rnaseq_counts.py check-file accepts it: exact pinned
# size, complete gunzip, header "GeneID" + GSM ids equal to the pin, exactly
# 39,376 rows in the pinned GeneID order, every count a plain non-negative
# decimal integer <= 2^32-1. sha256 values are recorded in download_plan.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncbi_geo_grch38_rnaseq_raw_counts_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MAT_DIR="$DOWNLOAD_DIR/matrices"
META_DIR="$DOWNLOAD_DIR/meta"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/rnaseq_counts.py"
README_URL="https://ftp.ncbi.nlm.nih.gov/README.ftp"
ANNOT_URL="https://ftp.ncbi.nlm.nih.gov/geo/rnaseq_counts/annot/Human.GRCh38.p13.annot.tsv.gz"
README_SENTENCE="ALL DATA HERE IS PUBLIC, NON-SENSITIVE, UNRESTRICTED SCIENTIFIC DATA SHARING AMONG SCIENTIFIC COMMUNITIES"
UA="openzl-public-datasets-geo-rnaseq-download/1.0"
EXPECTED_FILES=262
EXPECTED_BYTES=109463681

mkdir -p "$MAT_DIR" "$META_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$TOOL" selftest

fetch_small() {  # url dest
  curl --globoff --fail --silent --show-error --location --max-time 300 --retry 5 --retry-delay 5 \
    --user-agent "$UA" --output "$2.part" "$1"
}

# Liveness: one-byte range GET on the first pinned matrix.
first_url="$(awk -F'\t' 'NR==2{print $10}' "$SOURCES")"
code="$(curl --globoff --silent --show-error --location --range 0-0 --max-time 60 \
  --retry 5 --retry-delay 5 --user-agent "$UA" --output /dev/null --write-out '%{http_code}' "$first_url")"
[[ "$code" = "206" || "$code" = "200" ]] || { echo "liveness check failed http=$code url=$first_url" >&2; exit 1; }
echo "liveness ok http=$code"

# Rights evidence: the NCBI FTP README must still carry the public-data notice.
fetch_small "$README_URL" "$META_DIR/README.ftp"
grep -qF "$README_SENTENCE" "$META_DIR/README.ftp.part" \
  || { echo "NCBI README.ftp no longer carries the public-data notice; stop and re-check rights" >&2; exit 1; }
mv "$META_DIR/README.ftp.part" "$META_DIR/README.ftp"
echo "rights notice ok: $README_URL"

# Pinned GeneID annotation (row-order reference for every matrix).
annot="$META_DIR/Human.GRCh38.p13.annot.tsv.gz"
if ! python3 -I "$TOOL" check-annot --file "$annot" >/dev/null 2>&1; then
  rm -f "$annot"
  fetch_small "$ANNOT_URL" "$annot"
  python3 -I "$TOOL" check-annot --file "$annot.part"
  mv "$annot.part" "$annot"
fi
echo "annotation ok: $ANNOT_URL"

validate() {  # filename path
  [[ -f "$2" ]] || return 1
  python3 -I "$TOOL" check-file --recipe-dir "$RECIPE_DIR" --filename "$1" --file "$2"
}

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'gse\tfilename\tsize_bytes\tsha256\turl\n' > "$plan.tmp"
count=0
bytes=0
fetched=0
while IFS=$'\t' read -r -u 3 gse dir filename size lastmod ngsm first last sha url; do
  [[ "$gse" != "gse" ]] || continue
  target="$MAT_DIR/$filename"
  if ! validate "$filename" "$target" >/dev/null 2>&1; then
    rm -f "$target"
    part="$target.part"
    ok=0
    for attempt in 1 2 3 4 5; do
      if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then rm -f "$part"; fi
      if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
        curl --globoff --fail --silent --show-error --location -C - \
          --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 --max-filesize 2000000 \
          --user-agent "$UA" --output "$part" "$url" \
          || { echo "curl failed file=$filename attempt=$attempt" >&2; sleep 5; continue; }
      fi
      if validate "$filename" "$part"; then
        mv "$part" "$target"
        ok=1
        break
      fi
      echo "invalid payload file=$filename attempt=$attempt; discarding partial file" >&2
      rm -f "$part"
    done
    (( ok == 1 )) || { echo "giving up on file=$filename" >&2; exit 1; }
    fetched=$((fetched + 1))
  fi
  digest="$(sha256sum "$target" | awk '{print $1}')"
  if [[ "$sha" != "-" && "$digest" != "$sha" ]]; then  # "-" = not pinned yet
    echo "sha256 mismatch file=$filename got=$digest want=$sha" >&2; exit 1
  fi
  printf '%s\t%s\t%s\t%s\t%s\n' "$gse" "$filename" "$size" "$digest" "$url" >> "$plan.tmp"
  count=$((count + 1))
  bytes=$((bytes + size))
  echo "ok files=$count bytes=$bytes fetched_this_run=$fetched file=$filename"
done 3< "$SOURCES"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count (want $EXPECTED_FILES)" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes (want $EXPECTED_BYTES)" >&2; exit 1; }
stray="$(find "$MAT_DIR" -type f ! -name '*_raw_counts_GRCh38.p13_NCBI.tsv.gz' | wc -l)"
[[ "$stray" = "0" ]] || { echo "unexpected extra files in $MAT_DIR" >&2; exit 1; }
mv "$plan.tmp" "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_this_run=$fetched"
