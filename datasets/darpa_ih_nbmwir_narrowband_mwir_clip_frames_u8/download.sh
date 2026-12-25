#!/usr/bin/env bash
# Fetch the 27 distinct NBMWIR (narrowband mid-wave infrared) step clips of the
# DARPA Invisible Headlights September 2020 campaign (IHTest_202009) from the
# public anonymous AWS Open Data bucket s3://ihdataset-01 (us-east-2): one ENVI
# .hdr + one headerless .raw (uint8 BSQ, 320x240, 99-100 frames) per step.
# Keys, sizes and single-part S3 ETags (= MD5 of the object) are pinned in
# scripts/selection.tsv (resolved by scripts/discover.sh). Rows with keep=0 are
# byte-identical upstream copies of another step and are not fetched.
# Every object is checked against its pinned size and MD5; each header must
# declare samples=320, lines=240, data type=1, interleave=BSQ, header offset=0,
# byte order 0 and bands == size/76800; each clip must be non-constant.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="darpa_ih_nbmwir_narrowband_mwir_clip_frames_u8"
BUCKET="https://ihdataset-01.s3.us-east-2.amazonaws.com"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
HDR_DIR="$DOWNLOAD_DIR/hdr"
RAW_DIR="$DOWNLOAD_DIR/raw"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SEL="$RECIPE_DIR/scripts/selection.tsv"
UA="openzl-public-datasets-darpa-ih/1.0"
mkdir -p "$HDR_DIR" "$RAW_DIR" "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

md5_of() { md5sum "$1" | cut -d' ' -f1; }

# Liveness: one-byte range GET on the first kept object.
first_key="$(awk -F'\t' 'NR > 1 && $12 == 1 { print $5; exit }' "$SEL")"
curl -fsSL -A "$UA" --retry 5 --retry-delay 3 --max-time 60 -r 0-0 -o /dev/null "$BUCKET/$first_key"
echo "liveness=ok kept_rows=$(awk -F'\t' 'NR > 1 && $12 == 1' "$SEL" | wc -l)"

n_fetch=0; n_cached=0
while IFS=$'\t' read -r path step pointing stem raw_key raw_size raw_md5 bands hdr_key hdr_size hdr_md5 keep dup; do
  [ "$path" = "path" ] && continue
  [ -n "$path" ] || continue
  if [ "$keep" != "1" ]; then
    echo "skip duplicate $stem (== $dup)"
    continue
  fi
  # Header (small): fetch whole, check size + MD5.
  hdr_out="$HDR_DIR/$stem.hdr"
  if [ ! -f "$hdr_out" ] || [ "$(stat -c %s "$hdr_out")" != "$hdr_size" ] || [ "$(md5_of "$hdr_out")" != "$hdr_md5" ]; then
    curl -fsS -A "$UA" --retry 10 --retry-delay 5 --connect-timeout 30 --max-time 120 \
      -o "$hdr_out.part" "$BUCKET/$hdr_key"
    if [ "$(stat -c %s "$hdr_out.part")" != "$hdr_size" ] || [ "$(md5_of "$hdr_out.part")" != "$hdr_md5" ]; then
      echo "FATAL: header $stem size/MD5 mismatch against pinned ETag" >&2
      rm -f "$hdr_out.part"
      exit 1
    fi
    mv "$hdr_out.part" "$hdr_out"
  fi
  # Raw clip (7.6 MB): resumable, stall-bounded; verified by size + MD5.
  raw_out="$RAW_DIR/$stem.raw"
  if [ -f "$raw_out" ] && [ "$(stat -c %s "$raw_out")" = "$raw_size" ] && [ "$(md5_of "$raw_out")" = "$raw_md5" ]; then
    n_cached=$((n_cached + 1))
    continue
  fi
  rm -f "$raw_out"
  attempt=0
  while :; do
    attempt=$((attempt + 1))
    curl -fsS -A "$UA" -C - --retry 10 --retry-delay 5 --connect-timeout 30 \
      --speed-limit 1024 --speed-time 120 -o "$raw_out.part" "$BUCKET/$raw_key" || true
    if [ -f "$raw_out.part" ] && [ "$(stat -c %s "$raw_out.part")" = "$raw_size" ]; then
      if [ "$(md5_of "$raw_out.part")" = "$raw_md5" ]; then
        mv "$raw_out.part" "$raw_out"
        break
      fi
      echo "WARN: MD5 mismatch for $stem; refetching from scratch" >&2
      rm -f "$raw_out.part"
    elif [ -f "$raw_out.part" ] && [ "$(stat -c %s "$raw_out.part")" -gt "$raw_size" ]; then
      rm -f "$raw_out.part"
    fi
    if [ "$attempt" -ge 6 ]; then
      echo "FATAL: $stem incomplete or corrupt after $attempt attempts" >&2
      exit 1
    fi
    echo "WARN: attempt $attempt for $stem failed; retrying" >&2
    sleep 5
  done
  n_fetch=$((n_fetch + 1))
  echo "fetched $stem bytes=$raw_size"
done < "$SEL"
echo "fetched=$n_fetch cached=$n_cached"

# Semantic validation: ENVI header fields against the pins and a non-constant
# uint8 payload. Bad files are moved aside (*.bad) so a re-run refetches them.
python3 -I - "$SEL" "$DOWNLOAD_DIR" <<'PY'
import sys
from pathlib import Path

sel = Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()
dl = Path(sys.argv[2])
head = sel[0].split("\t")
errors = []
total = 0
kept = 0
for ln in sel[1:]:
    if not ln.strip():
        continue
    r = dict(zip(head, ln.split("\t")))
    if r["keep"] != "1":
        continue
    kept += 1
    hp = dl / "hdr" / (r["stem"] + ".hdr")
    rp = dl / "raw" / (r["stem"] + ".raw")
    try:
        text = hp.read_text(encoding="ascii")
        if not text.startswith("ENVI"):
            raise ValueError("not an ENVI header")
        flat = text.replace("{\n", "{").replace("{\r\n", "{")
        kv = {}
        for line in flat.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                kv[k.strip().lower()] = v.strip().strip("{}").strip()
        want = {"samples": "320", "lines": "240", "data type": "1", "interleave": "bsq",
                "header offset": "0", "byte order": "0", "bands": r["bands"]}
        for k, v in want.items():
            got = kv.get(k, "").lower()
            if got != v:
                raise ValueError(f"header {k}={got!r}, want {v!r}")
        size = rp.stat().st_size
        if size != int(r["raw_size"]) or size != 76800 * int(r["bands"]):
            raise ValueError(f"raw size {size} != 76800*bands ({r['bands']}) / pinned {r['raw_size']}")
        raw = rp.read_bytes()
        if min(raw) == max(raw):
            raise ValueError("constant clip payload")
        total += size
    except Exception as e:  # noqa: BLE001
        errors.append(f"{r['stem']}: {e}")
        for p in (hp, rp):
            if p.exists():
                p.rename(str(p) + ".bad")
if errors:
    for e in errors:
        print("INVALID", e, file=sys.stderr)
    raise SystemExit(f"{len(errors)} invalid payloads (moved aside as *.bad); re-run download.sh")
print(f"semantic_check=ok clips={kept} raw_bytes={total}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
