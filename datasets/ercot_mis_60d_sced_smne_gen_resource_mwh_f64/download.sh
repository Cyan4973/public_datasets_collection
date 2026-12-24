#!/usr/bin/env bash
# Fetch the 64 pinned ERCOT 60-Day SCED Disclosure daily zips (days.tsv; see
# discover.sh) anonymously from ERCOT MIS by DocID. mirDownload ignores Range,
# so each file is fetched whole (no resume); partial files are discarded.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ercot_mis_60d_sced_smne_gen_resource_mwh_f64"
BASE_URL="https://www.ercot.com/misdownload/servlets/mirDownload?doclookupId="
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DAYS="$RECIPE_DIR/days.tsv"
EXPECTED_FILES=64
EXPECTED_TOTAL_BYTES=1639819765
UA="openzl-public-datasets-ercot-60d-sced/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

SUMS="$DOWNLOAD_DIR/SHA256SUMS"
touch "$SUMS"

count=0
total=0
while IFS=$'\t' read -r -u 3 index pub doc size sha name; do
  [ "$index" = "index" ] && continue
  [[ "$sha" == "-" || "$sha" =~ ^[0-9a-f]{64}$ ]] || { echo "FATAL: bad sha256 field for DocID $doc" >&2; exit 1; }
  [[ "$doc" =~ ^[0-9]+$ ]] || { echo "FATAL: bad DocID '$doc'" >&2; exit 1; }
  [[ "$name" == ext.00013052.0000000000000000.$pub.*.60_Day_SCED_Disclosure.zip ]] || {
    echo "FATAL: pinned name is not a regular daily disclosure: $name" >&2; exit 1; }
  file="${pub}_${doc}.zip"
  out="$DOWNLOAD_DIR/$file"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    echo "cache_hit index=$index file=$file"
  else
    rm -f "$out" "$out.part"
    ok=0
    for attempt in 1 2 3 4 5; do
      if curl --fail --location --silent --show-error \
          --retry 5 --retry-delay 10 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 \
          --user-agent "$UA" --output "$out.part" "$BASE_URL$doc"; then
        ok=1; break
      fi
      echo "warn: curl failed for $file (attempt $attempt); restarting from zero"
      rm -f "$out.part"
      sleep 15
    done
    [ "$ok" = 1 ] || { echo "FATAL: could not fetch DocID $doc ($pub)" >&2; exit 1; }
    actual="$(stat -c %s "$out.part")"
    if [ "$actual" != "$size" ]; then
      if [ "$actual" -lt 4096 ] && grep -q "NO Results" "$out.part"; then
        echo "FATAL: DocID $doc (publish $pub) is no longer served by ERCOT MIS (rolling retention)." >&2
        echo "FATAL: re-resolve days.tsv with discover.sh against a fresh listing and update the recipe." >&2
      else
        echo "FATAL: size mismatch for $file: expected=$size actual=$actual" >&2
      fi
      rm -f "$out.part"
      exit 1
    fi
    if [ "$(head -c 4 "$out.part" | od -An -tx1 | tr -d ' \n')" != "504b0304" ]; then
      echo "FATAL: $file is not a ZIP archive" >&2
      rm -f "$out.part"
      exit 1
    fi
    mv "$out.part" "$out"
    echo "downloaded index=$index file=$file bytes=$size"
    sleep 2
  fi
  got="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ "$sha" != "-" ] && [ "$got" != "$sha" ]; then
    echo "FATAL: SHA-256 mismatch for $file: expected=$sha actual=$got" >&2
    rm -f "$out"
    exit 1
  fi
  prev="$(awk -v f="$file" '$2==f {print $1}' "$SUMS")"
  if [ -n "$prev" ] && [ "$prev" != "$got" ]; then
    echo "FATAL: $file changed since first fetch (SHA256SUMS=$prev actual=$got)" >&2
    exit 1
  fi
  [ -n "$prev" ] || echo "$got  $file" >> "$SUMS"
  count=$((count + 1))
  total=$((total + size))
done 3< "$DAYS"

if [ "$count" != "$EXPECTED_FILES" ] || [ "$total" != "$EXPECTED_TOTAL_BYTES" ]; then
  echo "FATAL: pinned list mismatch: files=$count bytes=$total (expected $EXPECTED_FILES / $EXPECTED_TOTAL_BYTES)" >&2
  exit 1
fi

# Semantic validation: every zip must hold exactly one SMNE member for its
# publish date with the pinned header, a complete DST-aware interval lattice
# and finite decimal values.
python3 -I "$RECIPE_DIR/scripts/smne.py" inspect --data-root "$DATA_ROOT" --days "$DAYS"

echo "download_validation=ok files=$count bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
