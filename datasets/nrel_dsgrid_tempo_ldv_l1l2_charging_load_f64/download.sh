#!/usr/bin/env bash
# Fetch, from the public AWS Open Data bucket nrel-pds-dsgrid (anonymous
# HTTPS), only what the recipe decodes for the 25 pinned state partitions of
# TEMPO v2022 full_dataset, scenario=reference, tempo_project_model_years=2024:
# each file's Parquet footer and its time_est / end_use /
# household_and_vehicle_type / county / value column chunks (HTTP range
# requests tied to the pinned ETag with If-Match; ~493.0 MB in total, about
# 99% of the files; transportation and weather_2012 are skipped), plus the
# bucket listing, the dataset README/metadata, the AWS Open Data registry
# entry (license) and the pinned dsgrid tempo_project README (documentation).
# Every payload is validated semantically.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="nrel_dsgrid_tempo_ldv_l1l2_charging_load_f64"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

BUCKET="https://nrel-pds-dsgrid.s3.amazonaws.com"
PREFIX="tempo/tempo-2022/v1.0.0/full_dataset/table.parquet/scenario=reference/tempo_project_model_years=2024/"
LISTING_URL="$BUCKET/?list-type=2&prefix=$PREFIX"
README_URL="$BUCKET/tempo/tempo-2022/v1.0.0/README.txt"
README_SHA256="c6a3eb27e10d0342d5a3e11f25426f2bc151e32c711b975d2beb02f1dc44de95"
META_URL="$BUCKET/tempo/tempo-2022/v1.0.0/full_dataset/metadata.json"
META_SHA256="ec6652b3c3c7637c0ee32a8c88e69903c0e30b277306d7722b129c0e3f022909"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/nrel-pds-dsgrid.yaml"
DOCS_COMMIT="647afc9975f37fb8552c2fbde6e00a509672f942"
DOCS_URL="https://raw.githubusercontent.com/dsgrid/dsgrid-project-StandardScenarios/$DOCS_COMMIT/tempo_project/README.md"
DOCS_SHA256="93d9682d8ef0d37926673be55120fd238b18c3d62981706f126ffde200d770ca"
UA="openzl-public-datasets-dsgrid-tempo/1.0"
STATES="$RECIPE_DIR/states.tsv"
PLAN="$RECIPE_DIR/chunks.tsv"
PY=(python3 -I -B "$RECIPE_DIR/scripts/tempo.py")

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

small_get() {  # url output max_bytes
  rm -f "$2.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --connect-timeout 30 --max-time 180 --max-filesize "$3" \
    --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

check_sha() {  # file sha256
  if ! printf '%s  %s\n' "$2" "$1" | sha256sum --check --status; then
    echo "FATAL: sha256 mismatch for $(basename "$1"); removing" >&2
    rm -f "$1"
    exit 1
  fi
}

# Range fetch [offset, offset+length) of $url into $out, resuming a partial
# .part by requesting only the missing tail. Each attempt must answer HTTP 206
# and carries If-Match with the pinned ETag (S3 answers 412 if the object was
# replaced); --max-filesize stops a server that ignores Range from streaming a
# whole file. Stall-based limits, no --max-time.
fetch_range() {  # url etag offset length out
  local url="$1" etag="$2" off="$3" len="$4" out="$5"
  if [[ -f "$out" && "$(stat -c %s "$out")" == "$len" ]]; then
    return 0
  fi
  rm -f "$out"
  local attempt=0 have seg code
  seg="$out.seg"
  while :; do
    have=0
    [[ -f "$out.part" ]] && have="$(stat -c %s "$out.part")"
    if (( have > len )); then rm -f "$out.part"; have=0; fi
    (( have == len )) && break
    attempt=$((attempt + 1))
    if (( attempt > 10 )); then
      echo "FATAL: giving up on $(basename "$out") at $have/$len bytes" >&2
      exit 1
    fi
    local a=$((off + have)) b=$((off + len - 1))
    rm -f "$seg"
    local rc=0
    code="$(curl --fail --location --silent --show-error \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --connect-timeout 30 \
      --max-filesize $((len - have + 4096)) \
      --header "If-Match: \"$etag\"" \
      --range "$a-$b" --user-agent "$UA" \
      --write-out '%{http_code}' --output "$seg" "$url" < /dev/null)" || rc=$?
    if [[ "$code" == "412" ]]; then
      echo "FATAL: $(basename "$out"): object ETag no longer $etag (HTTP 412)" >&2
      exit 1
    fi
    # A 206 body (complete, or cut short by a stall) is exactly the bytes from
    # offset $a onward, so it can be appended; anything else is discarded.
    if [[ "$code" == "206" && -f "$seg" ]]; then
      cat "$seg" >> "$out.part"
    else
      echo "HTTP ${code:-none} (curl exit $rc) for $(basename "$out") range $a-$b; discarding segment"
    fi
    (( rc == 0 )) || echo "curl exit=$rc for $(basename "$out") at $(stat -c %s "$out.part" 2>/dev/null || echo 0)/$len bytes; resuming"
    rm -f "$seg"
  done
  mv "$out.part" "$out"
}

# 1. License evidence: AWS Open Data registry entry for nrel-pds-dsgrid (live,
#    validated by field: CC BY 4.0 and the TEMPO resource ARN).
registry="$DOWNLOAD_DIR/open-data-registry_nrel-pds-dsgrid.yaml"
small_get "$REGISTRY_URL" "$registry" 200000
grep -q '^License: Creative Commons Attribution 4.0' "$registry" \
  || { echo "FATAL: registry entry lacks the CC BY 4.0 license line" >&2; exit 1; }
grep -q 'arn:aws:s3:::nrel-pds-dsgrid/tempo/' "$registry" \
  || { echo "FATAL: registry entry lacks the TEMPO resource ARN" >&2; exit 1; }
grep -q 'data.openei.org/submissions/5958' "$registry" \
  || { echo "FATAL: registry entry lacks the OEDI 5958 TEMPO submission" >&2; exit 1; }
echo "registry_ok $(grep '^License:' "$registry")"

# 2. Documentation: dsgrid tempo_project README at a pinned commit (units MWh,
#    representative-week time dimension mapped to 8,784 EST hours).
docs="$DOWNLOAD_DIR/tempo_project_README_$DOCS_COMMIT.md"
small_get "$DOCS_URL" "$docs" 1000000
check_sha "$docs" "$DOCS_SHA256"
echo "docs_ok sha256=$DOCS_SHA256"

# 3. Bucket README and full_dataset metadata (hash-pinned).
small_get "$README_URL" "$DOWNLOAD_DIR/README.txt" 100000
check_sha "$DOWNLOAD_DIR/README.txt" "$README_SHA256"
small_get "$META_URL" "$DOWNLOAD_DIR/full_dataset_metadata.json" 100000
check_sha "$DOWNLOAD_DIR/full_dataset_metadata.json" "$META_SHA256"
echo "bucket_docs_ok"

# 4. Listing of the reference/2024 partition: every pinned state object must
#    be present with the pinned key, size and ETag, and be the only file of
#    its state partition.
listing="$DOWNLOAD_DIR/listing_reference_2024.xml"
small_get "$LISTING_URL" "$listing" 2000000
"${PY[@]}" check-listing --listing "$listing" --states "$STATES" < /dev/null

# Earlier recipe revisions fetched only the time_est dictionary page; those
# files are not used any more.
rm -f "$DOWNLOAD_DIR"/*.time_est_dict.page

# 5. Per state: footer (sha256-pinned, layout compared with chunks.tsv), then
#    the planned chunks, each fully decoded and checked.
n=0
while IFS=$'\t' read -r st key size etag fbytes fsha nrows nnull; do
  [[ "$st" == "state" || -z "$st" ]] && continue
  url="$BUCKET/$key"
  footer="$DOWNLOAD_DIR/$st.footer.bin"
  fetch_range "$url" "$etag" $((size - fbytes)) "$fbytes" "$footer"
  check_sha "$footer" "$fsha"
  "${PY[@]}" check-footer --state "$st" --footer "$footer" --states "$STATES" --plan "$PLAN" < /dev/null
  while IFS=$'\t' read -r pst col off len unc nval codec name; do
    [[ "$pst" == "$st" ]] || continue
    out="$DOWNLOAD_DIR/$name"
    fetch_range "$url" "$etag" "$off" "$len" "$out"
    if ! "${PY[@]}" check-chunk --state "$st" --column "$col" --file "$out" --plan "$PLAN" < /dev/null; then
      echo "FATAL: $name failed semantic validation; removing" >&2
      rm -f "$out"
      exit 1
    fi
    n=$((n + 1))
  done < "$PLAN"
done < "$STATES"

echo "[$(date -Is)] download done dataset=$DATASET_ID chunks=$n bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
