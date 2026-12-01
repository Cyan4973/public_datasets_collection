#!/usr/bin/env bash
# Fetch, for each of the 169 pinned IHTest_202104 BBSWIR collects listed in
# scripts/selection.tsv, the small ENVI .hdr and exactly ONE frame (the
# mid-sequence BSQ band k = bands//2) of the .raw via an HTTP byte-range GET
# on the public anonymous S3 bucket ihdataset-01 (us-east-2).
# Every response is checked against the pinned S3 ETag and object size; the
# header must declare 1280x1024, data type 12 (uint16), BSQ, byte order 0,
# header offset 0 and the pinned band count.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="darpa_ih_bbswir_ingaas_frames_u16"
BUCKET="https://ihdataset-01.s3.us-east-2.amazonaws.com"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
HDR_DIR="$DOWNLOAD_DIR/hdr"
FRAME_DIR="$DOWNLOAD_DIR/frames"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-darpa-ih/1.0"
FRAME_BYTES=2621440
mkdir -p "$HDR_DIR" "$FRAME_DIR" "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Liveness: one-byte range GET on the first pinned object.
plan="$(python3 -I - "$RECIPE_DIR/scripts" <<'PY'
import sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import ih_lib as L
for r in L.load_selection(__import__("pathlib").Path(sys.argv[1])):
    start = r["frame_index"] * L.FRAME_BYTES
    print(r["raw_key"], start, start + L.FRAME_BYTES - 1, r["hdr_size"], L.hdr_filename(r), L.frame_filename(r))
PY
)"
first_key="$(head -n1 <<< "$plan" | cut -d' ' -f1)"
curl -fsSL -A "$UA" --retry 5 --retry-delay 3 --max-time 60 -r 0-0 -o /dev/null "$BUCKET/$first_key"
echo "liveness=ok rows=$(wc -l <<< "$plan")"

n_hdr=0; n_frame=0; n_cached=0
while read -r key start end hdr_size hdr_name frame_name; do
  [ -n "$key" ] || continue
  hdr_key="${key%.raw}.hdr"
  hdr_out="$HDR_DIR/$hdr_name"
  if [ ! -f "$hdr_out" ] || [ "$(stat -c %s "$hdr_out")" != "$hdr_size" ] || [ ! -f "$hdr_out.headers" ]; then
    curl -fsS -A "$UA" --retry 10 --retry-delay 5 --connect-timeout 30 --max-time 120 \
      -D "$hdr_out.headers" -o "$hdr_out.part" "$BUCKET/$hdr_key"
    mv "$hdr_out.part" "$hdr_out"
    n_hdr=$((n_hdr + 1))
  fi
  frame_out="$FRAME_DIR/$frame_name"
  if [ -f "$frame_out" ] && [ "$(stat -c %s "$frame_out")" = "$FRAME_BYTES" ] && [ -f "$frame_out.headers" ]; then
    n_cached=$((n_cached + 1))
    continue
  fi
  attempt=0
  while :; do
    attempt=$((attempt + 1))
    rm -f "$frame_out.part"
    if curl -fsS -A "$UA" --retry 10 --retry-delay 5 --connect-timeout 30 \
         --speed-limit 1024 --speed-time 120 \
         -r "$start-$end" -D "$frame_out.headers" -o "$frame_out.part" "$BUCKET/$key" \
       && [ "$(stat -c %s "$frame_out.part")" = "$FRAME_BYTES" ]; then
      mv "$frame_out.part" "$frame_out"
      break
    fi
    if [ "$attempt" -ge 5 ]; then
      echo "FATAL: frame $frame_name incomplete after 5 attempts" >&2
      exit 1
    fi
    echo "WARN: attempt $attempt for $frame_name failed; retrying" >&2
    sleep 5
  done
  n_frame=$((n_frame + 1))
  if [ $((n_frame % 20)) -eq 0 ]; then echo "fetched frames=$n_frame"; fi
done <<< "$plan"
echo "fetched headers=$n_hdr frames=$n_frame cached_frames=$n_cached"

# Semantic validation: ETag / Content-Range / status against the pins, ENVI
# header fields, and a 12-bit payload. Bad files are moved aside (*.bad) so a
# re-run refetches them.
python3 -I - "$RECIPE_DIR/scripts" "$DOWNLOAD_DIR" <<'PY'
import sys
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import ih_lib as L

dl = Path(sys.argv[2])
rows = L.load_selection(Path(sys.argv[1]))
errors = []

def bad(path: Path, msg: str) -> None:
    errors.append(f"{path.name}: {msg}")
    for p in (path, Path(str(path) + ".headers")):
        if p.exists():
            p.rename(str(p) + ".bad")

total = 0
for r in rows:
    hp = dl / "hdr" / L.hdr_filename(r)
    fp = dl / "frames" / L.frame_filename(r)
    try:
        st, h = L.last_http_block(Path(str(hp) + ".headers").read_text(encoding="latin-1"))
        if st != 200 or h.get("etag", "").strip('"') != r["hdr_etag"]:
            raise ValueError(f"hdr response status={st} etag={h.get('etag')} pinned={r['hdr_etag']}")
        text = hp.read_bytes()
        if len(text) != r["hdr_size"]:
            raise ValueError(f"hdr size {len(text)} != pinned {r['hdr_size']}")
        L.check_header(text.decode("ascii"), r)
    except Exception as e:  # noqa: BLE001
        bad(hp, str(e))
        continue
    try:
        st, h = L.last_http_block(Path(str(fp) + ".headers").read_text(encoding="latin-1"))
        start = r["frame_index"] * L.FRAME_BYTES
        want_cr = f"bytes {start}-{start + L.FRAME_BYTES - 1}/{r['raw_size']}"
        if st != 206 or h.get("content-range") != want_cr:
            raise ValueError(f"range response status={st} content-range={h.get('content-range')!r} want {want_cr!r}")
        if h.get("etag", "").strip('"') != r["raw_etag"]:
            raise ValueError(f"raw etag {h.get('etag')} != pinned {r['raw_etag']}")
        raw = fp.read_bytes()
        a = L.frame_values(raw)
        if max(a) > L.FULL_SCALE:
            raise ValueError(f"value {max(a)} above 12-bit full scale: not a BBSWIR count frame")
        if min(a) == max(a):
            raise ValueError("constant frame payload")
        total += len(raw)
    except Exception as e:  # noqa: BLE001
        bad(fp, str(e))
if errors:
    for e in errors:
        print("INVALID", e, file=sys.stderr)
    raise SystemExit(f"{len(errors)} invalid payloads (moved aside as *.bad); re-run download.sh")
print(f"semantic_check=ok headers={len(rows)} frames={len(rows)} frame_bytes={total}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
