#!/usr/bin/env bash
# Download the pinned inputs of pudl_ferc_eqr_energy_transaction_price_quantity_f64:
#   * license evidence: the PUDL FERC EQR datapackage.json (CC-BY-4.0 at package
#     and resource level, transactions schema), validated by content
#   * for each quarter pinned in resources.tsv (2013q3, 2013q4) of
#     s3://pudl.catalyst.coop/ferceqr/core_ferceqr__transactions/<q>.parquet:
#       - the Parquet footer (HTTP range: last footer_len+8 bytes), checked
#         against the pinned SHA-256
#       - only five column chunks per row group (seller_company_id_ferc,
#         product_name, rate_units, price, transaction_quantity), HTTP ranges
#         derived from the footer, each checked against total_compressed_size
#     The ~315-325 MB objects are never fetched whole. PUDL republishes the
#     ferceqr/ prefix without versioning, so every range response must carry
#     the pinned ETag and total object size (Content-Range): a replaced object
#     fails loudly. Each quarter is then fully decoded and semantically checked
#     (scripts/eqr.py check-quarter) before it is marked complete.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pudl_ferc_eqr_energy_transaction_price_quantity_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES_TSV="$RECIPE_DIR/resources.tsv"
BASE="https://s3.us-west-2.amazonaws.com/pudl.catalyst.coop"
DATAPACKAGE_URL="$BASE/ferceqr/datapackage.json"
UA="openzl-public-datasets-pudl-ferceqr/1.0"
PY="python3 -I -B $RECIPE_DIR/scripts/eqr.py"

mkdir -p "$DOWNLOAD_DIR/license" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_eqrpq.py"

# ---- license evidence -------------------------------------------------------------
DP="$DOWNLOAD_DIR/license/datapackage.json"
rm -f "$DP.part"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 300 --max-filesize 20000000 --user-agent "$UA" --output "$DP.part" "$DATAPACKAGE_URL"
mv "$DP.part" "$DP"
python3 -I - "$DP" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
def cc_by(lics):
    return any(l.get("name") == "CC-BY-4.0" and "creativecommons.org/licenses/by/4.0" in l.get("path", "") for l in lics or [])
if d.get("name") != "ferceqr" or not cc_by(d.get("licenses")):
    raise SystemExit("datapackage.json: package is not ferceqr under CC-BY-4.0")
res = {r["name"]: r for r in d.get("resources", [])}
tx = res.get("core_ferceqr__transactions")
if tx is None or not cc_by(tx.get("licenses")):
    raise SystemExit("datapackage.json: core_ferceqr__transactions missing or not CC-BY-4.0")
fields = {f["name"]: f for f in tx["schema"]["fields"]}
for name, typ in (("price", "number"), ("transaction_quantity", "number"), ("product_name", "string"),
                  ("rate_units", "string"), ("seller_company_id_ferc", "string")):
    if fields.get(name, {}).get("type") != typ:
        raise SystemExit(f"datapackage.json: transactions field {name} is not {typ}")
print(f"license_validation=ok license=CC-BY-4.0 pudl_version={d.get('version')} created={d.get('created')}")
PY

# ---- ranged GET with ETag / object-size pinning ------------------------------------
range_get() {  # url range dest expected_len etag object_size
  local url="$1" rng="$2" dest="$3" len="$4" etag="$5" osize="$6" hdr="$3.hdr"
  rm -f "$dest.part" "$hdr"
  curl --fail --silent --show-error --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize $((len + 1)) \
    --range "$rng" --user-agent "$UA" --dump-header "$hdr" --output "$dest.part" "$url"
  local got_etag got_total got_len
  got_etag="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="etag:"{print $2}' | tail -n 1 | tr -d '"')"
  got_total="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:"{print $3}' | tail -n 1 | sed 's#.*/##')"
  got_len="$(wc -c < "$dest.part")"
  rm -f "$hdr"
  if [ "$got_etag" != "$etag" ]; then
    echo "ERROR: $url ETag '$got_etag' != pinned '$etag' (PUDL republished the object; re-run discover.sh and review)"
    rm -f "$dest.part"; return 1
  fi
  if [ "$got_total" != "$osize" ]; then
    echo "ERROR: $url object size '$got_total' != pinned '$osize'"; rm -f "$dest.part"; return 1
  fi
  if [ "$got_len" != "$len" ]; then
    echo "ERROR: $url range $rng returned $got_len bytes, expected $len"; rm -f "$dest.part"; return 1
  fi
  mv "$dest.part" "$dest"
}

# ---- per-quarter footer + column chunks ---------------------------------------------
quarters=0
bytes=0
while IFS=$'\t' read -r quarter key size etag flen fsha nrows nrg cbytes; do
  case "$quarter" in ''|'#'*) continue ;; esac
  quarters=$((quarters + 1))
  bytes=$((bytes + cbytes + flen + 8))
  qdir="$DOWNLOAD_DIR/$quarter"
  mark="$qdir/.complete"
  stamp="$key $etag $fsha $cbytes"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -rf "$qdir"; fi
  if [ -f "$mark" ] && [ "$(cat "$mark")" = "$stamp" ]; then
    echo "cache_hit $quarter"
    continue
  fi
  rm -f "$mark"
  mkdir -p "$qdir"
  url="$BASE/$key"
  footer="$qdir/footer.bin"
  if [ ! -f "$footer" ] || [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
    range_get "$url" "$((size - flen - 8))-$((size - 1))" "$footer" "$((flen + 8))" "$etag" "$size"
  fi
  if [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
    echo "ERROR: $quarter footer sha256 differs from pinned $fsha"; rm -f "$footer"; exit 1
  fi
  plan="$($PY plan "$RESOURCES_TSV" "$DOWNLOAD_DIR" "$quarter")"
  n=0
  while IFS=$'\t' read -r name start end len; do
    dest="$qdir/$name"
    if [ -f "$dest" ] && [ "$(wc -c < "$dest")" = "$len" ]; then continue; fi
    range_get "$url" "$start-$end" "$dest" "$len" "$etag" "$size"
    n=$((n + 1))
    if [ $((n % 100)) = 0 ]; then echo "[$(date -Is)] $quarter fetched_chunks=$n"; fi
  done <<< "$plan"
  if ! $PY check-quarter "$RESOURCES_TSV" "$DOWNLOAD_DIR" "$quarter"; then
    echo "ERROR: $quarter failed decode validation; removing its column chunks"
    find "$qdir" -name 'rg*.bin' -delete
    exit 1
  fi
  echo "$stamp" > "$mark"
  echo "[$(date -Is)] quarter=$quarter fetched_chunks=$n chunk_bytes=$cbytes"
done < "$RESOURCES_TSV"

echo "[$(date -Is)] download done dataset=$DATASET_ID quarters=$quarters pinned_range_bytes=$bytes"
