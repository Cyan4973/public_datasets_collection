#!/usr/bin/env bash
# Download every COD CIF in the pinned IUCrData ID list (cod_iucrdata_ids.txt).
# Resumable: valid files already present are skipped; rerun to complete.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="cod_iucrdata_shelx_hkl_intensity_centi_i32"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
CIF_DIR="$DOWNLOAD_DIR/cif"
STATE_DIR="$DOWNLOAD_DIR/state"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
IDS="$RECIPE_DIR/cod_iucrdata_ids.txt"
IDS_SHA256="3d093c792f5b758c22f7eab128a3b8ed8df3ce756f7af82bfb59739b0e4cbe2a"
EXPECTED_IDS=1588
WORKERS="${COD_WORKERS:-3}"

mkdir -p "$CIF_DIR" "$STATE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID workers=$WORKERS"

actual_ids_sha="$(sha256sum "$IDS" | awk '{print $1}')"
[[ "$actual_ids_sha" == "$IDS_SHA256" ]] || { echo "pinned ID list changed: $actual_ids_sha" >&2; exit 1; }
[[ "$(wc -l < "$IDS")" -eq $EXPECTED_IDS ]] || { echo "unexpected ID count" >&2; exit 1; }

# liveness check (small range GET) before the long loop
live=0
for i in 1 2 3 4 5 6; do
  if curl --silent --show-error --location --fail --range 0-63 --max-time 60 \
      --output /dev/null "https://www.crystallography.net/cod/$(head -n1 "$IDS").cif"; then
    live=1; break
  fi
  sleep $((i * 10))
done
[[ $live -eq 1 ]] || { echo "crystallography.net unreachable" >&2; exit 1; }

: > "$STATE_DIR/failed.txt"
: > "$STATE_DIR/unavailable_404.txt"
export CIF_DIR STATE_DIR
export UA="openzl-public-datasets-cod-iucrdata-download/1.0"
export MIN_DELAY="${COD_MIN_DELAY:-1}"
xargs -a "$IDS" -n 1 -P "$WORKERS" bash "$RECIPE_DIR/scripts/fetch_cif.sh"

# Recovery passes: the COD host / proxy has bursts of TLS handshake failures
# (curl rc 35/28/56) lasting tens of minutes. Retry the IDs that exhausted
# their retries sequentially, after a cooldown, a few more times.
for pass in 1 2 3 4; do
  sort -u "$STATE_DIR/failed.txt" | grep . > "$STATE_DIR/failed_pass.txt" || true
  [[ -s "$STATE_DIR/failed_pass.txt" ]] || break
  n="$(wc -l < "$STATE_DIR/failed_pass.txt")"
  cool=$((pass * 300))
  echo "[$(date -Is)] recovery pass=$pass ids=$n cooldown=${cool}s"
  sleep "$cool"
  : > "$STATE_DIR/failed.txt"
  xargs -a "$STATE_DIR/failed_pass.txt" -n 1 -P 1 bash "$RECIPE_DIR/scripts/fetch_cif.sh"
done
rm -f "$STATE_DIR/failed_pass.txt"

failed="$(sort -u "$STATE_DIR/failed.txt" | grep -c . || true)"
unavailable="$(sort -u "$STATE_DIR/unavailable_404.txt" | grep -c . || true)"

# Inventory every fetched file (size, sha256, COD svn revision)
plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'cod_id\tsize_bytes\tsha256\tsvn_revision\turl\n' > "$plan.tmp"
count=0; total=0
while read -r id; do
  f="$CIF_DIR/$id.cif"
  [[ -s "$f" ]] || continue
  size="$(stat -c %s "$f")"
  sha="$(sha256sum "$f" | awk '{print $1}')"
  rev="$(head -n 8 "$f" | sed -n 's/^#\$Revision: \([0-9]*\) \$$/\1/p')"
  printf '%s\t%s\t%s\t%s\t%s\n' "$id" "$size" "$sha" "$rev" \
    "https://www.crystallography.net/cod/$id.cif" >> "$plan.tmp"
  count=$((count + 1)); total=$((total + size))
done < "$IDS"
mv "$plan.tmp" "$plan"

# Optional pin recorded after the first full download (sources.tsv: cod_id, size_bytes, sha256)
if [[ -s "$RECIPE_DIR/sources.tsv" ]]; then
  mismatch="$(python3 -I - "$RECIPE_DIR/sources.tsv" "$plan" <<'PY'
import csv, sys
pin = {r["cod_id"]: r for r in csv.DictReader(open(sys.argv[1]), delimiter="\t")}
got = {r["cod_id"]: r for r in csv.DictReader(open(sys.argv[2]), delimiter="\t")}
bad = [k for k, r in pin.items() if k not in got or got[k]["sha256"] != r["sha256"] or got[k]["size_bytes"] != r["size_bytes"]]
print(len(bad), " ".join(bad[:20]))
PY
)"
  [[ "${mismatch%% *}" == "0" ]] || { echo "pinned sources mismatch: $mismatch" >&2; exit 1; }
  echo "pinned sources.tsv verified"
fi

echo "files=$count bytes=$total failed=$failed unavailable_404=$unavailable"
if [[ "$failed" -gt 0 ]]; then
  echo "some fetches failed after retries; rerun download.sh to resume" >&2
  exit 1
fi
[[ $count -ge 1500 ]] || { echo "too few CIFs fetched: $count" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
