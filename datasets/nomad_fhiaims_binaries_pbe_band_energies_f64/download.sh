#!/usr/bin/env bash
# Fetch the NOMAD archive band-structure JSON for the 80 pinned FHI-aims entries
# listed in entries.tsv (one POST /entries/{id}/archive/query per entry, with a
# server-side field projection). Each response is validated semantically
# (identity, license == "CC BY 4.0", program version, exactly one
# band_structure_electronic, rectangular ascending finite energies in J) before
# it is accepted. Re-runs skip responses that already validate.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nomad_fhiaims_binaries_pbe_band_energies_f64"
API="https://nomad-lab.eu/prod/v1/api/v1"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
ARCHIVE_DIR="$DOWNLOAD_DIR/archives"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-nomad-download/1.0"
BODY='{"required":{"metadata":{"entry_id":"*","upload_id":"*","mainfile":"*","license":"*"},"results":{"material":{"chemical_formula_reduced":"*"}},"run":{"program":"*","calculation":{"band_structure_electronic":{"segment":{"energies":"*"}}}}}}'

mkdir -p "$ARCHIVE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

validate() {
  python3 -I "$RECIPE_DIR/scripts/nomad_band.py" validate \
    --archive="$1" --entry-id="$2" --upload-id="$3" --mainfile="$4" --formula="$5"
}

count=0
fetched=0
total_bytes=0
while IFS=$'\t' read -r element_dir formula entry_id upload_id mainfile _rest; do
  [[ "$element_dir" != "element_dir" ]] || continue
  target="$ARCHIVE_DIR/$entry_id.json"
  if [[ -s "$target" ]] && validate "$target" "$entry_id" "$upload_id" "$mainfile" "$formula" >/dev/null 2>&1; then
    echo "cache_hit entry=$entry_id dir=$element_dir"
  else
    rm -f "$target"
    ok=0
    for attempt in 1 2 3; do
      echo "fetch entry=$entry_id dir=$element_dir formula=$formula attempt=$attempt"
      if curl --fail --silent --show-error --location \
          --retry 6 --retry-delay 10 --retry-all-errors \
          --connect-timeout 30 --max-time 900 --speed-limit 1024 --speed-time 120 \
          --max-filesize 50000000 \
          --user-agent "$UA" -H 'Content-Type: application/json' -H 'Accept: application/json' \
          -X POST --data "$BODY" \
          --output "$target.part" "$API/entries/$entry_id/archive/query" \
        && validate "$target.part" "$entry_id" "$upload_id" "$mainfile" "$formula"; then
        mv "$target.part" "$target"
        ok=1
        break
      fi
      rm -f "$target.part"
      sleep $((attempt * 15))
    done
    [[ "$ok" = 1 ]] || { echo "giving up on entry=$entry_id" >&2; exit 1; }
    fetched=$((fetched + 1))
    sleep 1
  fi
  count=$((count + 1))
  total_bytes=$((total_bytes + $(stat -c %s "$target")))
done < "$RECIPE_DIR/entries.tsv"

[[ "$count" = 80 ]] || { echo "unexpected entry count: $count" >&2; exit 1; }
(cd "$ARCHIVE_DIR" && sha256sum -- *.json) > "$DOWNLOAD_DIR/archives.sha256"
echo "[$(date -Is)] download done dataset=$DATASET_ID entries=$count fetched=$fetched bytes=$total_bytes"
