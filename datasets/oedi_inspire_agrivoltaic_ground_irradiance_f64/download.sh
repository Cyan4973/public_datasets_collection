#!/usr/bin/env bash
# Fetch the pinned zarr metadata, gid index chunks and 12 stride-selected
# ground_irradiance chunks of the NREL InSPIRE agrivoltaics irradiance store
# (configuration_01.zarr, v1.0) from the public OEDI S3 data lake.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="oedi_inspire_agrivoltaic_ground_irradiance_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-oedi-inspire-download/1.0"
EXPECTED_FILES=22
EXPECTED_BYTES=151703369

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Liveness: one-byte range GET on the first chunk.
first_url="$(awk -F'\t' '$1=="ground_irradiance_chunk"{print $7; exit}' "$RECIPE_DIR/sources.tsv")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$first_url"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'kind\tkey\tfilename\tsize_bytes\ts3_etag\tsha256\turl\n' > "$plan.tmp"

count=0
total=0
# Tab is IFS whitespace, so `IFS=$'\t' read` would collapse the empty sha256
# field of chunk rows; split on a non-whitespace separator instead.
while IFS= read -r line; do
  IFS=$'\x1f' read -r kind key filename size_bytes etag pinned_sha url <<< "${line//$'\t'/$'\x1f'}"
  [[ "$kind" != "kind" ]] || continue
  [[ "$url" == https://* ]] || { echo "bad sources row: $line" >&2; exit 1; }
  target="$DOWNLOAD_DIR/$filename"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size_bytes" ]]; then
    echo "cache_hit kind=$kind bytes=$size_bytes file=$filename"
  else
    echo "fetch kind=$kind bytes=$size_bytes file=$filename"
    curl --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize 20000000 \
      --user-agent "$UA" --output "$target.part" "$url"
    mv "$target.part" "$target"
  fi
  actual_size="$(stat -c %s "$target")"
  if [[ "$actual_size" != "$size_bytes" ]]; then
    echo "size mismatch file=$filename expected=$size_bytes actual=$actual_size" >&2
    rm -f "$target"
    exit 1
  fi
  if ! actual_sha="$(python3 -I "$RECIPE_DIR/scripts/s3_etag.py" "$target" "$etag")"; then
    rm -f "$target"
    exit 1
  fi
  if [[ -n "$pinned_sha" && "$actual_sha" != "$pinned_sha" ]]; then
    echo "sha256 mismatch file=$filename expected=$pinned_sha actual=$actual_sha" >&2
    rm -f "$target"
    exit 1
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$kind" "$key" "$filename" "$size_bytes" \
    "$etag" "$actual_sha" "$url" >> "$plan.tmp"
  count=$((count + 1))
  total=$((total + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count" >&2; exit 1; }
[[ "$total" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $total" >&2; exit 1; }

# Semantic check: zarr metadata must still describe the pinned layout and every
# chunk must carry a Blosc1/LZ4 header for a [40, 8760, 10] <f8 chunk.
python3 -I - "$DOWNLOAD_DIR" "$RECIPE_DIR/sources.tsv" <<'PY'
import json, struct, sys, os
d, sources = sys.argv[1], sys.argv[2]
za = json.load(open(os.path.join(d, "ground_irradiance.zarray")))
assert za["dtype"] == "<f8" and za["shape"] == [523385, 8760, 10], za
assert za["chunks"] == [40, 8760, 10] and za["order"] == "C" and za["filters"] is None, za
assert za["compressor"]["id"] == "blosc" and za["compressor"]["cname"] == "lz4" and za["compressor"]["shuffle"] == 1, za
gz = json.load(open(os.path.join(d, "gid.zarray")))
assert gz["dtype"] == "<i4" and gz["shape"] == [523385] and gz["chunks"] == [65424], gz
n = 0
for line in open(sources):
    f = line.rstrip("\n").split("\t")
    if f[0] != "ground_irradiance_chunk":
        continue
    with open(os.path.join(d, f[2]), "rb") as fh:
        hdr = fh.read(16)
    ver, verlz, flags, ts, nbytes, bs, cbytes = struct.unpack("<BBBBIII", hdr)
    assert ver == 2 and flags >> 5 == 1 and ts == 8, (f[2], hdr)
    assert nbytes == 40 * 8760 * 10 * 8 and cbytes == int(f[3]), (f[2], nbytes, cbytes)
    n += 1
assert n == 12, n
print("semantic_check ok chunks=%d" % n)
PY

mv "$plan.tmp" "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
