#!/usr/bin/env bash
# Fetch the 30 HPRC Bionano Saphyr DLE-1 de novo consensus-map files
# (<sample>_Saphyr_DLE1_<job>.cmap, CMAP 0.2) from the CC0 AWS Open Data bucket
# s3://human-pangenomics, plus the AWS registry entry that states the license.
# Each object is pinned by key, size and multipart S3 ETag (scripts/cmaps.tsv,
# resolved by discover.sh). Downloads are resumable (curl -C -) and bounded by
# stall detection, not by a wall-clock limit. Each file is then checked against
# its multipart ETag (64 MiB parts) and parsed in full for the CMAP contract.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hprc_bionano_saphyr_dle1_cmap_label_position_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

BUCKET_URL="https://human-pangenomics.s3.amazonaws.com"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/hpgp-data.yaml"
CMAP_LIST="$RECIPE_DIR/scripts/cmaps.tsv"
EXPECTED_FILES=30
PART_SIZE=67108864   # 64 MiB multipart upload part size (x-amz-mp-parts-count / HEAD ?partNumber=1)

# 1. License evidence: the AWS Open Data registry entry for the bucket.
REGISTRY_YAML="$DOWNLOAD_DIR/hpgp-data.yaml"
curl -fsSL --retry 5 --retry-delay 5 --max-time 120 --max-filesize 1000000 \
  -o "$REGISTRY_YAML.part" "$REGISTRY_URL"
mv "$REGISTRY_YAML.part" "$REGISTRY_YAML"
grep -q '^License: "\[Creative Commons CC0 1.0 Universal\]' "$REGISTRY_YAML" \
  || { echo "registry entry no longer states CC0 1.0" >&2; exit 1; }
grep -q 'arn:aws:s3:::human-pangenomics' "$REGISTRY_YAML" \
  || { echo "registry entry no longer covers arn:aws:s3:::human-pangenomics" >&2; exit 1; }
echo "license_check=ok CC0-1.0 bucket=human-pangenomics"

n_listed="$(tail -n +2 "$CMAP_LIST" | grep -c .)"
[[ "$n_listed" == "$EXPECTED_FILES" ]] || { echo "cmaps.tsv lists $n_listed files, expected $EXPECTED_FILES" >&2; exit 1; }

# 2. Per object: HEAD (size + ETag must match the pin), liveness, resumable fetch.
while IFS=$'\t' read -r ordinal sample key size etag lm <&3; do
  [[ "$ordinal" == "ordinal" ]] && continue
  url="$BUCKET_URL/$key"
  target="$DOWNLOAD_DIR/${ordinal}_$(basename "$key")"
  if [[ -f "$target" && "$(wc -c < "$target" | tr -d ' ')" == "$size" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    echo "[$(date -Is)] cache_hit $ordinal $sample"
    continue
  fi
  head_out="$(curl -sSIL --retry 5 --retry-delay 5 --max-time 120 "$url" | tr -d '\r')"
  got_size="$(printf '%s\n' "$head_out" | grep -i '^content-length:' | tail -1 | awk '{print $2}')"
  got_etag="$(printf '%s\n' "$head_out" | grep -i '^etag:' | tail -1 | awk '{print $2}' | tr -d '"')"
  if [[ "$got_size" != "$size" || "$got_etag" != "$etag" ]]; then
    echo "object changed upstream: $key size=$got_size (pinned $size) etag=$got_etag (pinned $etag)" >&2
    exit 1
  fi
  code="$(curl -sSL -r 0-0 -o /dev/null -w '%{http_code}' --max-time 60 "$url" || true)"
  [[ "$code" == "206" ]] || { echo "liveness check failed for $key: HTTP $code" >&2; exit 1; }
  echo "[$(date -Is)] fetch $ordinal $sample $key bytes=$size"
  part="$target.part"
  attempt=0
  while :; do
    attempt=$((attempt + 1))
    set +e
    curl -fL -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
      --connect-timeout 60 -sS -o "$part" "$url"
    rc=$?
    set -e
    have=0; [[ -f "$part" ]] && have="$(wc -c < "$part" | tr -d ' ')"
    if (( have == size )); then break; fi
    if (( have > size )); then echo "partial file larger than object ($have > $size); removing" >&2; rm -f "$part"; fi
    if (( attempt >= 20 )); then echo "giving up on $key after $attempt attempts (rc=$rc, have=$have)" >&2; exit 1; fi
    echo "retry $attempt for $key (rc=$rc, have=$have of $size)"
    sleep 10
  done
  mv "$part" "$target"
done 3< "$CMAP_LIST"

# 3. Integrity + semantic validation: multipart ETag (MD5 of 64 MiB part MD5s),
#    then a full parse of every file against the CMAP 0.2 / Solve 3.5 contract.
DOWNLOAD_DIR="$DOWNLOAD_DIR" SCRIPTS="$RECIPE_DIR/scripts" CMAP_LIST="$CMAP_LIST" PART_SIZE="$PART_SIZE" \
python3 -I -B - <<'PY'
import csv, hashlib, os, sys
sys.path.insert(0, os.environ["SCRIPTS"])
import cmap

ddir = os.environ["DOWNLOAD_DIR"]
part_size = int(os.environ["PART_SIZE"])
pins = list(csv.DictReader(open(os.environ["CMAP_LIST"], encoding="utf-8"), delimiter="\t"))
out_rows = []
for p in pins:
    path = os.path.join(ddir, f"{p['ordinal']}_{os.path.basename(p['key'])}")
    size = os.path.getsize(path)
    if size != int(p["size_bytes"]):
        raise SystemExit(f"{path}: size {size} != pinned {p['size_bytes']}")
    sha = hashlib.sha256()
    part_md5s = []
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(part_size)
            if not chunk:
                break
            sha.update(chunk)
            part_md5s.append(hashlib.md5(chunk).digest())
    etag = hashlib.md5(b"".join(part_md5s)).hexdigest() + f"-{len(part_md5s)}"
    if etag != p["etag"]:
        os.replace(path, path + ".bad_etag")
        raise SystemExit(f"{path}: multipart ETag {etag} != pinned {p['etag']} (moved aside as .bad_etag)")
    it = cmap.iter_maps(path)
    info, _ = next(it)
    n_maps = n_labels = big = 0
    for _, m in it:
        n_maps += 1
        n_labels += m["num_sites"]
        big += m["num_sites"] >= 1000
    print(f"cmap_ok {p['ordinal']} {p['sample']} maps={n_maps} labels={n_labels} maps_ge_1000={big} "
          f"host={info['hostname']} etag=ok sha256={sha.hexdigest()[:16]}")
    out_rows.append([p["ordinal"], p["sample"], p["key"], str(size), p["etag"], sha.hexdigest(),
                     os.path.basename(path), str(n_maps), str(n_labels)])
inv = os.path.join(ddir, "inventory.tsv")
with open(inv + ".part", "w", encoding="utf-8") as fh:
    fh.write("ordinal\tsample\tkey\tsize_bytes\tetag\tsha256\tlocal_file\tn_maps\tn_labels\n")
    for r in out_rows:
        fh.write("\t".join(r) + "\n")
os.replace(inv + ".part", inv)
print(f"semantic_validation=ok files={len(out_rows)}")
PY

total="$(du -cb "$DOWNLOAD_DIR"/*.cmap | tail -1 | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID cmap_bytes_total=$total"
