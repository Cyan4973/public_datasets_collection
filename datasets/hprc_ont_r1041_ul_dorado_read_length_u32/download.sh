#!/usr/bin/env bash
# Fetch 22 pinned per-flowcell dorado sequencing summaries (*_summary.txt.gz)
# and their *_summary_stats.txt sidecars from the UCSC HPRC Year-3 R10.4.1
# ultra-long ONT submission on the AWS Open Data bucket s3://human-pangenomics
# (CC0-1.0). Also fetch the AWS registry entry that states the license.
# A HEAD request checks each object's size and S3 ETag. Each summary is
# fetched whole with resumable curl, then its S3 multipart ETag is
# re-derived and checked. Its gzip stream is fully inflated (CRC32/ISIZE) and
# must start with the exact 12-column dorado summary header.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hprc_ont_r1041_ul_dorado_read_length_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

BUCKET_URL="https://human-pangenomics.s3.us-west-2.amazonaws.com"
SUBMISSION="submissions/9C2CC113-CBD3-47C7-B741-37550879BA49--UCSC_HPRC_NANOPORE_YEAR3_R10"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/hpgp-data.yaml"
LIST="$RECIPE_DIR/scripts/summaries.tsv"
EXPECTED_FILES=22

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

n_listed="$(tail -n +2 "$LIST" | grep -c .)"
[[ "$n_listed" == "$EXPECTED_FILES" ]] || { echo "summaries.tsv lists $n_listed files, expected $EXPECTED_FILES" >&2; exit 1; }

check_head() {
  # check_head URL SIZE ETAG: the object must still have the pinned size and ETag.
  local url="$1" size="$2" etag="$3" head_out got_size got_etag
  head_out="$(curl -sSIL --retry 5 --retry-delay 5 --max-time 120 "$url" | tr -d '\r')"
  got_size="$(printf '%s\n' "$head_out" | grep -i '^content-length:' | tail -1 | awk '{print $2}')"
  got_etag="$(printf '%s\n' "$head_out" | grep -i '^etag:' | tail -1 | awk '{print $2}' | tr -d '"')"
  if [[ "$got_size" != "$size" || "$got_etag" != "$etag" ]]; then
    echo "object changed upstream: $url size=$got_size (pinned $size) etag=$got_etag (pinned $etag)" >&2
    return 1
  fi
}

fetch_whole() {
  # fetch_whole URL TARGET SIZE: resumable transfer into TARGET.part, renamed when complete.
  local url="$1" target="$2" size="$3" part="$2.part" attempt=0 have code
  code="$(curl -sSL -r 0-0 -o /dev/null -w '%{http_code}' --max-time 60 "$url" || true)"
  [[ "$code" == "206" ]] || { echo "liveness check failed for $url: HTTP $code" >&2; return 1; }
  while :; do
    have=0
    [[ -f "$part" ]] && have="$(wc -c < "$part" | tr -d ' ')"
    if (( have == size )); then break; fi
    if (( have > size )); then echo "partial larger than object ($have > $size); restarting" >&2; rm -f "$part"; continue; fi
    attempt=$((attempt + 1))
    if (( attempt > 20 )); then echo "giving up on $url after $((attempt - 1)) attempts at $have bytes" >&2; return 1; fi
    curl -fL -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
      --connect-timeout 60 -sS -o "$part" "$url" || { echo "curl rc=$? at attempt $attempt; resuming" >&2; sleep 5; }
  done
  mv "$part" "$target"
}

# 2. Per flowcell: pin (HEAD), fetch whole summary + stats sidecar.
while IFS=$'\t' read -r ordinal individual run key size etag skey ssize setag <&3; do
  [[ "$ordinal" == "ordinal" ]] && continue
  url="$BUCKET_URL/$SUBMISSION/$key"
  surl="$BUCKET_URL/$SUBMISSION/$skey"
  target="$DOWNLOAD_DIR/${ordinal}_${individual}_summary.txt.gz"
  starget="$DOWNLOAD_DIR/${ordinal}_${individual}_summary_stats.txt"
  check_head "$url" "$size" "$etag"
  check_head "$surl" "$ssize" "$setag"
  if [[ -f "$target" && "$(wc -c < "$target" | tr -d ' ')" == "$size" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    echo "[$(date -Is)] cache_hit $ordinal $individual summary"
  else
    echo "[$(date -Is)] fetch $ordinal $individual summary bytes=$size"
    fetch_whole "$url" "$target" "$size"
  fi
  if [[ -f "$starget" && "$(wc -c < "$starget" | tr -d ' ')" == "$ssize" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    echo "[$(date -Is)] cache_hit $ordinal $individual stats"
  else
    curl -fsSL --retry 5 --retry-delay 5 --max-time 120 --max-filesize 100000 -o "$starget.part" "$surl"
    mv "$starget.part" "$starget"
  fi
done 3< "$LIST"

# 3. Semantic validation: size, S3 ETag (plain MD5 or multipart MD5-of-MD5s),
#    full gzip inflate with CRC/ISIZE checks, exact header, 12 fields on the
#    first rows, stats sidecar header. Writes download_inventory.tsv.
DOWNLOAD_DIR="$DOWNLOAD_DIR" LIST="$LIST" EXPECTED_FILES="$EXPECTED_FILES" python3 -I -B - <<'PY'
import csv, gzip, hashlib, os, sys
ddir = os.environ["DOWNLOAD_DIR"]
rows = list(csv.DictReader(open(os.environ["LIST"], encoding="utf-8"), delimiter="\t"))
if len(rows) != int(os.environ["EXPECTED_FILES"]):
    raise SystemExit(f"list has {len(rows)} rows")
HEADER = b"filename\tread_id\trun_id\tchannel\tmux\tstart_time\tduration\ttemplate_start\ttemplate_duration\tsequence_length_template\tmean_qscore_template\tbarcode"
STATS_HEADER = "Sample\tread_N50\tGb\tcoverage"
MiB = 1 << 20

def etag_matches(path, etag):
    """Plain MD5 for single-part uploads; MD5 of part MD5s + '-N' for multipart."""
    if "-" not in etag:
        h = hashlib.md5()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(8 * MiB), b""):
                h.update(chunk)
        return h.hexdigest() == etag, "md5"
    want, nparts = etag.split("-")
    nparts = int(nparts)
    size = os.path.getsize(path)
    for part in (64 * MiB, 8 * MiB, 16 * MiB, 32 * MiB, 128 * MiB, 256 * MiB):
        if -(-size // part) != nparts:
            continue
        digests = b""
        with open(path, "rb") as f:
            while True:
                block = f.read(part)
                if not block:
                    break
                digests += hashlib.md5(block).digest()
        if hashlib.md5(digests).hexdigest() == want:
            return True, f"multipart_{part // MiB}MiB"
    return False, "no part size reproduces the ETag"

out = [("ordinal", "individual", "summary_file", "size_bytes", "etag", "etag_check", "sha256", "data_rows", "stats_file")]
for r in rows:
    path = os.path.join(ddir, f"{r['ordinal']}_{r['individual']}_summary.txt.gz")
    spath = os.path.join(ddir, f"{r['ordinal']}_{r['individual']}_summary_stats.txt")
    size = os.path.getsize(path)
    if size != int(r["size_bytes"]):
        raise SystemExit(f"{path}: size {size} != pinned {r['size_bytes']}")
    with open(path, "rb") as f:
        if f.read(3) != b"\x1f\x8b\x08":
            raise SystemExit(f"{path}: not a gzip (deflate) stream")
    ok, how = etag_matches(path, r["etag"])
    if not ok:
        raise SystemExit(f"{path}: ETag {r['etag']} not reproduced ({how})")
    sha = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8 * MiB), b""):
            sha.update(chunk)
    n = 0
    with gzip.open(path, "rb") as g:  # CRC32 and ISIZE are checked at end of stream
        first = g.readline().rstrip(b"\n")
        if first != HEADER:
            raise SystemExit(f"{path}: header mismatch: {first[:200]!r}")
        for line in g:
            n += 1
            if n <= 1000 and line.rstrip(b"\n").count(b"\t") != 11:
                raise SystemExit(f"{path}: row {n} does not have 12 fields")
    if n < 100000:
        raise SystemExit(f"{path}: only {n} data rows")
    stext = open(spath, encoding="utf-8").read().splitlines()
    if len(stext) != 2 or not stext[0].startswith(STATS_HEADER) or r["run"].split("_dorado")[0] not in stext[1]:
        raise SystemExit(f"{spath}: unexpected stats sidecar: {stext[:2]!r}")
    print(f"summary_ok {r['ordinal']} {r['individual']} rows={n} etag={how} sha256={sha.hexdigest()[:16]}")
    out.append((r["ordinal"], r["individual"], os.path.basename(path), str(size), r["etag"], how, sha.hexdigest(), str(n), os.path.basename(spath)))
with open(os.path.join(ddir, "download_inventory.tsv.part"), "w", encoding="utf-8") as f:
    for row in out:
        f.write("\t".join(row) + "\n")
os.replace(os.path.join(ddir, "download_inventory.tsv.part"), os.path.join(ddir, "download_inventory.tsv"))
print(f"semantic_validation=ok files={len(rows)}")
PY

total="$(du -cb "$DOWNLOAD_DIR"/*_summary.txt.gz | tail -1 | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID summary_bytes_total=$total"
