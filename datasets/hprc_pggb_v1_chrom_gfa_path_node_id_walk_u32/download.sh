#!/usr/bin/env bash
# Fetch the five pinned HPRC year-1 PGGB per-chromosome graphs (chr19, chr20, chr21,
# chr22, chrY; GFA v1.0, gzip) from the CC0 AWS Open Data bucket s3://human-pangenomics,
# plus the PGGB build README and the AWS registry entry that states the license.
# Each object is pinned by key, size and multipart S3 ETag (scripts/files.tsv; 8 MiB
# parts). Downloads are resumable (curl -C -) and bounded by stall detection, not by a
# wall-clock limit. Every file is then checked against its multipart ETag and gzip magic,
# and streamed in full through the GFA contract parser (scripts/gfa_paths.py): sequential
# S ids, every P-line step '<id>[+-]' with id in [1, S count], reference paths present.
# The per-path step counts are written to downloads/<id>/paths.tsv (used by build.sh to
# fix the haplotype stride from stored order and step counts only).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hprc_pggb_v1_chrom_gfa_path_node_id_walk_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

BUCKET_URL="https://human-pangenomics.s3.us-west-2.amazonaws.com"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/hpgp-data.yaml"
README_KEY="pangenomes/freeze/freeze1/pggb/README"
FILE_LIST="$RECIPE_DIR/scripts/files.tsv"
EXPECTED_FILES=5
PART_SIZE=8388608   # 8 MiB multipart part size (HEAD ?partNumber=1 -> content-length 8388608)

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

# 2. Build provenance: the PGGB README next to the graphs (pinned size 1411, ETag 8cef3683...).
PGGB_README="$DOWNLOAD_DIR/pggb_README.txt"
curl -fsSL --retry 5 --retry-delay 5 --max-time 120 --max-filesize 100000 \
  -o "$PGGB_README.part" "$BUCKET_URL/$README_KEY"
mv "$PGGB_README.part" "$PGGB_README"
[[ "$(md5sum "$PGGB_README" | awk '{print $1}')" == "8cef36836f6e71d1d04d350c37801cab" ]] \
  || { echo "PGGB README changed upstream" >&2; exit 1; }
grep -q 'pggb wgg.88 build' "$PGGB_README" && grep -q -- '-s 100000 -n 90 -k 311' "$PGGB_README" \
  || { echo "PGGB README lacks the expected build parameters" >&2; exit 1; }
echo "pggb_readme=ok wgg.88 -p 98 -s 100000 -n 90 -k 311"

n_listed="$(tail -n +2 "$FILE_LIST" | grep -c .)"
[[ "$n_listed" == "$EXPECTED_FILES" ]] || { echo "files.tsv lists $n_listed files, expected $EXPECTED_FILES" >&2; exit 1; }

# 3. Per object: HEAD (size + ETag must match the pin), liveness, resumable fetch.
while IFS=$'\t' read -r chrom key size etag lm <&3; do
  [[ "$chrom" == "chrom" ]] && continue
  url="$BUCKET_URL/$key"
  target="$DOWNLOAD_DIR/$(basename "$key")"
  if [[ -f "$target" && "$(wc -c < "$target" | tr -d ' ')" == "$size" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    echo "[$(date -Is)] cache_hit $chrom"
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
  echo "[$(date -Is)] fetch $chrom $key bytes=$size"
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
done 3< "$FILE_LIST"

# 4. Integrity + semantic validation: multipart ETag, gzip magic, full GFA contract parse.
DOWNLOAD_DIR="$DOWNLOAD_DIR" SCRIPTS="$RECIPE_DIR/scripts" FILE_LIST="$FILE_LIST" PART_SIZE="$PART_SIZE" \
python3 -I -B - <<'PY'
import csv, hashlib, os, sys, time
sys.path.insert(0, os.environ["SCRIPTS"])
import gfa_paths as g

ddir = os.environ["DOWNLOAD_DIR"]
part_size = int(os.environ["PART_SIZE"])
pins = list(csv.DictReader(open(os.environ["FILE_LIST"], encoding="utf-8"), delimiter="\t"))
file_rows, path_rows = [], []
for p in pins:
    chrom = p["chrom"]
    path = os.path.join(ddir, os.path.basename(p["key"]))
    size = os.path.getsize(path)
    if size != int(p["size_bytes"]):
        raise SystemExit(f"{path}: size {size} != pinned {p['size_bytes']}")
    with open(path, "rb") as fh:
        if fh.read(3) != b"\x1f\x8b\x08":
            os.replace(path, path + ".bad_magic")
            raise SystemExit(f"{path}: not a gzip/deflate stream (moved aside)")
    sha = hashlib.sha256()
    part_md5s = []
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(part_size), b""):
            sha.update(chunk)
            part_md5s.append(hashlib.md5(chunk).digest())
    etag = hashlib.md5(b"".join(part_md5s)).hexdigest() + f"-{len(part_md5s)}"
    if etag != p["etag"]:
        os.replace(path, path + ".bad_etag")
        raise SystemExit(f"{path}: multipart ETag {etag} != pinned {p['etag']} (moved aside as .bad_etag)")

    t0 = time.time()
    per = []
    hap = [0]
    def on_path(i, name, steps):
        ids, n_rev = g.parse_steps(steps)
        is_ref = g.is_reference(name)
        per.append({"chrom": chrom, "p_ordinal": i, "name": name, "steps": len(ids), "reverse_steps": n_rev,
                    "min_id": min(ids), "max_id": max(ids), "is_reference": int(is_ref),
                    "hap_ordinal": "" if is_ref else hap[0]})
        if not is_ref:
            hap[0] += 1
    counts = g.scan(path, on_path)
    n_s = counts["S"]
    bad = [r["name"] for r in per if r["min_id"] < 1 or r["max_id"] > n_s]
    if bad:
        raise SystemExit(f"{chrom}: {len(bad)} paths reference node ids outside [1, {n_s}], e.g. {bad[:3]}")
    if counts["P"] < 50 or n_s < 100000:
        raise SystemExit(f"{chrom}: implausible graph (P={counts['P']}, S={n_s})")
    refs = [r["name"] for r in per if r["is_reference"]]
    if not any(n.startswith("grch38#") for n in refs):
        raise SystemExit(f"{chrom}: no grch38# reference path")
    if chrom != "chrY" and not any(n.startswith("chm13#") for n in refs):
        raise SystemExit(f"{chrom}: no chm13# reference path")
    steps_total = sum(r["steps"] for r in per)
    print(f"gfa_ok {chrom} S={n_s} L={counts['L']} P={counts['P']} refs={refs} steps={steps_total} "
          f"steps_ge1000={sum(r['steps'] for r in per if r['steps'] >= 1000)} max_id={max(r['max_id'] for r in per)} "
          f"etag=ok sha256={sha.hexdigest()[:16]} secs={time.time() - t0:.0f}")
    file_rows.append([chrom, p["key"], str(size), p["etag"], sha.hexdigest(), os.path.basename(path),
                      str(n_s), str(counts["L"]), str(counts["P"]), str(steps_total)])
    path_rows.extend(per)

def write_tsv(name, header, rows):
    out = os.path.join(ddir, name)
    with open(out + ".part", "w", encoding="utf-8") as fh:
        fh.write("\t".join(header) + "\n")
        for r in rows:
            fh.write("\t".join(str(x) for x in r) + "\n")
    os.replace(out + ".part", out)

write_tsv("inventory.tsv", ["chrom", "key", "size_bytes", "etag", "sha256", "local_file", "s_count", "l_count",
                            "p_count", "steps_total"], file_rows)
cols = ["chrom", "p_ordinal", "name", "steps", "reverse_steps", "min_id", "max_id", "is_reference", "hap_ordinal"]
write_tsv("paths.tsv", cols, [[r[c] for c in cols] for r in path_rows])
print(f"semantic_validation=ok files={len(file_rows)} paths={len(path_rows)}")
PY

total="$(du -cb "$DOWNLOAD_DIR"/*.gfa.gz | tail -1 | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID gfa_gz_bytes_total=$total"
