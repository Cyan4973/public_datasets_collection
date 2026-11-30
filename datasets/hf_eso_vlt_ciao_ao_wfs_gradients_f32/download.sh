#!/usr/bin/env bash
# Download the 64 pinned CIAO AOT telemetry records (.fits.gz tar members) from the
# pinned Hugging Face revision by exact byte ranges, plus labels.csv.
# Whole 5 GB shards are never fetched. Each member is resumable (manual range
# resume, stall-based abort, no --max-time), its tar header is re-validated at
# the pinned offset, and its gzip CRC32/ISIZE trailer is checked against the
# pinned values and by a full stdlib inflate + FITS structure check.
# NOTE: shards.sha256 hashes whole shards; it cannot and does not check these
# partial fetches. It is fetched only to confirm the revision's shard identity.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="hf_eso_vlt_ciao_ao_wfs_gradients_f32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
REC_DIR="$DL_DIR/records"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REPO="Emulated-Inc/sci-vlt-turbulence-from-ao-telemetry"
REV="bae8db0a4f1989458f23bc8a8108925da846ea14"
BASE="https://huggingface.co/datasets/$REPO/resolve/$REV"
API_REV="https://huggingface.co/api/datasets/$REPO/revision/$REV"
API_TREE="https://huggingface.co/api/datasets/$REPO/tree/$REV"
LABELS_BYTES=278908
LABELS_SHA256="32197ffadbc07a3de7150105130e7b722856c63ed7748ed1fb12d52a7463ae7f"
MEMBERS="$RECIPE_DIR/members.tsv"
PY="python3 -I"

mkdir -p "$REC_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID rev=$REV"

small_get() {  # url out
  curl -fsSL --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
    --max-filesize 5000000 -o "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. Revision identity, license tag, shard sizes/LFS sha256.
small_get "$API_REV" "$DL_DIR/revision.json"
small_get "$API_TREE" "$DL_DIR/tree.json"
small_get "$BASE/shards.sha256" "$DL_DIR/shards.sha256"
small_get "$BASE/README.md" "$DL_DIR/README.hf.md"
$PY - "$DL_DIR" "$REV" "$MEMBERS" <<'PY'
import csv, json, sys
d, rev, members = sys.argv[1], sys.argv[2], sys.argv[3]
info = json.load(open(f"{d}/revision.json"))
if info.get("sha") != rev:
    raise SystemExit(f"revision mismatch: {info.get('sha')!r}")
if info.get("private") or info.get("gated"):
    raise SystemExit("dataset became private or gated")
lic = (info.get("cardData") or {}).get("license")
if lic != "cc-by-4.0":
    raise SystemExit(f"license tag changed: {lic!r}")
readme = open(f"{d}/README.hf.md", encoding="utf-8").read()
for needle in ("ESO Science Archive Facility", "60.A-9278(C)", "Creative Commons Attribution 4.0"):
    if needle not in readme:
        raise SystemExit(f"HF README lacks provenance/licence text {needle!r}")
tree = {f["path"]: f for f in json.load(open(f"{d}/tree.json"))}
sums = dict(reversed(line.split()) for line in open(f"{d}/shards.sha256") if line.strip())
rows = list(csv.DictReader(open(members), delimiter="\t"))
if len(rows) != 64:
    raise SystemExit(f"members.tsv has {len(rows)} rows, expected 64")
for shard in sorted({r["shard"] for r in rows} | {"train-000"}):
    f = tree.get(f"{shard}.tar")
    if not f or "lfs" not in f:
        raise SystemExit(f"{shard}.tar missing from revision tree")
    if f["lfs"]["oid"] != sums.get(f"{shard}.tar"):
        raise SystemExit(f"{shard}.tar LFS sha256 disagrees with shards.sha256")
    for r in rows:
        if r["shard"] == shard and int(r["data_offset"]) + int(r["size"]) > f["size"]:
            raise SystemExit(f"{r['name']} range exceeds {shard}.tar size {f['size']}")
print(f"revision_ok sha={rev} license=cc-by-4.0 shards_checked={len({r['shard'] for r in rows})}")
PY

# Validate a 512-byte ustar header: name, size, header checksum.
check_tar_header() {  # file expected_name expected_size
  $PY - "$1" "$2" "$3" <<'PY'
import sys
blk = open(sys.argv[1], "rb").read()
if len(blk) != 512:
    raise SystemExit(f"tar header fetch returned {len(blk)} bytes")
name = blk[:100].split(b"\0", 1)[0].decode()
size = int(blk[124:136].strip(b"\0 ").decode(), 8)
stored = int(blk[148:156].strip(b"\0 ").decode(), 8)
calc = sum(blk[:148]) + 256 + sum(blk[156:])
if name != sys.argv[2] or size != int(sys.argv[3]) or stored != calc or blk[156:157] not in (b"0", b"\0"):
    raise SystemExit(f"tar header mismatch: name={name!r} size={size} chk={stored}/{calc}")
PY
}

# Resumable exact-range fetch into OUT.part, appending each received chunk.
fetch_range() {  # url start size out
  local url="$1" start="$2" size="$3" out="$4" part="$4.part" chunk="$4.chunk"
  local have attempt=0 code
  touch "$part"
  while :; do
    have=$(stat -c %s "$part")
    [ "$have" -eq "$size" ] && break
    if [ "$have" -gt "$size" ]; then echo "FATAL: $part overran ($have > $size)"; rm -f "$part"; return 1; fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 30 ]; then echo "FATAL: too many attempts for $out"; return 1; fi
    rm -f "$chunk"
    code=$(curl -sSL --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((size - have + 1024))" \
      -r "$((start + have))-$((start + size - 1))" -o "$chunk" -w '%{http_code}' "$url") || true
    if [ "$code" = "206" ] && [ -s "$chunk" ]; then
      cat "$chunk" >> "$part"
    elif [ -s "$chunk" ] && [ "$code" != "206" ]; then
      echo "WARN: HTTP $code for range of $out (discarding $(stat -c %s "$chunk") bytes)"
    fi
    rm -f "$chunk"
    [ "$(stat -c %s "$part")" -eq "$size" ] || sleep 5
  done
  mv "$part" "$out"
}

# 2. labels.csv: first member of train-000.tar (header at 0, data at 512).
LABELS="$DL_DIR/labels.csv"
if ! { [ -s "$LABELS" ] && echo "$LABELS_SHA256  $LABELS" | sha256sum --check --status; }; then
  rm -f "$LABELS" "$DL_DIR/labels.tarhdr"
  fetch_range "$BASE/train-000.tar" 0 512 "$DL_DIR/labels.tarhdr"
  check_tar_header "$DL_DIR/labels.tarhdr" labels.csv "$LABELS_BYTES"
  fetch_range "$BASE/train-000.tar" 512 "$LABELS_BYTES" "$LABELS"
  echo "$LABELS_SHA256  $LABELS" | sha256sum --check --status || { echo "FATAL: labels.csv sha256 mismatch"; rm -f "$LABELS"; exit 1; }
fi
echo "labels_ok sha256=$LABELS_SHA256"

# 3. The 64 pinned members.
n=0
total=0
while IFS=$'\t' read -r -u 3 shard hoff doff size name night ut fr crc isize; do
  [ "$shard" = "shard" ] && continue
  n=$((n + 1))
  base="$(basename "$name")"
  out="$REC_DIR/$base"
  url="$BASE/$shard.tar"
  if [ -s "$out" ] && [ "$(stat -c %s "$out")" -eq "$size" ]; then
    echo "[$n/64] cached $base"
  else
    rm -f "$out" "$out.tarhdr"
    fetch_range "$url" "$hoff" 512 "$out.tarhdr"
    check_tar_header "$out.tarhdr" "$name" "$size"
    rm -f "$out.tarhdr"
    echo "[$n/64] fetching $base ($size B) from $shard.tar@$doff"
    fetch_range "$url" "$doff" "$size" "$out"
  fi
  if ! $PY "$RECIPE_DIR/scripts/validate_member.py" "$out" "$crc" "$isize" "$ut"; then
    echo "FATAL: invalid member $base; removed so a re-run refetches it"
    rm -f "$out"
    exit 1
  fi
  total=$((total + size))
done 3< "$MEMBERS"
[ "$n" -eq 64 ] || { echo "FATAL: processed $n members"; exit 1; }
echo "members_ok count=$n bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
