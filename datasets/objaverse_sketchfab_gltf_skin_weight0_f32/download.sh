#!/usr/bin/env bash
# Objaverse 1.0 rigged Sketchfab glTF skin weights: span-only acquisition.
#
# 1. README.md at the pinned commit (license statement check).
# 2. The 14 pinned metadata shards (metadata/000-000 .. 000-013.json.gz),
#    each checked against the size and LFS sha256 in shards.tsv.
# 3. Candidate selection (scripts/select_candidates.py): license 'by' or
#    'cc0', animationCount > 0, not age-restricted.
# 4. Per candidate (scripts/fetch_model.sh, OBJ_JOBS in parallel): one HF
#    resolve HEAD (size + LFS sha256 + signed CDN URL), a range GET of the GLB
#    header (12-byte header + JSON chunk + BIN chunk header), then range GETs
#    of exactly the byte spans of the float32 VEC4 WEIGHTS_0 accessors.
#    Whole .glb files, textures and other geometry are never fetched.
# Resumable: finished objects have status/<uid>.tsv and are skipped.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) BASE="$DATA_DIR" ;; *) BASE="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="objaverse_sketchfab_gltf_skin_weight0_f32"
DL="$BASE/downloads/$DATASET_ID"
LOG_DIR="$BASE/logs/$DATASET_ID"
REV="d77892b9b88fbd7967754d6f022fe8fe2bec15a9"
README_SHA256="6a789df95f01e8586f80cc6fa8cb82ef2dd0605683f9c53041b16506225e1663"
BASE_URL="https://huggingface.co/datasets/allenai/objaverse/resolve/$REV"
UA="openzl-public-datasets-objaverse/1.0"
JOBS="${OBJ_JOBS:-4}"
mkdir -p "$DL/metadata" "$DL/status" "$DL/headers" "$DL/spans" "$DL/tmp" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID rev=$REV jobs=$JOBS"

sha_ok() { [[ -f "$1" ]] && [[ "$(stat -c %s "$1")" == "$2" ]] && [[ "$(sha256sum "$1" | cut -d' ' -f1)" == "$3" ]]; }

fetch_pinned() {  # url target size sha256
  local url="$1" target="$2" size="$3" sha="$4" attempt
  if sha_ok "$target" "$size" "$sha"; then return 0; fi
  for attempt in 1 2 3 4 5; do
    curl -fL -sS -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" -o "$target.part" "$url" || true
    if sha_ok "$target.part" "$size" "$sha"; then mv "$target.part" "$target"; return 0; fi
    echo "retry $attempt: invalid payload for $target (size $(stat -c %s "$target.part" 2>/dev/null || echo 0), want $size)"
    rm -f "$target.part"
    sleep $((10 * attempt))
  done
  echo "unable to acquire valid $url" >&2
  return 1
}

# 1) License statement (README.md of the pinned commit).
fetch_pinned "$BASE_URL/README.md" "$DL/metadata/README.md" 1572 "$README_SHA256"
for phrase in "licensed under the [ODC-By v1.0]" "[CC-BY 4.0](https://creativecommons.org/licenses/by/4.0/)" \
              "[CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/)" "The metadata will provide the license for each object."; do
  grep -qF "$phrase" "$DL/metadata/README.md" || { echo "README lacks expected license phrase: $phrase" >&2; exit 1; }
done
echo "license statement OK"

# 2) Pinned metadata shards.
while IFS=$'\t' read -r shard size sha; do
  [[ "$shard" == shard ]] && continue
  fetch_pinned "$BASE_URL/metadata/$shard.json.gz" "$DL/metadata/$shard.json.gz" "$size" "$sha"
done < "$RECIPE_DIR/shards.tsv"
echo "metadata shards OK"

# 3) Candidates.
python3 -I -B "$RECIPE_DIR/scripts/select_candidates.py" "$RECIPE_DIR/shards.tsv" "$DL/metadata" "$DL/candidates.tsv"

# 4) Header + WEIGHTS_0 spans per candidate.
export OBJ_BASE_URL="$BASE_URL" OBJ_DL="$DL" OBJ_SCRIPTS="$RECIPE_DIR/scripts" OBJ_UA="$UA"
export OBJ_PIN_FILE="$RECIPE_DIR/selection.tsv"
ncand=$(( $(wc -l < "$DL/candidates.tsv") - 1 ))
echo "fetching headers/spans for $ncand candidates with $JOBS workers"
rc=0
tail -n +2 "$DL/candidates.tsv" | cut -f1,2 | tr '\t' '\n' \
  | xargs -n 2 -P "$JOBS" bash "$RECIPE_DIR/scripts/fetch_model.sh" || rc=$?
if (( rc != 0 )); then
  echo "some objects failed (xargs rc=$rc); re-run download.sh to resume" >&2
  exit 1
fi
rmdir "$DL/tmp" 2>/dev/null || true

# 5) Semantic check of the whole acquisition.
python3 -I -B - "$DL" "$RECIPE_DIR/selection.tsv" <<'PY'
import collections, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(sys.argv[2]), "scripts"))
import glbskin
dl, pin = sys.argv[1], sys.argv[2]
cands = [l.split("\t")[:2] for l in open(f"{dl}/candidates.tsv").read().splitlines()[1:]]
rows = []
for shard, uid in cands:
    p = f"{dl}/status/{uid}.tsv"
    if not os.path.isfile(p):
        raise SystemExit(f"missing status for {uid}")
    f = open(p).read().rstrip("\n").split("\t")
    if f[0] != shard or f[1] != uid or len(f) != 7:
        raise SystemExit(f"bad status file for {uid}")
    rows.append(f)
st = collections.Counter(r[4] for r in rows)
bad = st["glb_not_found"] + st["malformed_header"]
if bad > 0.01 * len(rows):
    raise SystemExit(f"too many missing/malformed objects: {bad} of {len(rows)}")
span_bytes = 0
for shard, uid, size, etag, status, verts, nspans in rows:
    if status != "ok":
        continue
    buf = open(f"{dl}/headers/{shard}/{uid}.glbhead", "rb").read()
    total, jlen, blen, doc = glbskin.parse_head(buf)
    s2, spans, v2 = glbskin.plan(doc, total, jlen, blen)
    if s2 != "ok" or v2 != int(verts) or len(spans) != int(nspans) or total != int(size):
        raise SystemExit(f"{uid}: status file disagrees with header plan")
    for acc, off, length, count, stride in spans:
        p = f"{dl}/spans/{shard}/{uid}/a{acc}.bin"
        if os.path.getsize(p) != length:
            raise SystemExit(f"{uid}: span a{acc} has wrong size")
        span_bytes += length
with open(f"{dl}/selection.tsv", "w") as fh:
    fh.write("shard\tuid\tglb_size\tglb_lfs_sha256\tstatus\tweights0_vertices\tweights0_accessors\n")
    for r in sorted(rows, key=lambda r: (r[0], r[1])):
        fh.write("\t".join(r) + "\n")
if os.path.isfile(pin):
    a = [l.split("\t")[:5] for l in open(pin).read().splitlines()[1:]]
    b = [l.split("\t")[:5] for l in open(f"{dl}/selection.tsv").read().splitlines()[1:]]
    if a != b:
        raise SystemExit("realized selection differs from the pinned selection.tsv")
    print("realized selection matches pinned selection.tsv")
print("status counts:", dict(sorted(st.items())))
print(f"ok models: {st['ok']}, weight span bytes: {span_bytes}")
PY
du -sb "$DL" | awk '{print "download dir bytes:", $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
