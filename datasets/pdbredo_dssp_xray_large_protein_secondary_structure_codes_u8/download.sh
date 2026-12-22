#!/usr/bin/env bash
# Fetch legacy DSSP files from the PDB-REDO DSSP databank for every STRIDE-th
# entry of the pinned RCSB population (population_ids.txt).
#
# - Paced (~2 requests/s), resumable: validated files are kept and skipped.
# - Every 200 response is validated (gzip, 'DSSP, NKI version 4.' header, HEADER
#   names the requested entry, residue-line count equals the declared total,
#   every STRUCTURE byte in the 9-symbol alphabet) before it is accepted.
# - HTTP 404 on /legacy = entry has no legacy-format file: logged and skipped.
#   The mmCIF variant is never substituted (different coil encoding).
#   Recently released IDs (10xx-14xx) are often not yet in the databank.
# - A well-formed file that declares 0 residues (CA-only models, e.g. 1c51:
#   DSSP assigns nothing) is kept and recorded as 'empty'; build excludes it.
# - A payload that fails validation on 3 fresh fetches is recorded as
#   'invalid' and skipped; the run fails if more than 1% are invalid.
# - Intermittent HTTP 503s are retried (liveness check and every fetch).
# - Fallback if the server throttles persistently: STRIDE=8 bash download.sh
#   (documented in manifest.toml); build.sh accepts only stride 4 or 8.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="pdbredo_dssp_xray_large_protein_secondary_structure_codes_u8"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
LEGACY_DIR="$DOWNLOAD_DIR/legacy"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
STRIDE="${STRIDE:-4}"
PACE_SECONDS="${PACE_SECONDS:-0.3}"
POP="$RECIPE_DIR/population_ids.txt"
POP_SHA256="42119043ef767a3c96f35758c56c8fc87a6ef90f96c882f1f7cda1e1854eb5ad"
BASE_URL="https://pdb-redo.eu/dssp/db"
UA="openzl-public-datasets-dssp-download/1.0"
PY="python3 -I $RECIPE_DIR/scripts/dssp_legacy.py"

mkdir -p "$LEGACY_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID stride=$STRIDE"

[[ "$STRIDE" = 4 || "$STRIDE" = 8 ]] || { echo "STRIDE must be 4 or 8" >&2; exit 1; }
[[ "$(sha256sum "$POP" | awk '{print $1}')" = "$POP_SHA256" ]] || {
  echo "population_ids.txt sha256 mismatch" >&2; exit 1; }
[[ "$(wc -l < "$POP")" -eq 34311 ]] || { echo "population count mismatch" >&2; exit 1; }

# Liveness: the server does not answer HEAD, so use a one-byte range GET.
# The server returns intermittent 503s, so retry a few times before giving up.
for live_try in 1 2 3 4 5 6; do
  code="$(curl -sS -L -o /dev/null -r 0-0 -w '%{http_code}' --max-time 60 \
    --user-agent "$UA" "$BASE_URL/pdb_00001cbs/legacy" || true)"
  [[ "$code" = 200 || "$code" = 206 ]] && break
  echo "liveness http=$code try=$live_try" >&2
  sleep $((live_try * 15))
done
[[ "$code" = 200 || "$code" = 206 ]] || { echo "liveness check failed http=$code" >&2; exit 1; }

mapfile -t SELECTION < <(awk -v s="$STRIDE" 'NF && (NR - 1) % s == 0 {print $1}' "$POP")
echo "selected=${#SELECTION[@]} of $(wc -l < "$POP")"

SEL_TSV="$DOWNLOAD_DIR/selection.tsv"
SEL_TMP="$SEL_TSV.tmp"
{
  echo "# stride=$STRIDE population_sha256=$POP_SHA256"
  printf 'pdb_id\tstatus\tbytes\tsha256\n'
} > "$SEL_TMP"

fetch_one() {  # $1=id $2=out; prints the HTTP code
  local attempt=0 code
  while :; do
    attempt=$((attempt + 1))
    code="$(curl -sS -L -H 'Accept-Encoding: gzip' \
      --retry 6 --retry-delay 10 --retry-connrefused \
      --connect-timeout 30 --max-time 600 --speed-limit 512 --speed-time 120 \
      --user-agent "$UA" -o "$2" -w '%{http_code}' \
      "$BASE_URL/pdb_0000$1/legacy" || true)"
    sleep "$PACE_SECONDS"
    if [[ "$code" = 200 || "$code" = 404 ]]; then
      echo "$code"; return 0
    elif (( attempt >= 5 )); then
      echo "giving up on $1 after $attempt attempts (http=$code); re-run to resume," \
        "or use STRIDE=8 if the server is throttling" >&2
      return 1
    fi
    echo "retry $1 http=$code attempt=$attempt" >&2
    sleep $((attempt * 30))
  done
}

# Per-entry status (selection.tsv):
#   ok          valid legacy file with >= 1 residue        -> legacy/<id>.dssp.gz
#   empty       well-formed DSSP 4.x file declaring 0 residues (e.g. CA-only
#               models such as 1c51); kept as legacy/<id>.dssp.gz + <id>.empty
#   skipped_404 no legacy file on the server                -> <id>.404 marker
#   invalid     payload failed validation on 3 fresh fetches -> <id>.invalid
#               (reason inside; delete the marker to retry). Run fails if > 1%.
fetched=0; cached=0; skipped=0; empty=0; invalid=0; n=0
for id in "${SELECTION[@]}"; do
  n=$((n + 1))
  target="$LEGACY_DIR/$id.dssp.gz"
  marker="$LEGACY_DIR/$id.404"
  emarker="$LEGACY_DIR/$id.empty"
  imarker="$LEGACY_DIR/$id.invalid"
  status=ok
  if [[ -s "$target" ]]; then
    cached=$((cached + 1))
    [[ -e "$emarker" ]] && status=empty
  elif [[ -e "$marker" ]]; then
    status=skipped_404
  elif [[ -e "$imarker" ]]; then
    status=invalid
  else
    part="$target.part"
    vtry=0
    while :; do
      vtry=$((vtry + 1))
      code="$(fetch_one "$id" "$part")" || exit 1
      if [[ "$code" = 404 ]]; then
        rm -f "$part"; : > "$marker"; status=skipped_404
        echo "skip_404 $id"
        break
      fi
      vrc=0
      vout="$($PY validate "$part" "$id" 2>&1)" || vrc=$?
      if (( vrc == 0 )); then
        mv "$part" "$target"; fetched=$((fetched + 1))
        break
      elif (( vrc == 3 )); then
        mv "$part" "$target"; : > "$emarker"; status=empty; fetched=$((fetched + 1))
        echo "empty_0_residues $id"
        break
      fi
      rm -f "$part"
      echo "validation failed for $id (try $vtry): $vout" >&2
      if (( vtry >= 3 )); then
        printf '%s\n' "$vout" > "$imarker"; status=invalid
        echo "invalid $id after $vtry fetches"
        break
      fi
      sleep 10
    done
  fi
  case "$status" in
    ok|empty)
      [[ "$status" = empty ]] && empty=$((empty + 1))
      printf '%s\t%s\t%s\t%s\n' "$id" "$status" "$(stat -c %s "$target")" \
        "$(sha256sum "$target" | awk '{print $1}')" >> "$SEL_TMP" ;;
    skipped_404)
      skipped=$((skipped + 1)); printf '%s\tskipped_404\t0\t\n' "$id" >> "$SEL_TMP" ;;
    invalid)
      invalid=$((invalid + 1)); printf '%s\tinvalid\t0\t\n' "$id" >> "$SEL_TMP" ;;
  esac
  if (( n % 250 == 0 )); then
    echo "[$(date -Is)] progress $n/${#SELECTION[@]} fetched=$fetched cached=$cached" \
      "skipped_404=$skipped empty=$empty invalid=$invalid"
  fi
done

mv "$SEL_TMP" "$SEL_TSV"
total_bytes="$(du -sb "$LEGACY_DIR" | awk '{print $1}')"
max_skip=$(( ${#SELECTION[@]} / 10 ))
(( skipped <= max_skip )) || { echo "too many 404 skips: $skipped" >&2; exit 1; }
max_invalid=$(( ${#SELECTION[@]} / 100 ))
(( invalid <= max_invalid )) || { echo "too many invalid payloads: $invalid" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID selected=${#SELECTION[@]}" \
  "fetched=$fetched cached=$cached skipped_404=$skipped empty=$empty invalid=$invalid bytes=$total_bytes"
