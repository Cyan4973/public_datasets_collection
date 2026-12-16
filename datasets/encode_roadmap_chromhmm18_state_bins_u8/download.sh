#!/usr/bin/env bash
# Download the 40 pinned Roadmap Epigenomics 18-state ChromHMM bigBed files
# (hg19) from the ENCODE portal.  Each file is checked against its live ENCODE
# file JSON (assembly, format, output type, md5sum, file_size), downloaded via
# the portal's @@download href (curl -L follows a short-lived signed redirect
# to the public encode-public S3 object; the redirect is never cached), then
# md5-verified and fully decoded by scripts/bigbed.py before being accepted.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="encode_roadmap_chromhmm18_state_bins_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BB="$RECIPE_DIR/scripts/bigbed.py"
EXPECTED_FILES=40
PORTAL="https://www.encodeproject.org"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

mkdir -p "$DOWNLOAD_DIR/meta" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$BB" selftest

# ---------------------------------------------------------------- license --
POLICY="$DOWNLOAD_DIR/meta/citing-encode.json"
curl --globoff -fsS --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
  -A "$UA" -H 'Accept: application/json' -o "$POLICY.part" "$PORTAL/help/citing-encode/?format=json"
mv "$POLICY.part" "$POLICY"
grep -q 'External data users may freely download, analyze and publish results based on any ENCODE data without restrictions' "$POLICY" || {
  echo "FATAL: ENCODE data-use policy sentence not found in $POLICY" >&2
  exit 1
}
echo "license ok: ENCODE Data Use Policy for External Users sentence present"

# ------------------------------------------------------------------ files --
check_meta() {  # check_meta JSON ANNOTATION EPIGENOME ACCESSION SIZE MD5
  python3 -I - "$@" <<'PY'
import json, sys
path, ann, eid, acc, size, md5 = sys.argv[1:]
d = json.load(open(path))
want = {
    "accession": acc, "assembly": "hg19", "file_format": "bigBed", "file_type": "bigBed bed9",
    "output_type": "semi-automated genome annotation", "annotation_type": "chromatin state",
    "md5sum": md5, "file_size": int(size), "dataset": f"/annotations/{ann}/",
    "href": f"/files/{acc}/@@download/{acc}.bigBed",
    "aliases": [f"roadmap-epigenomics:{eid}_18_core_K27ac_dense.bb"],
}
bad = {k: d.get(k) for k, v in want.items() if d.get(k) != v}
if bad:
    sys.exit(f"FATAL: ENCODE file JSON for {acc} disagrees with sources.tsv: {bad}")
if d.get("status") not in ("released", "archived"):
    sys.exit(f"FATAL: {acc} status {d.get('status')!r}")
print(f"meta ok {acc} status={d.get('status')} size={size} md5={md5}")
PY
}

n_files=0
total_bytes=0
while IFS=$'\t' read -r ann eid acc size md5 label; do
  [[ "$ann" != "annotation" ]] || continue
  [[ "$ann" =~ ^ENCSR[0-9A-Z]{6}$ && "$eid" =~ ^E[0-9]{3}$ && "$acc" =~ ^ENCFF[0-9A-Z]{6}$ ]] \
    || { echo "FATAL: bad sources.tsv row: $ann $eid $acc" >&2; exit 1; }
  [[ "$size" =~ ^[0-9]+$ && "$md5" =~ ^[0-9a-f]{32}$ ]] || { echo "FATAL: bad size/md5 for $acc" >&2; exit 1; }
  out="$DOWNLOAD_DIR/$acc.bigBed"
  echo "file $acc epigenome=$eid annotation=$ann label='$label' size=$size"

  meta="$DOWNLOAD_DIR/meta/$acc.json"
  curl --globoff -fsS --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
    -A "$UA" -H 'Accept: application/json' -o "$meta.part" "$PORTAL/files/$acc/?format=json&frame=object"
  mv "$meta.part" "$meta"
  check_meta "$meta" "$ann" "$eid" "$acc" "$size" "$md5"

  if [[ -s "$out" && "$(stat -c %s "$out")" == "$size" ]] && [[ "$(md5sum "$out" | cut -d' ' -f1)" == "$md5" ]]; then
    echo "cache_hit $acc"
  else
    rm -f "$out"
    ok=0
    for attempt in 1 2 3 4 5; do
      if [[ -f "$out.part" && "$(stat -c %s "$out.part")" -gt "$size" ]]; then rm -f "$out.part"; fi
      curl --globoff -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --max-filesize $((size + 1024)) -A "$UA" -o "$out.part" \
        "$PORTAL/files/$acc/@@download/$acc.bigBed" || true
      if [[ -f "$out.part" && "$(stat -c %s "$out.part")" == "$size" ]]; then
        if [[ "$(md5sum "$out.part" | cut -d' ' -f1)" == "$md5" ]]; then ok=1; break; fi
        echo "md5 mismatch on attempt $attempt for $acc; restarting" >&2
        rm -f "$out.part"
      fi
      echo "retry attempt=$attempt file=$acc" >&2
      sleep $((attempt * 10))
    done
    [[ "$ok" == 1 ]] || { echo "FATAL: could not download $acc" >&2; exit 1; }
    python3 -I "$BB" check "$out.part"
    mv "$out.part" "$out"
    echo "fetched $acc bytes=$size md5=$md5"
  fi
  n_files=$((n_files + 1))
  total_bytes=$((total_bytes + size))
done < "$RECIPE_DIR/sources.tsv"

[[ "$n_files" == "$EXPECTED_FILES" ]] || { echo "FATAL: expected $EXPECTED_FILES files, got $n_files" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n_files bytes=$total_bytes"
