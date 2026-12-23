#!/usr/bin/env bash
# Fetch the Hub'Eau Hydrometrie daily mean discharge (QmnJ) of every pinned
# station (stations.tsv, 6,578 codes) up to the pinned end date 2026-12-01,
# 100 station codes per request chain (the API maximum for code_entite),
# following the server cursor (Link rel="next", size=20000) page by page.
# Pages are stored as the raw gzip response bodies. Every page is validated
# semantically before it is kept; a batch is complete when its DONE manifest
# exists. Re-running skips complete batches and restarts incomplete ones.
# Also fetches the licence page (validated) and the live station referential.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hubeau_hydrometrie_qmnj_daily_mean_discharge_ls_u32"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
STATIONS="$RECIPE_DIR/stations.tsv"
HUBEAU="$RECIPE_DIR/scripts/hubeau.py"

API="https://hubeau.eaufrance.fr/api/v2/hydrometrie"
END_DATE="2026-12-01"   # pinned date_fin_obs_elab (inclusive)
FIELDS="code_station,date_obs_elab,resultat_obs_elab,code_statut,code_qualification"
PAGE_SIZE=20000
PAUSE_S="${PAUSE_S:-1}"
MAX_PAGES_PER_BATCH=2000
UA="openzl-public-datasets-hubeau-qmnj/1.0"

mkdir -p "$DOWNLOAD_DIR/batches" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID end_date=$END_DATE"

small_fetch() {  # small_fetch <url> <out>: small documents, decompressed on the fly
  curl --fail --silent --show-error --location --compressed \
    --retry 6 --retry-delay 15 --retry-all-errors \
    --connect-timeout 30 --max-time 600 --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$2" "$1"
}

page_fetch() {  # page_fetch <url> <header_out> <body_out>: raw gzip body kept as served
  curl --fail --silent --show-error \
    --retry 8 --retry-delay 15 --retry-all-errors \
    --connect-timeout 30 --max-time 900 --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" -H "Accept-Encoding: gzip" \
    --dump-header "$2" --output "$3" "$1"
}

# --- Licence evidence --------------------------------------------------------
LICENSE_FILE="$DOWNLOAD_DIR/conditions-generales.html"
if [[ ! -s "$LICENSE_FILE" ]]; then
  small_fetch "https://hubeau.eaufrance.fr/page/conditions-generales" "$LICENSE_FILE.part"
  mv "$LICENSE_FILE.part" "$LICENSE_FILE"
fi
python3 -I "$HUBEAU" license "$LICENSE_FILE" || { rm -f "$LICENSE_FILE"; exit 1; }

# --- Live station referential (metadata; drift vs the pin is logged) ---------
REF_FILE="$DOWNLOAD_DIR/referentiel_stations.json"
if [[ ! -s "$REF_FILE" ]]; then
  small_fetch "$API/referentiel/stations?size=10000&format=json&fields=code_station,code_site,libelle_station,en_service,date_ouverture_station,date_fermeture_station,code_departement,type_station" "$REF_FILE.part"
  mv "$REF_FILE.part" "$REF_FILE"
fi
python3 -I "$HUBEAU" referentiel "$REF_FILE" "$STATIONS" || { rm -f "$REF_FILE"; exit 1; }

# --- QmnJ pages, batch by batch ---------------------------------------------
NB="$(python3 -I "$HUBEAU" batches "$STATIONS")"
echo "batches=$NB (100 station codes each)"
failures=0
total_pages=0
for ((b = 0; b < NB; b++)); do
  bdir="$DOWNLOAD_DIR/batches/b$(printf '%03d' "$b")"
  if python3 -I "$HUBEAU" batch-check "$bdir"; then
    echo "[$(date -Is)] batch $b complete (skipped)"
    continue
  fi
  ok=0
  for battempt in 1 2 3; do
    rm -rf "$bdir"
    mkdir -p "$bdir"
    codes="$(python3 -I "$HUBEAU" codes "$STATIONS" "$b")"
    url="$API/obs_elab.csv?code_entite=${codes}&grandeur_hydro_elab=QmnJ&date_fin_obs_elab=${END_DATE}&fields=${FIELDS}&size=${PAGE_SIZE}"
    last_key=""
    page=0
    : > "$bdir/pages.jsonl.part"
    batch_ok=1
    while :; do
      page=$((page + 1))
      if (( page > MAX_PAGES_PER_BATCH )); then echo "  batch $b: page limit exceeded"; batch_ok=0; break; fi
      name="p$(printf '%04d' "$page")"
      got=0
      for attempt in 1 2 3 4 5 6; do
        rm -f "$bdir/$name.hdr" "$bdir/$name.csv.gz" "$bdir/$name.part"
        if page_fetch "$url" "$bdir/$name.hdr" "$bdir/$name.part"; then
          mv "$bdir/$name.part" "$bdir/$name.csv.gz"
          set +e
          summary="$(python3 -I "$HUBEAU" page "$STATIONS" "$b" "$bdir/$name.hdr" "$bdir/$name.csv.gz" "$last_key")"
          rc=$?
          set -e
          if [[ $rc -eq 0 ]]; then got=1; break; fi
          echo "  batch $b $name attempt $attempt: invalid payload: ${summary:0:400}"
        else
          echo "  batch $b $name attempt $attempt: transport failure"
        fi
        sleep $((30 * attempt))
      done
      if [[ $got -ne 1 ]]; then batch_ok=0; break; fi
      read -r rows nxt last_key < <(python3 -I -c 'import json,sys; d=json.loads(sys.argv[1]); print(d["rows"], d["next"] or "-", d["last"] or "-")' "$summary")
      [[ "$last_key" == "-" ]] && last_key=""
      if [[ "$rows" -eq 0 ]]; then
        # Terminal empty page (HTTP 200, next=null): nothing to keep.
        rm -f "$bdir/$name.hdr" "$bdir/$name.csv.gz"
        break
      fi
      printf '%s\n' "$summary" >> "$bdir/pages.jsonl.part"
      total_pages=$((total_pages + 1))
      if [[ "$nxt" == "-" ]]; then break; fi
      url="$nxt"
      sleep "$PAUSE_S"
    done
    if [[ $batch_ok -eq 1 ]]; then
      mv "$bdir/pages.jsonl.part" "$bdir/pages.jsonl"
      python3 -I "$HUBEAU" finish-batch "$bdir" "$b" "$bdir/pages.jsonl"
      ok=1
      break
    fi
    echo "  batch $b attempt $battempt failed; restarting the batch after 120 s"
    sleep 120
  done
  if [[ $ok -ne 1 ]]; then
    echo "[$(date -Is)] FAILED batch $b"
    failures=$((failures + 1))
  else
    echo "[$(date -Is)] batch $b done"
  fi
done

# --- Inventory ---------------------------------------------------------------
python3 -I - "$DOWNLOAD_DIR" <<'PY'
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
rows = pages = stations = 0
with open(root / "download_inventory.jsonl", "w", encoding="utf-8") as out:
    for done in sorted(root.glob("batches/b*/DONE")):
        meta = json.loads(done.read_text(encoding="utf-8"))
        out.write(json.dumps({"batch": meta["batch"], "pages": len(meta["pages"]), "rows": meta["rows"],
                              "stations": meta["stations"]}) + "\n")
        rows += meta["rows"]; pages += len(meta["pages"]); stations += len(meta["stations"])
print(f"inventory: batches_done={len(list(root.glob('batches/b*/DONE')))} pages={pages} rows={rows} stations_with_rows={stations}")
PY
du -sb "$DOWNLOAD_DIR"
if [[ $failures -ne 0 ]]; then
  echo "[$(date -Is)] download FAILED: $failures batch(es) incomplete (re-run to resume)"
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID pages_this_run=$total_pages"
