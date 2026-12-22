#!/usr/bin/env bash
# Fetch PDB-REDO databank final re-refined models (<id>_final.cif) for every
# STRIDE-th entry of the pinned RCSB population (population_ids.txt).
#
# Per selected entry:
#   1. GET https://pdb-redo.eu/db/<id>/data.json (~25 KB). Validate it (JSON,
#      pdbid matches, EXPTYP X-ray, BREFTYPE present). 404 -> skipped_404.
#      BREFTYPE != ISOT (anisotropic / overall / group B model) -> skipped_breftype;
#      the big cif is then not fetched.
#   2. GET https://pdb-redo.eu/db/<id>/<id>_final.cif (full file; the server
#      ignores Range and serves no compressed variant). 404 -> skipped_404.
#      Validate with scripts/pdbredo_bfactor.py validate-cif (ASCII mmCIF, data
#      block names the entry, _atom_site loop with B_iso_or_equiv/type_symbol/
#      model columns, every B on the 2-decimal lattice in (0, 655.35], model 1).
#      Malformed payload (HTML/JSON error page, truncation) -> refetch, up to 3
#      times, then 'invalid'. Well-formed but outside the value policy ->
#      'excluded_policy' (reason recorded, no refetch).
#   3. Record the upstream cif size and sha256, then store it gzip-compressed
#      (gzip -n) as cif/<id>_final.cif.gz to keep the local footprint ~4x
#      smaller. build/verify check the decompressed bytes against the recorded
#      upstream sha256. PDB-REDO re-runs entries over time, so the per-file
#      sha256 values are recorded in selection.tsv at download time.
# Resumable: validated entries (and their markers) are kept and skipped.
# Fallback if the server throttles: STRIDE=50 bash download.sh.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="pdbredo_xray_final_model_atom_bfactor_centi_u16"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
CIF_DIR="$DOWNLOAD_DIR/cif"
JSON_DIR="$DOWNLOAD_DIR/json"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
STRIDE="${STRIDE:-25}"
PACE_SECONDS="${PACE_SECONDS:-0.2}"
MAX_DISK_BYTES="${MAX_DISK_BYTES:-4500000000}"
POP="$RECIPE_DIR/population_ids.txt"
POP_SHA256="e17739007e5351f8c443b6d87c0dba1771fcb77161d8b5a283a3aaf4471b20d3"
BASE_URL="https://pdb-redo.eu/db"
UA="openzl-public-datasets-pdbredo-download/1.0"
PY="python3 -I $RECIPE_DIR/scripts/pdbredo_bfactor.py"

mkdir -p "$CIF_DIR" "$JSON_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID stride=$STRIDE"

[[ "$STRIDE" = 25 || "$STRIDE" = 50 ]] || { echo "STRIDE must be 25 or 50" >&2; exit 1; }
[[ "$(sha256sum "$POP" | awk '{print $1}')" = "$POP_SHA256" ]] || {
  echo "population_ids.txt sha256 mismatch" >&2; exit 1; }
[[ "$(wc -l < "$POP")" -eq 81905 ]] || { echo "population count mismatch" >&2; exit 1; }
$PY selftest

# Liveness: one-byte range GET with -L (the server ignores Range and returns
# the whole small file, which is fine for 1cbs data.json).
code=000
for live_try in 1 2 3 4 5 6; do
  code="$(curl -sS -L -o /dev/null -r 0-0 -w '%{http_code}' --max-time 60 \
    --user-agent "$UA" "$BASE_URL/1cbs/data.json" || true)"
  [[ "$code" = 200 || "$code" = 206 ]] && break
  echo "liveness http=$code try=$live_try" >&2
  sleep $((live_try * 15))
done
[[ "$code" = 200 || "$code" = 206 ]] || { echo "liveness check failed http=$code" >&2; exit 1; }

mapfile -t SELECTION < <(awk -v s="$STRIDE" 'NF && (NR - 1) % s == 0 {print $1}' "$POP")
echo "selected=${#SELECTION[@]} of $(wc -l < "$POP")"

fetch() {  # $1=url $2=out; prints the final HTTP code (200/404) or fails
  local attempt=0 code
  while :; do
    attempt=$((attempt + 1))
    code="$(curl -sS -L --retry 6 --retry-delay 10 --retry-connrefused \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" -o "$2" -w '%{http_code}' "$1" || true)"
    sleep "$PACE_SECONDS"
    if [[ "$code" = 200 || "$code" = 404 ]]; then
      echo "$code"; return 0
    elif (( attempt >= 5 )); then
      echo "giving up on $1 after $attempt attempts (http=$code); re-run to resume" >&2
      return 1
    fi
    echo "retry $1 http=$code attempt=$attempt" >&2
    sleep $((attempt * 30))
  done
}

SEL_TSV="$DOWNLOAD_DIR/selection.tsv"
SEL_TMP="$SEL_TSV.tmp"
{
  echo "# stride=$STRIDE population_sha256=$POP_SHA256"
  printf 'pdb_id\tstatus\tbreftype\tdotls\tresolution\tversion\tjson_sha256\tcif_bytes\tcif_sha256\tgz_sha256\tdetail\n'
} > "$SEL_TMP"

n=0; ok=0; s404=0; sbt=0; excl=0; inval=0; fetched=0
for id in "${SELECTION[@]}"; do
  n=$((n + 1))
  json="$JSON_DIR/$id.data.json"
  gz="$CIF_DIR/${id}_final.cif.gz"
  meta="$CIF_DIR/${id}.meta"          # cif_bytes<TAB>cif_sha256 of the upstream file
  status=""; detail=""; bt=""; tls=""; res=""; ver=""; jsha=""

  # --- step 1: data.json ---------------------------------------------------
  if [[ -e "$JSON_DIR/$id.404" ]]; then
    status=skipped_404; detail="data.json 404"
  elif [[ -e "$JSON_DIR/$id.invalid" ]]; then
    status=invalid; detail="data.json: $(head -c 200 "$JSON_DIR/$id.invalid" | tr '\t\n' '  ')"
  else
    if [[ ! -s "$json" ]]; then
      jtry=0
      while :; do
        jtry=$((jtry + 1))
        c="$(fetch "$BASE_URL/$id/data.json" "$json.part")" || exit 1
        if [[ "$c" = 404 ]]; then
          rm -f "$json.part"; : > "$JSON_DIR/$id.404"; break
        fi
        if out="$($PY check-json "$json.part" "$id" 2>&1)"; then
          mv "$json.part" "$json"; break
        fi
        rm -f "$json.part"
        echo "data.json validation failed for $id (try $jtry): $out" >&2
        if (( jtry >= 3 )); then printf '%s\n' "$out" > "$JSON_DIR/$id.invalid"; break; fi
        sleep 10
      done
    fi
    if [[ -e "$JSON_DIR/$id.404" ]]; then
      status=skipped_404; detail="data.json 404"
    elif [[ -e "$JSON_DIR/$id.invalid" ]]; then
      status=invalid; detail="data.json invalid"
    else
      IFS=$'\t' read -r bt tls res ver < <($PY check-json "$json" "$id")
      jsha="$(sha256sum "$json" | awk '{print $1}')"
      if [[ "$bt" != ISOT ]]; then
        status=skipped_breftype; detail="BREFTYPE=$bt"
      fi
    fi
  fi

  # --- step 2: final.cif ---------------------------------------------------
  if [[ -z "$status" ]]; then
    if [[ -s "$gz" && -s "$meta" ]]; then
      status=ok
    elif [[ -e "$CIF_DIR/$id.404" ]]; then
      status=skipped_404; detail="final.cif 404"
    elif [[ -e "$CIF_DIR/$id.policy" ]]; then
      status=excluded_policy; detail="$(head -c 200 "$CIF_DIR/$id.policy" | tr '\t\n' '  ')"
    elif [[ -e "$CIF_DIR/$id.invalid" ]]; then
      status=invalid; detail="$(head -c 200 "$CIF_DIR/$id.invalid" | tr '\t\n' '  ')"
    else
      part="$CIF_DIR/${id}_final.cif.part"
      vtry=0
      while :; do
        vtry=$((vtry + 1))
        c="$(fetch "$BASE_URL/$id/${id}_final.cif" "$part")" || exit 1
        if [[ "$c" = 404 ]]; then
          rm -f "$part"; : > "$CIF_DIR/$id.404"; status=skipped_404; detail="final.cif 404"
          break
        fi
        vrc=0
        vout="$($PY validate-cif "$part" "$id" 2>&1)" || vrc=$?
        if (( vrc == 0 )); then
          printf '%s\t%s\n' "$(stat -c %s "$part")" "$(sha256sum "$part" | awk '{print $1}')" > "$meta.tmp"
          gzip -n -6 -c "$part" > "$gz.tmp"
          mv "$gz.tmp" "$gz"; mv "$meta.tmp" "$meta"; rm -f "$part"
          status=ok; fetched=$((fetched + 1))
          break
        elif (( vrc == 4 )); then
          rm -f "$part"; printf '%s\n' "$vout" > "$CIF_DIR/$id.policy"
          status=excluded_policy; detail="$(printf '%s' "$vout" | head -c 200 | tr '\t\n' '  ')"
          echo "excluded_policy $id: $vout"
          break
        fi
        rm -f "$part"
        echo "cif validation failed for $id (try $vtry): $vout" >&2
        if (( vtry >= 3 )); then
          printf '%s\n' "$vout" > "$CIF_DIR/$id.invalid"; status=invalid
          detail="$(printf '%s' "$vout" | head -c 200 | tr '\t\n' '  ')"
          break
        fi
        sleep 10
      done
    fi
  fi

  cbytes=""; csha=""; gsha=""
  case "$status" in
    ok) ok=$((ok + 1))
        IFS=$'\t' read -r cbytes csha < "$meta"
        gsha="$(sha256sum "$gz" | awk '{print $1}')" ;;
    skipped_404) s404=$((s404 + 1)) ;;
    skipped_breftype) sbt=$((sbt + 1)) ;;
    excluded_policy) excl=$((excl + 1)) ;;
    invalid) inval=$((inval + 1)) ;;
  esac
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$id" "$status" "$bt" "$tls" "$res" "$ver" \
    "$jsha" "$cbytes" "$csha" "$gsha" "$detail" >> "$SEL_TMP"

  if (( n % 100 == 0 )); then
    used="$(du -sb "$DOWNLOAD_DIR" | awk '{print $1}')"
    echo "[$(date -Is)] progress $n/${#SELECTION[@]} ok=$ok new=$fetched skipped_404=$s404" \
      "skipped_breftype=$sbt excluded_policy=$excl invalid=$inval disk=$used"
    (( used <= MAX_DISK_BYTES )) || { echo "local footprint $used exceeds $MAX_DISK_BYTES; stopping" >&2; exit 1; }
  fi
done

mv "$SEL_TMP" "$SEL_TSV"
total_bytes="$(du -sb "$DOWNLOAD_DIR" | awk '{print $1}')"
max_skip=$(( ${#SELECTION[@]} / 5 ))
(( s404 <= max_skip )) || { echo "too many 404 skips: $s404" >&2; exit 1; }
max_invalid=$(( ${#SELECTION[@]} / 100 ))
(( inval <= max_invalid )) || { echo "too many invalid payloads: $inval" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID selected=${#SELECTION[@]} ok=$ok new=$fetched" \
  "skipped_404=$s404 skipped_breftype=$sbt excluded_policy=$excl invalid=$inval disk_bytes=$total_bytes"
