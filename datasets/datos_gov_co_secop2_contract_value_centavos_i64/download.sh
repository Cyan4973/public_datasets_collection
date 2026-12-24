#!/usr/bin/env bash
# Download SECOP II Contratos Electronicos (datos.gov.co Socrata view jbjy-vk9h,
# CC BY-SA 4.0) as one projected CSV per signing month for the 117 pinned
# months in resources.tsv (2017-01..2026-11, months under 1,000 contracts
# excluded). Only id_contrato, fecha_de_firma and valor_del_contrato are
# requested; contractor identity fields are never fetched.
#
# The view is live (rowsUpdatedAt changes daily), so each month is captured
# as a snapshot: server count(*) before, 50,000-row offset pages ordered by
# (fecha_de_firma, id_contrato) (id_contrato is globally unique, so the order
# is total), server count(*) after. The month is accepted only if
# fetched == count_before == count_after with no duplicate ids; otherwise it
# is re-fetched (3 attempts). HTTP 4xx and malformed payloads are fatal.
# A provenance JSON (counts, sha256, truth-last-modified) is written per
# month; build.sh and verify.sh use only these local files.
#
# The bulk export /api/views/jbjy-vk9h/rows.csv?accessType=DOWNLOAD returns
# 410 Gone, so only the SODA /resource/ endpoint is used. No app token.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="datos_gov_co_secop2_contract_value_centavos_i64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
VIEW_URL="https://www.datos.gov.co/api/views/jbjy-vk9h.json"
CSV_URL="https://www.datos.gov.co/resource/jbjy-vk9h.csv"
JSON_URL="https://www.datos.gov.co/resource/jbjy-vk9h.json"
UA="openzl-public-datasets-secop2/1.0"
LIMIT=50000
PY="python3 -I $RECIPE_DIR/scripts/secop.py"
mkdir -p "$DL/meta" "$DL/months" "$DL/provenance" "$DL/pages" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

$PY selftest

CURL_SMALL=(curl -fsS --compressed --retry 10 --retry-delay 10 --retry-connrefused
  --connect-timeout 60 --max-time 600 -A "$UA")
CURL_PAGE=(curl -fsS --compressed --retry 10 --retry-delay 15 --retry-connrefused
  --connect-timeout 60 --speed-limit 1024 --speed-time 300 -A "$UA")

# ---- license / schema evidence and global counts (logged, small)
"${CURL_SMALL[@]}" --max-filesize 5000000 -o "$DL/meta/view.json.part" "$VIEW_URL"
mv "$DL/meta/view.json.part" "$DL/meta/view.json"
$PY check-meta --view "$DL/meta/view.json"

"${CURL_SMALL[@]}" -G "$JSON_URL" --data-urlencode '$select=count(*) AS n' \
  -o "$DL/meta/count_total.json"
"${CURL_SMALL[@]}" -G "$JSON_URL" --data-urlencode '$select=count(*) AS n' \
  --data-urlencode '$where=fecha_de_firma IS NULL' -o "$DL/meta/count_null_fecha.json"
"${CURL_SMALL[@]}" -G "$JSON_URL" \
  --data-urlencode '$select=date_trunc_ym(fecha_de_firma) AS m, count(*) AS n' \
  --data-urlencode '$group=m' --data-urlencode '$order=m' --data-urlencode '$limit=10000' \
  -o "$DL/meta/count_by_month.json"
echo "server_total_rows=$($PY count --file "$DL/meta/count_total.json")"
echo "server_rows_null_fecha_de_firma_excluded=$($PY count --file "$DL/meta/count_null_fecha.json")"
python3 -I - "$DL/meta/count_by_month.json" "$RECIPE_DIR/resources.tsv" <<'EOF'
import json, sys
rows = json.load(open(sys.argv[1]))
pinned = {l.split("\t")[0] for l in open(sys.argv[2]).read().splitlines()[1:] if l.strip()}
ex_n = ex_rows = 0
for r in rows:
    m = (r.get("m") or "")[:7]
    if m and m not in pinned:
        ex_n += 1; ex_rows += int(r["n"])
        print(f"excluded_month={m} rows={r['n']}")
print(f"excluded_months={ex_n} excluded_month_rows={ex_rows} (outside 2017-01..2026-11 or < 1,000 rows at authoring)")
EOF

next_month() {
  local y=${1%-*} m=$((10#${1#*-}))
  if [ "$m" -eq 12 ]; then printf '%04d-01' $((y + 1)); else printf '%04d-%02d' "$y" $((m + 1)); fi
}

month_count() { # $1 where-clause, $2 output file
  "${CURL_SMALL[@]}" -G "$JSON_URL" --data-urlencode '$select=count(*) AS n' \
    --data-urlencode "\$where=$1" -o "$2"
  $PY count --file "$2"
}

n_months=0
while IFS=$'\t' read -r month pinned; do
  stem="secop2_${month//-/}"
  out="$DL/months/$stem.csv"
  prov="$DL/provenance/$month.json"
  if [ -s "$out" ] && [ -s "$prov" ] && $PY check-cached --csv "$out" --provenance "$prov"; then
    echo "cache_hit month=$month"
    n_months=$((n_months + 1))
    continue
  fi
  rm -f "$prov"
  nm="$(next_month "$month")"
  where="fecha_de_firma >= '${month}-01T00:00:00' AND fecha_de_firma < '${nm}-01T00:00:00'"
  ok=0
  for attempt in 1 2 3; do
    pdir="$DL/pages/$month"
    rm -rf "$pdir"; mkdir -p "$pdir"
    fetched_at="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    cb="$(month_count "$where" "$pdir/count_before.json.txt")"
    offset=0; page=0; tlm=""
    while :; do
      pf="$pdir/p$(printf '%04d' "$page").csv"
      "${CURL_PAGE[@]}" -D "$pdir/h$(printf '%04d' "$page").txt" -G "$CSV_URL" \
        --data-urlencode '$select=id_contrato,fecha_de_firma,valor_del_contrato' \
        --data-urlencode "\$where=$where" \
        --data-urlencode '$order=fecha_de_firma,id_contrato' \
        --data-urlencode "\$limit=$LIMIT" --data-urlencode "\$offset=$offset" \
        -o "$pf.part"
      mv "$pf.part" "$pf"
      if [ -z "$tlm" ]; then
        tlm="$(tr -d '\r' < "$pdir/h$(printf '%04d' "$page").txt" | awk -F': ' 'tolower($1)=="x-soda2-truth-last-modified"{v=$2} END{print v}')"
      fi
      rows="$($PY page-rows --file "$pf" --month "$month")"
      offset=$((offset + rows)); page=$((page + 1))
      if [ "$rows" -lt "$LIMIT" ]; then break; fi
      if [ "$offset" -gt $((cb + LIMIT)) ]; then
        echo "FATAL: month=$month paging ran past count ($offset > $cb)" >&2; exit 1
      fi
      sleep 1
    done
    ca="$(month_count "$where" "$pdir/count_after.json.txt")"
    rc=0
    $PY assemble --month "$month" --pages "$pdir" --out "$out" --provenance "$prov" \
      --count-before "$cb" --count-after "$ca" --pinned "$pinned" \
      --fetched-at "$fetched_at" --truth-last-modified "${tlm:-unknown}" \
      --query "$CSV_URL?\$select=id_contrato,fecha_de_firma,valor_del_contrato&\$where=$where&\$order=fecha_de_firma,id_contrato&\$limit=$LIMIT&\$offset=k*$LIMIT" \
      || rc=$?
    if [ "$rc" -eq 0 ]; then ok=1; rm -rf "$pdir"; break; fi
    if [ "$rc" -ne 3 ]; then echo "FATAL: month=$month invalid payload" >&2; exit 1; fi
    echo "WARNING: month=$month attempt=$attempt count drift; re-fetching in 60 s"
    sleep 60
  done
  if [ "$ok" -ne 1 ]; then echo "FATAL: month=$month failed to reach a consistent snapshot" >&2; exit 1; fi
  n_months=$((n_months + 1))
done < <(tail -n +2 "$RECIPE_DIR/resources.tsv")

expected="$(tail -n +2 "$RECIPE_DIR/resources.tsv" | grep -c .)"
if [ "$n_months" != "$expected" ]; then
  echo "FATAL: validated $n_months months, expected $expected" >&2; exit 1
fi
rmdir "$DL/pages" 2>/dev/null || true
bytes="$(cat "$DL"/months/secop2_*.csv | wc -c | tr -d ' ')"
echo "validated_months=$n_months csv_bytes=$bytes"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
