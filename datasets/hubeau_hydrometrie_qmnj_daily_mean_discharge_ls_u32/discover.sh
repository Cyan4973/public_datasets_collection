#!/usr/bin/env bash
# One-off documentation of how stations.tsv was resolved (run 2026-12-23 UTC).
# Fetches the complete Hub'Eau hydrometric station referential (6,578 stations,
# in service and closed, one page of size 10000) and writes the sorted station
# list. Not part of the download/build path; download.sh uses the committed
# stations.tsv.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hubeau_hydrometrie_qmnj_daily_mean_discharge_ls_u32"
OUT_DIR="$DATA_DIR/extracted/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$OUT_DIR" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1

URL="https://hubeau.eaufrance.fr/api/v2/hydrometrie/referentiel/stations?size=10000&format=json&fields=code_station,code_site,libelle_station,en_service,date_ouverture_station,date_fermeture_station,code_departement,type_station"
curl -fsS --compressed --retry 5 --retry-delay 10 --retry-all-errors --max-time 300 \
  -o "$OUT_DIR/referentiel_stations.json" "$URL"
python3 -I "$RECIPE_DIR/scripts/discover.py" "$OUT_DIR/referentiel_stations.json" > "$OUT_DIR/stations.tsv"
wc -l "$OUT_DIR/stations.tsv"
echo "compare with $RECIPE_DIR/stations.tsv (diff only if the referential changed)"
