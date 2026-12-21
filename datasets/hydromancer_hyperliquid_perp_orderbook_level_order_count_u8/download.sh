#!/usr/bin/env bash
# Download the pinned inputs of hydromancer_hyperliquid_perp_orderbook_level_order_count_u8:
#   * license evidence: the dataset card README.md at the pinned HF revision
#     (front matter 'license: cc-by-4.0' + 'Licence and citation' section),
#     sha256-pinned, statements and orderbook column documentation checked
#   * the HF tree listing of orderbooks_perps/ at the pinned revision, checked
#     against every pinned size / xet hash / LFS sha256
#   * for each of the 14 pinned day files in resources.tsv
#     (orderbooks_perps/orderbooks_perps_<date>.parquet):
#       - the parquet footer (HTTP range: last footer_len+8 bytes), checked
#         against the pinned SHA-256 and the trailing PAR1 magic; its schema
#         must match (coin/dex BYTE_ARRAY, time INT64 TIMESTAMP_MICROS,
#         bids/asks.list.element.n INT32 UINT_32 at max rep 1 / max def 4)
#       - only the coin, dex, time, bids.list.element.n and asks.list.element.n
#         column chunks of every row group (HTTP ranges derived from the footer
#         by scripts/hlob.py plan, a local parse); ~58.6 MB in total out of
#         ~0.92 GB of source files, which are never fetched whole
#     HF resolve URLs 302-redirect to the xet CDN (curl -L); each final 206
#     response must carry the pinned xet hash as ETag and the pinned object size
#     (x-linked-size) in Content-Range, so a rewritten upstream object is
#     rejected. Each day is then fully decoded and the market-day rules applied
#     (scripts/hlob.py check-date) before it is marked complete.
# Network I/O is curl only; Python only parses local files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hydromancer_hyperliquid_perp_orderbook_level_order_count_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES_TSV="$RECIPE_DIR/resources.tsv"
REPO="Hydromancer/hyperliquid-reservoir"
REV="62c3c9408a9bcac3de26227aa2d14018480ea4d8"
BASE="https://huggingface.co/datasets/$REPO/resolve/$REV"
TREE_URL="https://huggingface.co/api/datasets/$REPO/tree/$REV/orderbooks_perps"
README_SHA256="cc12d8bbfee18f61e7dbb2cf662f1bc3b06b300a8abc859c0e673a98cb517df9"
UA="openzl-public-datasets-hydromancer/1.0"
PY="python3 -I -B $RECIPE_DIR/scripts/hlob.py"

mkdir -p "$DOWNLOAD_DIR/meta" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID rev=$REV"

python3 -I -B "$RECIPE_DIR/scripts/selftest_hlobpq.py"

# ---- license evidence + tree listing ----------------------------------------------
fetch_small() {  # url dest
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 2000000 --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}
README="$DOWNLOAD_DIR/meta/README.md"
TREE="$DOWNLOAD_DIR/meta/tree_orderbooks_perps.json"
fetch_small "$BASE/README.md" "$README"
fetch_small "$TREE_URL" "$TREE"
if [ "$(sha256sum "$README" | cut -d' ' -f1)" != "$README_SHA256" ]; then
  echo "ERROR: README.md at revision $REV differs from the pinned sha256"; exit 1
fi
python3 -I - "$README" "$TREE" "$RESOURCES_TSV" <<'PY'
import json, sys
readme = open(sys.argv[1], encoding="utf-8").read()
front = readme.split("---", 2)[1]
if "license: cc-by-4.0" not in front:
    raise SystemExit("README front matter no longer declares license: cc-by-4.0")
flat = " ".join(readme.split())
for need in (
    "This data is licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).",
    "as long as you credit Hydromancer and link to https://hydromancer.xyz.",
    "Top 20 levels each side, every minute, for 484 perp markets on 10 venues.",
    "Top 20 price levels each side. Each level has `px` (price), `sz` (total size) and `n` (number of orders)",
):
    if need not in flat:
        raise SystemExit(f"README no longer contains {need!r}")
tree = {e["path"]: e for e in json.load(open(sys.argv[2], encoding="utf-8")) if e.get("type") == "file"}
if len(tree) != 365:
    raise SystemExit(f"tree listing has {len(tree)} files, expected 365")
n = 0
for line in open(sys.argv[3], encoding="utf-8"):
    if not line.strip() or line.startswith("#"):
        continue
    date, path, size, xet, lfs = line.split("\t")[:5]
    e = tree.get(path)
    if e is None:
        raise SystemExit(f"tree listing lacks {path}")
    if e["size"] != int(size) or e.get("xetHash") != xet or e["lfs"]["oid"] != lfs:
        raise SystemExit(f"tree listing pin mismatch for {path}")
    n += 1
if n != 14:
    raise SystemExit(f"resources.tsv pins {n} days, expected 14")
print(f"license_validation=ok license=CC-BY-4.0 tree_pins_ok={n} tree_files={len(tree)}")
PY

# ---- ranged GET with xet-hash ETag / object-size pinning ---------------------------
range_get() {  # url range dest expected_len etag object_size
  local url="$1" rng="$2" dest="$3" len="$4" etag="$5" osize="$6" hdr="$3.hdr"
  rm -f "$dest.part" "$hdr"
  curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize $((len + 65536)) \
    --range "$rng" --user-agent "$UA" --dump-header "$hdr" --output "$dest.part" "$url"
  local got_etag got_total got_len
  got_etag="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="etag:"{print $2}' | tail -n 1 | tr -d '"')"
  got_total="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:"{print $3}' | tail -n 1 | sed 's#.*/##')"
  got_len="$(wc -c < "$dest.part")"
  rm -f "$hdr"
  if [ "$got_etag" != "$etag" ]; then
    echo "ERROR: $url ETag '$got_etag' != pinned xet hash '$etag'"; rm -f "$dest.part"; return 1
  fi
  if [ "$got_total" != "$osize" ]; then
    echo "ERROR: $url object size '$got_total' != pinned '$osize'"; rm -f "$dest.part"; return 1
  fi
  if [ "$got_len" != "$len" ]; then
    echo "ERROR: $url range $rng returned $got_len bytes, expected $len"; rm -f "$dest.part"; return 1
  fi
  mv "$dest.part" "$dest"
}

# ---- per-day footer + column chunks ------------------------------------------------
days=0
bytes=0
while IFS=$'\t' read -r date path size xet lfs flen fsha nrows nrg cbytes; do
  case "$date" in ''|'#'*) continue ;; esac
  days=$((days + 1))
  bytes=$((bytes + cbytes + flen + 8))
  ddir="$DOWNLOAD_DIR/$date"
  mark="$ddir/.complete"
  stamp="$REV $path $xet $fsha $cbytes"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -rf "$ddir"; fi
  if [ -f "$mark" ] && [ "$(cat "$mark")" = "$stamp" ]; then
    echo "cache_hit $date"
    continue
  fi
  rm -f "$mark"
  mkdir -p "$ddir"
  url="$BASE/$path"
  footer="$ddir/footer.bin"
  if [ ! -f "$footer" ] || [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
    range_get "$url" "$((size - flen - 8))-$((size - 1))" "$footer" "$((flen + 8))" "$xet" "$size"
  fi
  if [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
    echo "ERROR: $date footer sha256 differs from pinned $fsha"; rm -f "$footer"; exit 1
  fi
  if [ "$(tail -c 4 "$footer")" != "PAR1" ]; then
    echo "ERROR: $date footer lacks the trailing PAR1 magic"; rm -f "$footer"; exit 1
  fi
  plan="$($PY plan --resources "$RESOURCES_TSV" --downloads "$DOWNLOAD_DIR" --date "$date")"
  n=0
  while IFS=$'\t' read -r name start end len; do
    dest="$ddir/$name"
    if [ -f "$dest" ] && [ "$(wc -c < "$dest")" = "$len" ]; then continue; fi
    range_get "$url" "$start-$end" "$dest" "$len" "$xet" "$size"
    n=$((n + 1))
  done <<< "$plan"
  if ! $PY check-date --resources "$RESOURCES_TSV" --downloads "$DOWNLOAD_DIR" --date "$date"; then
    echo "ERROR: $date failed decode validation; removing its column chunks"
    find "$ddir" -name 'rg*.bin' -delete
    exit 1
  fi
  echo "$stamp" > "$mark"
  echo "[$(date -Is)] date=$date fetched_chunks=$n chunk_bytes=$cbytes rows=$nrows row_groups=$nrg"
done < "$RESOURCES_TSV"

echo "[$(date -Is)] download done dataset=$DATASET_ID days=$days pinned_range_bytes=$bytes"
