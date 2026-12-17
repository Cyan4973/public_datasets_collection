#!/usr/bin/env bash
# Fetch only the tracker-hit z column chunk (plus event_id and the footer) of two pinned
# ColliderML Release 1 ttbar_pu200_tracker_hits parquet shards with HTTP range requests,
# instead of the 708 MB files. See README.md.
#
# Validation:
#  * dataset API: not gated, not private, cardData license cc-by-4.0
#  * README.md at the pinned revision: sha256 pin and "license: cc-by-4.0"
#  * per shard, HEAD of the pinned resolve URL: x-repo-commit, x-linked-size and
#    x-linked-etag (LFS sha256) must equal the pinned values (the signed CDN redirect
#    target is never stored; every request goes through the resolve URL with -L)
#  * the 64 KiB tail: exact byte count, footer sha256 pin, schema, rows, z value count;
#    the column byte ranges are taken from the parsed footer, not hard-coded
#  * each range is fetched in fixed 8 MiB pieces (HTTP 206 and exact length required,
#    retried; completed pieces survive re-runs), then concatenated and page-walked: the
#    pages must tile the chunk exactly and their value counts must equal the footer's
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cern_colliderml_r1_ttbar_pu200_tracker_hit_z_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REPO="CERN/ColliderML-Release-1"
REV="a3b0f0777c7d0944aa124f4788975483c30f4b2c"
README_SHA256="6dd159c3fbc289c228d670368fe7c91ea0f5277087c163764fa52720d8bb3929"
BASE="https://huggingface.co/datasets/$REPO/resolve/$REV"
PIECE=$((8 * 1024 * 1024))
TAIL_BYTES=65536
UA="openzl-public-datasets-colliderml/1.0"
PY="$RECIPE_DIR/scripts/colliderml_z.py"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID rev=$REV"

# ------------------------------------------------------------- metadata ----
api="$DOWNLOAD_DIR/api_dataset.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
  --max-filesize 5000000 --user-agent "$UA" --output "$api.part" \
  "https://huggingface.co/api/datasets/$REPO?expand%5B%5D=gated&expand%5B%5D=private&expand%5B%5D=sha&expand%5B%5D=cardData"
mv "$api.part" "$api"
python3 -I - "$api" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
if d.get("gated") not in (False, None) or d.get("private"):
    raise SystemExit(f"dataset is gated or private: gated={d.get('gated')!r} private={d.get('private')!r}")
lic = (d.get("cardData") or {}).get("license")
if str(lic).lower() != "cc-by-4.0":
    raise SystemExit(f"cardData license changed: {lic!r}")
print(f"api_validation=ok gated={d.get('gated')} private={d.get('private')} license={lic} main_sha={d.get('sha')}")
PY

readme="$DOWNLOAD_DIR/README.md"
if [ ! -f "$readme" ] || [ "$(sha256sum "$readme" | cut -d' ' -f1)" != "$README_SHA256" ]; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
    --max-filesize 1000000 --user-agent "$UA" --output "$readme.part" "$BASE/README.md"
  mv "$readme.part" "$readme"
fi
if [ "$(sha256sum "$readme" | cut -d' ' -f1)" != "$README_SHA256" ]; then
  echo "ERROR: README.md at $REV differs from the pinned sha256 $README_SHA256" >&2
  exit 1
fi
grep -q '^license: cc-by-4.0' "$readme" || { echo "ERROR: dataset card lost 'license: cc-by-4.0'" >&2; exit 1; }
grep -q '10.57967/hf/7269' "$readme" || { echo "ERROR: dataset card lost the DOI 10.57967/hf/7269" >&2; exit 1; }
echo "readme_validation=ok sha256=$README_SHA256"

# ---------------------------------------------------------------- helpers --
fetch_range() {  # url first last dest : one HTTP 206 range, exact length, retried
  local url="$1" first="$2" last="$3" dest="$4"
  local want=$((last - first + 1)) attempt code got
  for attempt in 1 2 3 4 5 6; do
    rm -f "$dest.part"
    # --max-filesize also applies to the ~1 KB 302 redirect body, hence the 1 MiB slack;
    # it still aborts if the CDN ignored the range and started sending the whole 708 MB file
    code="$(curl --fail --location --silent --show-error \
      --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
      --max-filesize $((want + 1048576)) --range "$first-$last" --user-agent "$UA" \
      --write-out '%{http_code}' --output "$dest.part" "$url" || true)"
    got=0
    [ -f "$dest.part" ] && got="$(wc -c < "$dest.part")"
    if [ "$code" = "206" ] && [ "$got" -eq "$want" ]; then
      mv "$dest.part" "$dest"
      return 0
    fi
    echo "range $first-$last attempt $attempt: http=$code bytes=$got want=$want; retrying" >&2
    sleep $((attempt * 5))
  done
  rm -f "$dest.part"
  echo "ERROR: range $first-$last of $url failed" >&2
  return 1
}

fetch_chunk() {  # url start length dest : fixed 8 MiB pieces, resumable across runs
  local url="$1" start="$2" length="$3" dest="$4"
  local pdir="$dest.pieces" off=0 i=0 first last want
  mkdir -p "$pdir"
  while [ "$off" -lt "$length" ]; do
    first=$((start + off))
    last=$((start + off + PIECE - 1))
    [ "$last" -ge $((start + length)) ] && last=$((start + length - 1))
    want=$((last - first + 1))
    p="$pdir/$(printf 'p%05d' "$i").bin"
    if [ ! -f "$p" ] || [ "$(wc -c < "$p")" -ne "$want" ]; then
      fetch_range "$url" "$first" "$last" "$p"
    fi
    off=$((off + want))
    i=$((i + 1))
  done
  cat "$pdir"/p*.bin > "$dest.part"
  if [ "$(wc -c < "$dest.part")" -ne "$length" ]; then
    rm -f "$dest.part"
    echo "ERROR: assembled $dest has the wrong length" >&2
    return 1
  fi
  mv "$dest.part" "$dest"
  rm -rf "$pdir"
}

# ----------------------------------------------------------------- shards --
total=0
while IFS=$'\t' read -r config file size lfs xet fsha flen rows zvals zsha; do
  case "$config" in ''|'#'*) continue ;; esac
  url="$BASE/data/$config/$file"
  sdir="$DOWNLOAD_DIR/$config/${file%.parquet}"
  mkdir -p "$sdir"
  echo "[$(date -Is)] shard $config/$file"

  # pinned revision / size / LFS sha256 of the whole file, from the resolve redirect headers
  hdr="$(curl --silent --show-error --head --max-time 60 --retry 5 --retry-delay 3 --retry-all-errors \
    --user-agent "$UA" "$url" | tr -d '\r')"
  h_commit="$(grep -i '^x-repo-commit:' <<<"$hdr" | tail -1 | awk '{print $2}')"
  h_size="$(grep -i '^x-linked-size:' <<<"$hdr" | tail -1 | awk '{print $2}')"
  h_etag="$(grep -i '^x-linked-etag:' <<<"$hdr" | tail -1 | awk '{print $2}' | tr -d '"')"
  if [ "$h_commit" != "$REV" ] || [ "$h_size" != "$size" ] || [ "$h_etag" != "$lfs" ]; then
    echo "ERROR: $config/$file HEAD commit=$h_commit size=$h_size etag=$h_etag; pinned $REV $size $lfs" >&2
    exit 1
  fi
  echo "head_validation=ok commit=$h_commit size=$h_size lfs_sha256=$h_etag"

  tail_f="$sdir/tail.bin"
  if ! { [ -f "$tail_f" ] && python3 -I -B "$PY" footer --recipe-dir "$RECIPE_DIR" --config "$config" \
           --file "$file" --tail "$tail_f" > /dev/null 2>&1; }; then
    fetch_range "$url" $((size - TAIL_BYTES)) $((size - 1)) "$tail_f"
  fi
  ranges="$(python3 -I -B "$PY" footer --recipe-dir "$RECIPE_DIR" --config "$config" --file "$file" --tail "$tail_f")"
  echo "footer_validation=ok rows=$rows z_values=$zvals"
  total=$((total + TAIL_BYTES))

  while IFS=$'\t' read -r column start length; do
    name="${column%%.*}"
    dest="$sdir/$name.chunk"
    total=$((total + length))
    if [ -f "$dest" ] && [ "$(wc -c < "$dest")" -eq "$length" ] && \
       python3 -I -B "$PY" check-chunk --recipe-dir "$RECIPE_DIR" --config "$config" --file "$file" \
         --tail "$tail_f" --column "$column" --chunk "$dest" > /dev/null 2>&1; then
      echo "cache_hit $config/$file $column ($length bytes)"
      continue
    fi
    rm -f "$dest"
    echo "[$(date -Is)] fetching $column bytes $start..$((start + length - 1)) ($length bytes)"
    fetch_chunk "$url" "$start" "$length" "$dest"
    if ! python3 -I -B "$PY" check-chunk --recipe-dir "$RECIPE_DIR" --config "$config" --file "$file" \
         --tail "$tail_f" --column "$column" --chunk "$dest"; then
      rm -f "$dest"
      echo "ERROR: $config/$file $column failed validation; removed" >&2
      exit 1
    fi
    if [ "$name" = "z" ]; then
      actual="$(sha256sum "$dest" | cut -d' ' -f1)"
      if [ -n "${zsha:-}" ] && [ "$actual" != "$zsha" ]; then
        rm -f "$dest"
        echo "ERROR: $config/$file z chunk sha256 $actual != pinned $zsha" >&2
        exit 1
      fi
      echo "z_chunk_sha256=$actual"
    fi
  done <<<"$ranges"
done < "$RECIPE_DIR/shards.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID range_bytes=$total"
