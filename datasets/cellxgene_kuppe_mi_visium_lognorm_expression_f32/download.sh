#!/usr/bin/env bash
# Range-fetch only the HDF5 metadata, the X/data chunks and the X/indptr chunks
# of the 27 pinned Kuppe et al. 2022 Visium h5ad files (CZ CELLxGENE Discover),
# plus one complete control file for a whole-file cross-check, and the
# CELLxGENE Data Submission Policy page (CC-BY 4.0 evidence).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cellxgene_kuppe_mi_visium_lognorm_expression_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
LICENSE_URL="https://cellxgene.cziscience.com/docs/032__Contribute%20and%20Publish%20Data"
API_URL="https://api.cellxgene.cziscience.com/curation/v1/collections/8191c283-0816-424b-9b61-c3e1d6258a77"
USER_AGENT="openzl-public-datasets-cellxgene-kuppe/1.0"
CONTROL_SECTION="RZ_P11_ACH0019"
MAX_META_ROUNDS=60
PARALLEL=6

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/control" "$DOWNLOAD_DIR/blocks" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 "$RECIPE_DIR/scripts/kuppe.py")
FETCH_RANGE="$RECIPE_DIR/scripts/fetch_range.sh"
die() { echo "ERROR: $*" >&2; exit 1; }

python3 "$RECIPE_DIR/scripts/selftest.py"

# 1. License evidence: CELLxGENE Discover "Contribute and Publish Data" docs,
#    whose Data Submission Policy states published data are CC-BY 4.0.
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
  --max-time 300 --max-filesize 5000000 --user-agent "$USER_AGENT" \
  --output "$DOWNLOAD_DIR/license/cellxgene_contribute_and_publish_data.html.part" "$LICENSE_URL" < /dev/null
mv "$DOWNLOAD_DIR/license/cellxgene_contribute_and_publish_data.html.part" \
   "$DOWNLOAD_DIR/license/cellxgene_contribute_and_publish_data.html"
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license/cellxgene_contribute_and_publish_data.html"

# 2. Current curation-API record of the collection: every pinned dataset
#    version must still be listed with the pinned size (provenance snapshot).
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
  --max-time 300 --max-filesize 20000000 --user-agent "$USER_AGENT" \
  --output "$DOWNLOAD_DIR/collection.json.part" "$API_URL" < /dev/null
mv "$DOWNLOAD_DIR/collection.json.part" "$DOWNLOAD_DIR/collection.json"
python3 - "$DOWNLOAD_DIR/collection.json" "$RECIPE_DIR/sources.tsv" <<'PY'
import csv, json, sys
coll = json.load(open(sys.argv[1], encoding="utf-8"))
listed = {d["dataset_version_id"]: d for d in coll["datasets"]}
rows = list(csv.DictReader(open(sys.argv[2], encoding="utf-8"), delimiter="\t"))
for r in rows:
    d = listed.get(r["dataset_version_id"])
    if d is None:
        sys.exit(f"pinned dataset version {r['dataset_version_id']} ({r['section']}) no longer listed")
    sizes = [a["filesize"] for a in d["assets"] if a["filetype"] == "H5AD"]
    if sizes != [int(r["filesize"])] or d.get("x_approximate_distribution") != "NORMAL":
        sys.exit(f"{r['section']}: curation API size/distribution changed")
print(f"curation API ok: {len(rows)} pinned dataset versions listed")
PY

# 3. Liveness: one-byte range GET of the first pinned file.
first_url="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f5)"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$first_url" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $first_url returned HTTP $code"

# 4. Each round, every section reports the 256 KiB blocks its HDF5 parser
#    needs next (metadata one block at a time; once the chunk B-trees are
#    read, all X/data and X/indptr chunk blocks at once).
complete=0
for round in $(seq 1 "$MAX_META_ROUNDS"); do
  set +e
  "${TOOL[@]}" meta-plan --downloads "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"
  status=$?
  set -e
  if [ "$status" = 0 ]; then
    complete=1
    break
  fi
  [ "$status" = 3 ] || exit "$status"
  echo "round=$round blocks=$(wc -l < "$DOWNLOAD_DIR/block_requests.tsv")"
  tr '\t' '\n' < "$DOWNLOAD_DIR/block_requests.tsv" \
    | xargs -d '\n' -n 6 -P "$PARALLEL" bash "$FETCH_RANGE"
done
[ "$complete" = 1 ] || die "HDF5 structures did not resolve within $MAX_META_ROUNDS rounds"

# 5. Control: the complete file of one pinned section (resumable).
control_line="$(awk -F'\t' -v s="$CONTROL_SECTION" '$1 == s' "$RECIPE_DIR/sources.tsv")"
[ -n "$control_line" ] || die "control section missing from sources.tsv"
control_vid="$(echo "$control_line" | cut -f4)"
control_url="$(echo "$control_line" | cut -f5)"
control_size="$(echo "$control_line" | cut -f6)"
control_etag="$(echo "$control_line" | awk -F'\t' '{print $NF}')"
control_out="$DOWNLOAD_DIR/control/$control_vid.h5ad"
if [ ! -f "$control_out" ] || [ "$(stat -c %s "$control_out")" != "$control_size" ]; then
  part="$control_out.part"
  if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$control_size" ]; then
  curl --fail --silent --show-error --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
    --user-agent "$USER_AGENT" --dump-header "$control_out.hdr" \
    --output "$part" "$control_url" < /dev/null
  etag_seen="$(tr -d '\r"' < "$control_out.hdr" | awk 'tolower($1)=="etag:"{v=$2} END{print v}')"
  rm -f "$control_out.hdr"
  [ "$etag_seen" = "$control_etag" ] || { rm -f "$part"; die "control ETag '$etag_seen' != pinned '$control_etag'"; }
  fi
  [ "$(stat -c %s "$part")" = "$control_size" ] || { rm -f "$part"; die "control file size mismatch"; }
  [ "$(head -c 8 "$part" | od -An -tx1 | tr -d ' \n')" = "894844460d0a1a0a" ] || { rm -f "$part"; die "control file lacks the HDF5 signature"; }
  mv "$part" "$control_out"
fi

# 6. Semantic validation: csr_matrix encoding, <f4 X/data, indptr framing,
#    uns distribution/schema/title, positive non-integral log-normalized
#    values, and the control section's block decode byte-identical to its
#    whole-file decode.
"${TOOL[@]}" inventory --downloads "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
