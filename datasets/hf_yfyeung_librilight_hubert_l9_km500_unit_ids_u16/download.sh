#!/usr/bin/env bash
# Fetch the pinned dataset card, the pinned-revision tree listing, and one
# bounded LEADING byte range (bytes 0..RANGE_BYTES-1) of each of the 23 lhotse
# cut manifests (small, medium x2, large x20) of
# yfyeung/librilight-hubert-base-ls960-iter2-l9-km500 at revision d5654d01.
# Each range is a truncated single gzip stream of speaker-sorted MonoCut JSON
# lines; build.sh keeps only the complete lines.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_yfyeung_librilight_hubert_l9_km500_unit_ids_u16"
REPO="yfyeung/librilight-hubert-base-ls960-iter2-l9-km500"
REVISION="d5654d018cdceb4b515ee096ce394217a4a769eb"
BASE="https://huggingface.co/datasets/$REPO/resolve/$REVISION"
TREE_URL="https://huggingface.co/api/datasets/$REPO/tree/$REVISION?recursive=true"
CARD_SHA256="391b6d503cafe1057f807bf69c861902cf16657f22b6d6e770904965d9fa2d15"
CARD_BYTES=205
RANGE_BYTES=3145728
RANGES_TSV="$RECIPE_DIR/scripts/ranges.tsv"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-librilight-hubert-units/1.0"

mkdir -p "$DL/ranges" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION range_bytes=$RANGE_BYTES"

fetch_small() {
  local url="$1" out="$2" maxbytes="$3"
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 8 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --max-time 300 --max-filesize "$maxbytes" \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# 1. Dataset card (licence evidence), pinned by SHA-256.
card="$DL/README.md"
if [ ! -s "$card" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  fetch_small "$BASE/README.md" "$card" 100000
fi
[ "$(wc -c < "$card" | tr -d ' ')" = "$CARD_BYTES" ] || { echo "FATAL: card size mismatch" >&2; exit 1; }
printf '%s  %s\n' "$CARD_SHA256" "$card" | sha256sum --check --status \
  || { echo "FATAL: dataset card SHA-256 mismatch" >&2; exit 1; }
grep -qx 'license: apache-2.0' "$card" || { echo "FATAL: card lacks 'license: apache-2.0'" >&2; exit 1; }
grep -q 'hubert_base_ls960_L9_km500.bin' "$card" || { echo "FATAL: card lacks quantizer reference" >&2; exit 1; }
echo "card_ok license=apache-2.0 sha256=$CARD_SHA256"

# 2. Tree listing at the pinned revision: every pinned file must exist with the
#    pinned LFS size and SHA-256 (proves the ranges come from those objects).
tree="$DL/tree_$REVISION.json"
fetch_small "$TREE_URL" "$tree" 2000000
python3 -I - "$tree" "$RANGES_TSV" <<'PY'
import json, sys
tree = {e["path"]: e for e in json.load(open(sys.argv[1], encoding="utf-8"))}
n = 0
for line in open(sys.argv[2], encoding="utf-8"):
    if line.startswith("#") or not line.strip():
        continue
    tag, path, size, oid, _pre, _rng = line.rstrip("\n").split("\t")
    e = tree.get(path)
    if e is None:
        raise SystemExit(f"FATAL: {path} absent from pinned tree")
    lfs = e.get("lfs") or {}
    if e.get("size") != int(size) or lfs.get("oid") != oid:
        raise SystemExit(f"FATAL: {path} size/oid drift: {e.get('size')} {lfs.get('oid')}")
    n += 1
if n != 23:
    raise SystemExit(f"FATAL: expected 23 pinned files, got {n}")
print(f"tree_ok pinned_files={n}")
PY

# 3. Leading byte ranges. Small (3 MiB) objects: re-fetched whole on failure.
last=$((RANGE_BYTES - 1))
while IFS=$'\t' read -r tag path size oid pre rng; do
  case "$tag" in \#*|"") continue ;; esac
  out="$DL/ranges/$tag.jsonl.gz.r0-$last"
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$RANGE_BYTES" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit $tag"
  else
    ok=0
    for attempt in 1 2 3 4 5; do
      rm -f "$out.part"
      if curl --fail --silent --show-error --location \
          --retry 8 --retry-delay 5 --retry-all-errors \
          --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
          --max-filesize $((RANGE_BYTES + 1)) \
          --range "0-$last" --user-agent "$UA" --output "$out.part" "$BASE/$path"; then
        got="$(wc -c < "$out.part" | tr -d ' ')"
        if [ "$got" = "$RANGE_BYTES" ]; then mv "$out.part" "$out"; ok=1; break; fi
        echo "WARN: $tag got $got bytes (want $RANGE_BYTES), attempt $attempt" >&2
      else
        echo "WARN: curl failed for $tag, attempt $attempt" >&2
      fi
      sleep 5
    done
    [ "$ok" = 1 ] || { echo "FATAL: could not fetch range for $tag" >&2; exit 1; }
    echo "fetched $tag bytes=$RANGE_BYTES"
  fi
done < "$RANGES_TSV"

# 4. Semantic validation of each range: exact length, pinned 64 KiB prefix
#    SHA-256, optional pinned whole-range SHA-256, gzip magic, and at least 5
#    complete lhotse MonoCut JSON lines of the expected split.
python3 -I - "$DL/ranges" "$RANGES_TSV" "$RANGE_BYTES" <<'PY'
import hashlib, json, os, sys, zlib
rdir, tsv, rb = sys.argv[1], sys.argv[2], int(sys.argv[3])
total_lines = 0
for line in open(tsv, encoding="utf-8"):
    if line.startswith("#") or not line.strip():
        continue
    tag, path, size, oid, pre, rng = line.rstrip("\n").split("\t")
    fn = os.path.join(rdir, f"{tag}.jsonl.gz.r0-{rb - 1}")
    raw = open(fn, "rb").read()
    if len(raw) != rb:
        raise SystemExit(f"FATAL: {tag} length {len(raw)} != {rb}")
    if hashlib.sha256(raw[:65536]).hexdigest() != pre:
        raise SystemExit(f"FATAL: {tag} 64 KiB prefix SHA-256 mismatch")
    full = hashlib.sha256(raw).hexdigest()
    if rng != "-" and full != rng:
        raise SystemExit(f"FATAL: {tag} range SHA-256 mismatch {full}")
    if raw[:3] != b"\x1f\x8b\x08":
        raise SystemExit(f"FATAL: {tag} is not a gzip/deflate stream")
    out = zlib.decompressobj(31).decompress(raw)
    cut = out.rfind(b"\n")
    lines = out[:cut].split(b"\n") if cut >= 0 else []
    split = tag.split("_")[0]
    for ln in lines:
        o = json.loads(ln)
        if o.get("type") != "MonoCut" or not str(o.get("id", "")).startswith(split + "/"):
            raise SystemExit(f"FATAL: {tag} unexpected record {str(o.get('id'))[:80]}")
        if not isinstance(o.get("custom", {}).get("kmeans"), str):
            raise SystemExit(f"FATAL: {tag} record lacks custom.kmeans")
    if len(lines) < 5:
        raise SystemExit(f"FATAL: {tag} only {len(lines)} complete JSON lines")
    total_lines += len(lines)
    print(f"range_ok {tag} complete_lines={len(lines)} decompressed={len(out)} sha256={full}")
print(f"ranges_ok files=23 complete_lines={total_lines}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
