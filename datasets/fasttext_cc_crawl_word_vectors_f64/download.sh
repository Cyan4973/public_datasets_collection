#!/usr/bin/env bash
# Fetch a bounded leading byte range of each fastText cc.<lang>.300.vec.gz (157-language
# Common Crawl + Wikipedia word vectors), enough to decode the header plus the 2,000 most
# frequent word rows. Every ranged response must carry the pinned S3 ETag and total size.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fasttext_cc_crawl_word_vectors_f64"
BASE_URL="https://dl.fbaipublicfiles.com/fasttext/vectors-crawl"
PAGE_URL="https://fasttext.cc/docs/en/crawl-vectors.html"
LANGS_TSV="$RECIPE_DIR/scripts/languages.tsv"
PARSER="$RECIPE_DIR/scripts/fasttext_vec.py"
ROWS=2000
FIRST_RANGE=2097152      # 2 MiB; probes needed 1.31-1.43 MB of gzip for 2,000 rows
STEP_RANGE=1048576       # extend by 1 MiB when a language needs more
MAX_RANGE=6291456        # hard ceiling per language
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-fasttext-cc/1.0"

mkdir -p "$DL_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. License / scope page: confirm the CC BY-SA 3.0 sentence and that every pinned language is still linked.
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120 \
  --user-agent "$UA" --output "$DL_DIR/crawl-vectors.html.part" "$PAGE_URL"
mv "$DL_DIR/crawl-vectors.html.part" "$DL_DIR/crawl-vectors.html"
python3 -I - "$DL_DIR/crawl-vectors.html" "$LANGS_TSV" <<'PY'
import re, sys
html = open(sys.argv[1], encoding="utf-8", errors="replace").read()
if "Creative Commons Attribution-Share-Alike License 3.0" not in html:
    raise SystemExit("FATAL: license sentence (CC BY-SA 3.0) not found on crawl-vectors page")
linked = set(re.findall(r"vectors-crawl/cc\.([A-Za-z_-]+)\.300\.vec\.gz", html))
pinned = [l.split("\t")[0] for l in open(sys.argv[2], encoding="utf-8") if l.strip() and not l.startswith("#")]
missing = sorted(set(pinned) - linked)
extra = sorted(linked - set(pinned))
print(f"page_languages={len(linked)} pinned={len(pinned)} missing_from_page={missing} extra_on_page={extra}")
if missing:
    raise SystemExit("FATAL: pinned languages no longer linked from the crawl-vectors page")
print("license_ok=CC-BY-SA-3.0")
PY

# 2. Ranged prefixes.
fetch_range() {  # url start end outfile_append expected_total expected_etag
  local url="$1" start="$2" end="$3" out="$4" total="$5" etag="$6"
  local hdr="$out.hdr" chunk="$out.chunk"
  rm -f "$hdr" "$chunk"
  local code
  code="$(curl --silent --show-error --location --retry 8 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
    --range "$start-$end" --dump-header "$hdr" --output "$chunk" \
    --write-out '%{http_code}' "$url" || true)"
  if [ "$code" != "206" ]; then
    echo "ERROR http_code=$code url=$url range=$start-$end"
    rm -f "$hdr" "$chunk"
    return 1
  fi
  local cr got_etag
  cr="$(tr -d '\r' < "$hdr" | awk 'BEGIN{IGNORECASE=1} /^content-range:/{v=$2" "$3} END{print v}')"
  got_etag="$(tr -d '\r"' < "$hdr" | awk 'BEGIN{IGNORECASE=1} /^etag:/{v=$2} END{print v}')"
  if [ "$cr" != "bytes $start-$end/$total" ]; then
    echo "ERROR content-range '$cr' != 'bytes $start-$end/$total' url=$url"
    return 1
  fi
  if [ "$got_etag" != "$etag" ]; then
    echo "ERROR etag '$got_etag' != pinned '$etag' url=$url"
    return 1
  fi
  local n
  n="$(wc -c < "$chunk" | tr -d ' ')"
  if [ "$n" != "$((end - start + 1))" ]; then
    echo "ERROR short chunk $n bytes url=$url"
    return 1
  fi
  cat "$chunk" >> "$out"
  rm -f "$hdr" "$chunk"
}

failed=()
while IFS=$'\t' read -r lang length etag last_modified slice_sha; do
  case "$lang" in ''|\#*) continue ;; esac
  url="$BASE_URL/cc.$lang.300.vec.gz"
  prefix="$DL_DIR/cc.$lang.300.vec.gz.prefix"
  rec="$DL_DIR/cc.$lang.check.json"
  if [ -s "$prefix" ] && [ -s "$rec" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if python3 -I "$PARSER" check-prefix --prefix "$prefix" --lang "$lang" --rows "$ROWS" \
         --expect-slice-sha256 "$slice_sha" > "$rec.tmp"; then
      mv "$rec.tmp" "$rec"
      echo "cache_hit lang=$lang bytes=$(wc -c < "$prefix" | tr -d ' ')"
      continue
    fi
    rm -f "$rec.tmp"
  fi
  rm -f "$prefix" "$rec" "$prefix.part"
  : > "$prefix.part"
  have=0
  want=$FIRST_RANGE
  status="fetch"
  while :; do
    if ! fetch_range "$url" "$have" "$((want - 1))" "$prefix.part" "$length" "$etag"; then
      status="fetch_failed"; break
    fi
    have=$want
    set +e
    python3 -I "$PARSER" check-prefix --prefix "$prefix.part" --lang "$lang" --rows "$ROWS" \
      --expect-slice-sha256 "$slice_sha" > "$rec.tmp"
    rc=$?
    set -e
    if [ "$rc" = 0 ]; then status="ok"; break; fi
    if [ "$rc" != 2 ]; then status="invalid"; cat "$rec.tmp"; break; fi
    if [ "$want" -ge "$MAX_RANGE" ]; then status="incomplete_at_max"; cat "$rec.tmp"; break; fi
    echo "extend lang=$lang have=$have"
    want=$((want + STEP_RANGE))
  done
  if [ "$status" = ok ]; then
    mv "$prefix.part" "$prefix"
    mv "$rec.tmp" "$rec"
    echo "ok lang=$lang prefix_bytes=$have $(cat "$rec")"
  else
    rm -f "$prefix.part" "$rec.tmp"
    echo "FAILED lang=$lang status=$status url=$url"
    failed+=("$lang:$status")
  fi
done < "$LANGS_TSV"

if [ "${#failed[@]}" -gt 0 ]; then
  echo "FATAL: ${#failed[@]} language(s) failed: ${failed[*]}"
  exit 1
fi

# 3. Consolidated prefix record, in languages.tsv order.
: > "$DL_DIR/prefix_manifest.jsonl.part"
while IFS=$'\t' read -r lang _rest; do
  case "$lang" in ''|\#*) continue ;; esac
  cat "$DL_DIR/cc.$lang.check.json" >> "$DL_DIR/prefix_manifest.jsonl.part"
done < "$LANGS_TSV"
mv "$DL_DIR/prefix_manifest.jsonl.part" "$DL_DIR/prefix_manifest.jsonl"
total_bytes="$(cat "$DL_DIR"/cc.*.300.vec.gz.prefix | wc -c | tr -d ' ')"
echo "prefixes=$(wc -l < "$DL_DIR/prefix_manifest.jsonl" | tr -d ' ') prefix_bytes_total=$total_bytes"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
