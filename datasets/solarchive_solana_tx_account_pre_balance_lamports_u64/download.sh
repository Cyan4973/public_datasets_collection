#!/usr/bin/env bash
# Download the pinned inputs of solarchive_solana_tx_account_pre_balance_lamports_u64
# from the Hugging Face dataset solarchive/solarchive at commit $COMMIT:
#   * license / provenance evidence: README.md (front matter `license: cc-by-4.0`,
#     License section with the attribution "Data from SolArchive.org") and
#     schemas/transactions.json
#   * for each pinned UTC day (files.tsv): txs/<day>/index.json, which must list
#     exactly the pinned part files (names, sizes, sha256), so each sample is a
#     complete day
#   * for each part file: the Parquet footer (HTTP range: last footer_len+8
#     bytes), checked against the pinned SHA-256
#   * only the balance_changes.list.element.before column chunk of every row
#     group (offsets pinned in chunks.tsv and cross-checked against the footer;
#     94 chunks, <= 3.5 MB each, 291 MB total). The 0.03-0.53 GB part files are
#     never fetched whole.
#   Every range response must carry the pinned CDN ETag and object size
#   (Content-Range) and the exact requested length. Each day is then fully
#   decoded and validated (scripts/soltx.py check-day) before it is marked
#   complete. Re-runs keep completed chunks (a chunk is the resume unit).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="solarchive_solana_tx_account_pre_balance_lamports_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
FILES_TSV="$RECIPE_DIR/files.tsv"
CHUNKS_TSV="$RECIPE_DIR/chunks.tsv"
COMMIT="6588cad2832e62be03972ac80d69c6af11d631c8"
BASE="https://huggingface.co/datasets/solarchive/solarchive/resolve/$COMMIT"
UA="openzl-public-datasets-solarchive/1.0"
PY="python3 -I -B $RECIPE_DIR/scripts/soltx.py"
TSVARGS="--files $FILES_TSV --chunks $CHUNKS_TSV --downloads $DOWNLOAD_DIR"

mkdir -p "$DOWNLOAD_DIR/meta" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

python3 -I -B "$RECIPE_DIR/scripts/selftest_solpq.py"

# ---- small metadata / license evidence -----------------------------------------
fetch_small() {  # url dest
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 2000000 --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}
fetch_small "$BASE/README.md" "$DOWNLOAD_DIR/meta/README.md"
fetch_small "$BASE/schemas/transactions.json" "$DOWNLOAD_DIR/meta/transactions.schema.json"
python3 -I - "$DOWNLOAD_DIR/meta/README.md" "$DOWNLOAD_DIR/meta/transactions.schema.json" <<'PY'
import json, sys
readme = open(sys.argv[1], encoding="utf-8").read()
front = readme.split("---")[1] if readme.startswith("---") else ""
if "license: cc-by-4.0" not in front:
    raise SystemExit("README front matter no longer declares license: cc-by-4.0")
for need in (
    "**CC BY 4.0 (Creative Commons Attribution 4.0 International)**",
    "This dataset is licensed under CC BY 4.0.",
    'Attribution required: "Data from SolArchive.org"',
    "sourced from Google BigQuery's public Solana dataset",
):
    if need not in readme:
        raise SystemExit(f"README no longer contains {need!r}")
schema = json.load(open(sys.argv[2], encoding="utf-8"))
bc = schema["properties"]["balance_changes"]["items"]["properties"]["before"]
if "Balance before transaction (in lamports)" not in bc.get("description", ""):
    raise SystemExit("schema description of balance_changes.before changed")
print("license_validation=ok license=CC-BY-4.0 attribution='Data from SolArchive.org'")
PY

# ---- ranged GET with ETag / object-size pinning ----------------------------------
range_get() {  # url start end dest etag object_size
  local url="$1" start="$2" end="$3" dest="$4" etag="$5" osize="$6" hdr="$4.hdr"
  local len=$((end - start + 1)) attempt got_etag got_total got_len
  for attempt in 1 2 3; do
    rm -f "$dest.part" "$hdr"
    if curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize $((len + 1)) \
        --range "$start-$end" --user-agent "$UA" --dump-header "$hdr" --output "$dest.part" "$url"; then
      got_etag="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="etag:"{print $2}' | tail -n 1 | tr -d '"')"
      got_total="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:"{print $3}' | tail -n 1 | sed 's#.*/##')"
      got_len="$(wc -c < "$dest.part")"
      rm -f "$hdr"
      if [ "$got_etag" != "$etag" ]; then
        echo "ERROR: $url ETag '$got_etag' != pinned '$etag'"; rm -f "$dest.part"; return 1
      fi
      if [ "$got_total" != "$osize" ]; then
        echo "ERROR: $url object size '$got_total' != pinned '$osize'"; rm -f "$dest.part"; return 1
      fi
      if [ "$got_len" = "$len" ]; then
        mv "$dest.part" "$dest"
        return 0
      fi
      echo "WARN: $url range $start-$end returned $got_len bytes, expected $len (attempt $attempt)"
    else
      echo "WARN: curl failed for $url range $start-$end (attempt $attempt)"
    fi
    sleep $((attempt * 10))
  done
  rm -f "$dest.part" "$hdr"
  echo "ERROR: $url range $start-$end failed after retries"
  return 1
}

# ---- per day: partition index, footers, column chunks, decode check --------------
days="$(awk -F'\t' '!/^#/ && NF {print $1}' "$FILES_TSV" | uniq)"
ndays=0
for day in $days; do
  ndays=$((ndays + 1))
  ddir="$DOWNLOAD_DIR/$day"
  mkdir -p "$ddir"
  mark="$ddir/.complete"
  stamp="$COMMIT $(awk -F'\t' -v d="$day" '$1==d {printf "%s:%s ", $2, $7}' "$FILES_TSV")"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -rf "$ddir"; mkdir -p "$ddir"; fi
  if [ -f "$mark" ] && [ "$(cat "$mark")" = "$stamp" ]; then
    echo "cache_hit $day"
    continue
  fi
  rm -f "$mark"
  fetch_small "$BASE/txs/$day/index.json" "$DOWNLOAD_DIR/meta/$day.index.json"
  python3 -I - "$DOWNLOAD_DIR/meta/$day.index.json" "$FILES_TSV" "$day" <<'PY'
import json, sys
idx = json.load(open(sys.argv[1]))
day = sys.argv[3]
got = sorted((f["name"], int(f["size_bytes"]), f["sha256"]) for f in idx["files"])
want = []
for line in open(sys.argv[2]):
    f = line.rstrip("\n").split("\t")
    if line.startswith("#") or len(f) < 4 or f[0] != day:
        continue
    want.append((f[1] + ".parquet", int(f[2]), f[3]))
if idx.get("partition") != day or got != sorted(want) or idx.get("file_count") != len(want):
    raise SystemExit(f"{day}: partition index {got} != pinned complete file list {sorted(want)}")
print(f"partition_index_ok {day} files={len(want)}")
PY
  while IFS=$'\t' read -r fday stem size sha etag flen fsha nrows nrg slots cbytes; do
    [ "$fday" = "$day" ] || continue
    url="$BASE/txs/$day/$stem.parquet"
    footer="$ddir/$stem.footer.bin"
    if [ ! -f "$footer" ] || [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
      range_get "$url" "$((size - flen - 8))" "$((size - 1))" "$footer" "$etag" "$size"
    fi
    if [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
      echo "ERROR: $day/$stem footer sha256 differs from pinned $fsha"; rm -f "$footer"; exit 1
    fi
  done < <(awk -F'\t' '!/^#/ && NF' "$FILES_TSV")
  n=0
  while IFS=$'\t' read -r stem dest start end len; do
    if [ -f "$dest" ] && [ "$(wc -c < "$dest")" = "$len" ]; then continue; fi
    read -r size etag < <(awk -F'\t' -v d="$day" -v s="$stem" '$1==d && $2==s {print $3, $5}' "$FILES_TSV")
    range_get "$BASE/txs/$day/$stem.parquet" "$start" "$end" "$dest" "$etag" "$size"
    n=$((n + 1))
  done < <($PY plan $TSVARGS --day "$day")
  if ! $PY check-day $TSVARGS --day "$day"; then
    echo "ERROR: $day failed decode validation; removing its column chunks"
    find "$ddir" -name '*.rg*.bin' -delete
    exit 1
  fi
  echo "$stamp" > "$mark"
  echo "[$(date -Is)] day=$day fetched_chunks=$n"
done

total="$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID days=$ndays download_dir_bytes=$total"
