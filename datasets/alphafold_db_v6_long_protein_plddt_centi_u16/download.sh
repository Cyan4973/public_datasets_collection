#!/usr/bin/env bash
# Fetch the AlphaFold DB v6 per-residue confidence (pLDDT) JSON of every
# accession pinned in accessions.tsv, plus the official licence evidence.
# Resumable: already-validated documents and recorded 404s are skipped.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="alphafold_db_v6_long_protein_plddt_centi_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="python3 -I $RECIPE_DIR/scripts/plddt.py"
UA="openzl-public-datasets-alphafold-plddt-download/1.0 (+reproducible research recipe)"
BATCH=200
MAX_PASSES=5

mkdir -p "$DOWNLOAD_DIR/json" "$DOWNLOAD_DIR/parts" "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/batches" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# ---- licence evidence: the live AlphaFold DB application bundle -------------
# The bundle filename changes on every site deploy (an older pinned bundle now
# returns 404), so it is resolved from the homepage and validated by content.
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120 \
  --user-agent "$UA" --output "$DOWNLOAD_DIR/license/homepage.html" "https://alphafold.ebi.ac.uk/"
bundle="$(grep -o -E 'main-[A-Z0-9]+\.js' "$DOWNLOAD_DIR/license/homepage.html" | head -1 || true)"
if [[ -z "$bundle" ]]; then
  echo "could not resolve AlphaFold DB application bundle from homepage" >&2
  exit 1
fi
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 180 \
  --max-filesize 20000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/license/$bundle" "https://alphafold.ebi.ac.uk/$bundle"
for phrase in 'AlphaFold data are available under the Creative Commons Attribution 4.0 International license' 'CC BY 4.0' \
              'except AlphaFold Kinome data'; do
  if ! grep -q -F "$phrase" "$DOWNLOAD_DIR/license/$bundle"; then
    echo "licence phrase missing from $bundle: $phrase" >&2
    exit 1
  fi
done
printf '%s\t%s\t%s\n' "$bundle" "$(stat -c %s "$DOWNLOAD_DIR/license/$bundle")" \
  "$(sha256sum "$DOWNLOAD_DIR/license/$bundle" | awk '{print $1}')" > "$DOWNLOAD_DIR/license/bundle.tsv"
echo "licence evidence ok: $(cat "$DOWNLOAD_DIR/license/bundle.tsv")"

# ---- confidence documents -------------------------------------------------
for pass in $(seq 1 "$MAX_PASSES"); do
  $PY pending --accessions "$RECIPE_DIR/accessions.tsv" --download-dir "$DOWNLOAD_DIR" > "$DOWNLOAD_DIR/pending.txt"
  remaining=$(wc -l < "$DOWNLOAD_DIR/pending.txt")
  echo "[$(date -Is)] pass=$pass pending=$remaining"
  if [[ "$remaining" -eq 0 ]]; then
    break
  fi
  rm -f "$DOWNLOAD_DIR"/batches/batch_* "$DOWNLOAD_DIR"/parts/*.part
  split -l "$BATCH" -d -a 4 "$DOWNLOAD_DIR/pending.txt" "$DOWNLOAD_DIR/batches/batch_"
  for list in "$DOWNLOAD_DIR"/batches/batch_[0-9][0-9][0-9][0-9]; do
    cfg="$list.curlrc"
    status="$list.status"
    : > "$cfg"
    while read -r acc; do
      printf 'url = "https://alphafold.ebi.ac.uk/files/AF-%s-F1-confidence_v6.json"\noutput = "%s/parts/AF-%s-F1-confidence_v6.json.part"\n' \
        "$acc" "$DOWNLOAD_DIR" "$acc" >> "$cfg"
    done < "$list"
    # One curl process per batch reuses the HTTPS connection; transfers run
    # sequentially. 404 (no AFDB model) is recorded, other failures retried.
    curl --fail --silent --show-error --location --retry 3 --retry-delay 5 \
      --connect-timeout 30 --max-time 180 --max-filesize 2000000 \
      --user-agent "$UA" --header "Accept: application/json" \
      --write-out '%{http_code}\t%{url}\t%{size_download}\n' \
      --config "$cfg" > "$status" 2> "$list.stderr" || true
    grep -v -E 'returned error: 404' "$list.stderr" | head -5 || true
    $PY ingest --download-dir "$DOWNLOAD_DIR" --status "$status"
    sleep 1
  done
  if [[ "$pass" -lt "$MAX_PASSES" ]]; then
    sleep $((pass * 10))
  fi
done
rm -rf "$DOWNLOAD_DIR/batches" "$DOWNLOAD_DIR/parts" "$DOWNLOAD_DIR/pending.txt"

$PY finalize --accessions "$RECIPE_DIR/accessions.tsv" --download-dir "$DOWNLOAD_DIR" \
  --pins "$RECIPE_DIR/pins.tsv"
du -sb "$DOWNLOAD_DIR" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
