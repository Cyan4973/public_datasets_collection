#!/usr/bin/env bash
# Range-fetch 8 evenly spaced probe frames from each of the 171 PK-4 VM1
# 1600x480 on-board recordings (OpenDML AVI, 8-bit BI_RGB, identity grey
# palette) in the public anonymous AWS Open Data bucket s3://nasa-psi
# (us-west-2). Whole clips (0.3-151 GB each, 4.26 TB together) are never
# downloaded. Per clip:
#   1. bytes 0-65535 (RIFF/hdrl header incl. the 'indx' super-index);
#      header must declare 1600x480, 8 bpp, BI_RGB, 256-entry identity palette,
#      one 'vids' stream, '00db' super-index (scripts/pk4avi.py header)
#   2. the 'ix00' standard index chunk(s) covering the probe positions
#      (qwOffset .. qwOffset+dwSize+7 from the super-index)
#   3. each probe frame as its complete '00db' chunk (8-byte header + 768,000
#      bytes); chunk id and size are checked (scripts/pk4avi.py checkchunk)
# Every request carries If-Match with the pinned S3 ETag from
# scripts/selection.tsv, so a changed upstream object fails with HTTP 412.
# Probe positions: frame (2p+1)*N/16 for p = 0..7 (N = total frames from the
# super-index), advanced to the next entry when the indexed entry is not a
# full 768,000-byte chunk or repeats the previous entry (dropped frame).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nasa_psi_pk4_vm1_complex_plasma_particle_frames_u8"
BUCKET="https://nasa-psi.s3.us-west-2.amazonaws.com"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SEL="$RECIPE_DIR/scripts/selection.tsv"
PK="$RECIPE_DIR/scripts/pk4avi.py"
UA="openzl-public-datasets-pk4/1.0"
W=1600; H=480; NPROBE=8; HDR_BYTES=65536
mkdir -p "$DL" "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PK" selftest

# fetch_range URL ETAG START END OUT : exact-length range GET pinned by ETag.
fetch_range() {
  local url="$1" etag="$2" start="$3" end="$4" out="$5" want got attempt=0
  want=$((end - start + 1))
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$want" ]; then return 0; fi
  while :; do
    attempt=$((attempt + 1))
    rm -f "$out.part"
    if curl -fsS -A "$UA" -H "If-Match: \"$etag\"" --retry 10 --retry-delay 5 --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 -r "$start-$end" -o "$out.part" "$url"; then
      got="$(stat -c %s "$out.part" 2>/dev/null || echo 0)"
      if [ "$got" = "$want" ]; then mv "$out.part" "$out"; return 0; fi
      echo "WARN: $out got $got bytes, want $want" >&2
    fi
    if [ "$attempt" -ge 4 ]; then
      echo "FATAL: range $start-$end of $url failed after $attempt attempts (412 = ETag changed)" >&2
      rm -f "$out.part"
      return 1
    fi
    sleep 5
  done
}

# Liveness: one-byte range GET on the first clip, pinned by ETag.
read -r first_key first_etag < <(awk -F'\t' 'NR == 2 { print $4 "\t" $6 }' "$SEL")
curl -fsSL -A "$UA" -H "If-Match: \"$first_etag\"" --retry 5 --retry-delay 3 --max-time 60 -r 0-0 -o /dev/null "$BUCKET/$first_key"
echo "liveness=ok clips=$(($(wc -l < "$SEL") - 1))"

n_clip=0; n_done=0
while IFS=$'\t' read -r -u 3 clip campaign run key size etag lm; do
  [ "$clip" = "clip_id" ] && continue
  [ -n "$clip" ] || continue
  n_clip=$((n_clip + 1))
  cdir="$DL/$clip"
  if [ -f "$cdir/.done" ]; then n_done=$((n_done + 1)); continue; fi
  mkdir -p "$cdir/ix" "$cdir/fr"
  url="$BUCKET/$key"
  fetch_range "$url" "$etag" 0 $((HDR_BYTES - 1)) "$cdir/hdr.bin"
  if ! python3 -I "$PK" header "$cdir/hdr.bin" $W $H > "$cdir/header.json"; then
    echo "FATAL: $clip header is not 1600x480 8-bit BI_RGB identity-palette OpenDML" >&2
    mv "$cdir/hdr.bin" "$cdir/hdr.bin.bad"
    exit 1
  fi
  ok=0
  for it in 1 2 3 4; do
    python3 -I "$PK" plan "$cdir/hdr.bin" "$cdir/ix" $W $H $NPROBE > "$cdir/plan.part"
    if ! grep -q '^IX' "$cdir/plan.part"; then ok=1; break; fi
    while read -r _t seg off sz; do
      fetch_range "$url" "$etag" "$off" $((off + sz + 7)) "$cdir/ix/ix_$(printf %03d "$seg").bin"
    done < "$cdir/plan.part"
  done
  [ "$ok" = 1 ] || { echo "FATAL: $clip index planning did not converge" >&2; exit 1; }
  nfr="$(grep -c '^FRAME' "$cdir/plan.part")"
  [ "$nfr" = "$NPROBE" ] || { echo "FATAL: $clip planned $nfr probes, want $NPROBE" >&2; exit 1; }
  mv "$cdir/plan.part" "$cdir/plan.txt"
  while read -r _t probe fidx off len; do
    out="$cdir/fr/f$(printf %07d "$fidx").chunk"
    fetch_range "$url" "$etag" "$off" $((off + len - 1)) "$out"
    if ! python3 -I "$PK" checkchunk "$out" $W $H; then
      echo "WARN: $clip frame $fidx is not a valid 00db chunk; refetching" >&2
      rm -f "$out"
      fetch_range "$url" "$etag" "$off" $((off + len - 1)) "$out"
      python3 -I "$PK" checkchunk "$out" $W $H || { echo "FATAL: $clip frame $fidx invalid" >&2; exit 1; }
    fi
  done < "$cdir/plan.txt"
  touch "$cdir/.done"
  n_done=$((n_done + 1))
  echo "clip $n_clip $campaign $run $clip frames=$(python3 -I -c 'import json,sys;print(json.load(open(sys.argv[1]))["total_frames"])' "$cdir/header.json") probes=$nfr"
done 3< "$SEL"
echo "clips_done=$n_done of $n_clip"

# Semantic re-check of everything on disk: header, plan reproducible from the
# local index chunks, every probe chunk present, '00db'-framed and non-constant.
python3 -I - "$SEL" "$DL" "$PK" $W $H $NPROBE <<'PY'
import importlib.util, os, sys
sel, dl, pk, w, h, nprobe = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5]), int(sys.argv[6])
spec = importlib.util.spec_from_file_location("pk4avi", pk)
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
lines = open(sel).read().splitlines()[1:]
nbytes = nclips = nfr = 0
errors = []
for ln in lines:
    clip = ln.split("\t")[0]
    cdir = os.path.join(dl, clip)
    try:
        hdr = open(os.path.join(cdir, "hdr.bin"), "rb").read()
        kind, items, info = m.plan(hdr, os.path.join(cdir, "ix"), w, h, nprobe)
        if kind != "FRAME" or len(items) != nprobe:
            raise m.AviError("plan incomplete")
        for _p, fi, off, ln_ in items:
            d = open(os.path.join(cdir, "fr", "f%07d.chunk" % fi), "rb").read()
            px = m.check_chunk(d, w, h)
            if min(px) == max(px):
                raise m.AviError("constant frame %d" % fi)
            nbytes += len(d); nfr += 1
        nclips += 1
    except (OSError, m.AviError) as e:
        errors.append("%s: %s" % (clip, e))
if errors:
    for e in errors:
        print("INVALID", e, file=sys.stderr)
    raise SystemExit("%d invalid clips; re-run download.sh" % len(errors))
print("semantic_check=ok clips=%d probe_frames=%d probe_bytes=%d" % (nclips, nfr, nbytes))
PY
du -sb "$DL" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
