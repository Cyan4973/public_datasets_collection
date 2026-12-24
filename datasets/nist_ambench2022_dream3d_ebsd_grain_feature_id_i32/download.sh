#!/usr/bin/env bash
# Range-fetch DREAM.3D FeatureIds section planes from the two AM Bench 2022
# serial-sectioning EBSD reconstructions on data.nist.gov (NIST open license):
#   in625: mds2-2765 'Serial Sectioning/Reconstructed Data/AlignedEBSDStack 1um OrientationAnalysis_2deg.dream3d'
#          (17,380,486,886 B)
#   in718: mds2-2767 'Reconstructed Data with Analysis/9 - EBSD_1um_OrientationAnalysis_2deg.dream3d'
#          (13,799,285,245 B)
# Neither file is downloaded whole. Per file this fetches:
#   * meta: the pinned HDF5 metadata byte ranges of meta_ranges.tsv (~19
#     ranges, ~4 KB: superblock, object headers, fractal heaps, v2 B-trees,
#     the _SIMPL_GEOMETRY arrays), each sha256-pinned, then re-walked strictly
#     from the local pieces: FeatureIds must be int32 LE signed, CONTIGUOUS,
#     no filter pipeline, dims [510,900,900,1] / [525,849,734,1] at the pinned
#     address, CellFeatureData tuple count 324,615 / 620,398.
#   * planes: every 10th z plane of /DataContainers/<container>/CellData/FeatureIds
#     (51 + 53 = 104 planes; 3,240,000 B / 2,492,664 B each; 297,351,192 B).
#     Each plane is one HTTP range of <= 3.3 MB fetched into a .part file
#     (re-runs skip planes already present and valid).
# Every range response must be HTTP 206 with the exact Content-Range (total =
# pinned file size) and the ETag seen by the liveness probe for that file.
# data.nist.gov answers with a 302 to nist-oar-cache.s3.amazonaws.com, so
# every request uses -L.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_ambench2022_dream3d_ebsd_grain_feature_id_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/dream3d_featureids.py"
META_RANGES="$RECIPE_DIR/meta_ranges.tsv"
EXPECTED_PLANES=104
EXPECTED_PLANE_BYTES=297351192
UA="openzl-public-datasets-ambench-dream3d/1.0"

mkdir -p "$DOWNLOAD_DIR/meta/in625" "$DOWNLOAD_DIR/meta/in718" "$DOWNLOAD_DIR/planes" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/planes" "$DOWNLOAD_DIR"/*.json "$DOWNLOAD_DIR"/plane_receipt.tsv
  mkdir -p "$DOWNLOAD_DIR/meta/in625" "$DOWNLOAD_DIR/meta/in718" "$DOWNLOAD_DIR/planes"
fi

python3 -I "$PY" selftest

# ------------------------------------------------------------------ 1. RMM
declare -A RMM_ID=([in625]="ark:/88434/mds2-2765" [in718]="ark:/88434/mds2-2767")
declare -A URL SIZE
while read -r key url size; do URL[$key]="$url"; SIZE[$key]="$size"; done < <(
  python3 -I "$PY" plan | awk '!seen[$1]++ {print $1, $2, $3}')

for key in in625 in718; do
  rec="$DOWNLOAD_DIR/rmm_$key.json"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --max-time 600 --max-filesize 50000000 \
    --user-agent "$UA" --header "Accept: application/json" \
    --output "$rec.part" "https://data.nist.gov/rmm/records?@id=${RMM_ID[$key]}"
  mv "$rec.part" "$rec"
done
python3 -I - "$DOWNLOAD_DIR" "$RECIPE_DIR/scripts" <<'PY'
import json, sys
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[2])
from dream3d_featureids import VOLUMES
TITLES = {"in625": ("AM Bench 2022", "IN625"), "in718": ("AM Bench 2022", "IN718", "Serial Sectioning")}
for key, vol in VOLUMES.items():
    doc = json.loads(Path(sys.argv[1], f"rmm_{key}.json").read_text(encoding="utf-8"))
    if int(doc.get("ResultCount") or 0) != 1:
        raise SystemExit(f"{key}: RMM returned {doc.get('ResultCount')!r} records")
    rec = doc["ResultData"][0]
    if rec.get("@id") != vol["record"]:
        raise SystemExit(f"{key}: record id {rec.get('@id')!r}")
    if rec.get("license") != "https://www.nist.gov/open/license" or rec.get("accessLevel") != "public":
        raise SystemExit(f"{key}: license/accessLevel changed: {rec.get('license')!r} {rec.get('accessLevel')!r}")
    title = str(rec.get("title") or "")
    if not all(t in title for t in TITLES[key]):
        raise SystemExit(f"{key}: record title changed: {title!r}")
    comps = {c.get("filepath"): c for c in rec.get("components") or [] if isinstance(c, dict)}
    c = comps.get(vol["filepath"])
    if c is None:
        raise SystemExit(f"{key}: record no longer lists {vol['filepath']!r}")
    if int(c.get("size") or -1) != vol["size"]:
        raise SystemExit(f"{key}: listed size {c.get('size')!r} != {vol['size']}")
    ck = c.get("checksum") or {}
    if str(ck.get("hash") or "").lower() != vol["sha256"]:
        raise SystemExit(f"{key}: listed sha256 changed: {ck!r}")
    print(f"rmm_ok {key} record={rec['@id']} version={rec.get('version')} license={rec['license']} "
          f"size={vol['size']} sha256={vol['sha256'][:16]}...")
PY

# ------------------------------------------------------------ range helper
# ranged_get URL START END OUT TOTAL [ETAG]: one ranged GET (-L) into OUT,
# accepted only as HTTP 206 with Content-Range "START-END/TOTAL" and, when
# given, the expected ETag. Prints the ETag on success.
ranged_get() {
  local url="$1" start="$2" end="$3" out="$4" total="$5" etag="${6:-}"
  local len=$((end - start + 1)) rc=0
  rm -f "$out.part" "$out.hdr"
  curl --fail --silent --show-error --location --globoff --connect-timeout 30 \
       --speed-limit 1024 --speed-time 120 --max-filesize $((len + 4096)) \
       --user-agent "$UA" -r "$start-$end" -D "$out.hdr" -o "$out.part" "$url" </dev/null || rc=$?
  if [ "$rc" -eq 63 ]; then
    rm -f "$out.part" "$out.hdr"
    echo "FATAL: $url ignored range $start-$end (full body refused)" >&2; exit 1
  fi
  if [ "$rc" -ne 0 ]; then rm -f "$out.part" "$out.hdr"; return 1; fi
  # Only the final response block (after the 302) counts.
  local last
  last="$(tr -d '\r' < "$out.hdr" | awk '/^HTTP\//{blk=""} {blk=blk $0 "\n"} END{printf "%s", blk}')"
  if ! grep -qE '^HTTP/[0-9.]+ 206' <<<"$last"; then
    rm -f "$out.part" "$out.hdr"; echo "FATAL: $url range $start-$end did not return 206" >&2; exit 1
  fi
  if ! grep -qiE "^content-range: bytes $start-$end/$total\$" <<<"$last"; then
    rm -f "$out.part" "$out.hdr"; echo "FATAL: $url Content-Range mismatch for $start-$end/$total" >&2; exit 1
  fi
  local got
  got="$(grep -i '^etag:' <<<"$last" | head -n1 | sed -E 's/^[Ee][Tt][Aa][Gg]: *//')"
  if [ -z "$got" ]; then
    rm -f "$out.part" "$out.hdr"; echo "FATAL: $url sent no ETag" >&2; exit 1
  fi
  if [ -n "$etag" ] && [ "$got" != "$etag" ]; then
    rm -f "$out.part" "$out.hdr"; echo "FATAL: $url ETag changed mid-run ($got != $etag)" >&2; exit 1
  fi
  if [ "$(stat -c %s "$out.part")" -ne "$len" ]; then rm -f "$out.part" "$out.hdr"; return 1; fi
  mv "$out.part" "$out"
  rm -f "$out.hdr"
  printf '%s\n' "$got"
}

retry_get() {
  local attempt tag
  for attempt in 1 2 3 4 5 6; do
    if tag="$(ranged_get "$@")"; then printf '%s\n' "$tag"; return 0; fi
    echo "range $2-$3 attempt $attempt failed; retrying" >&2
    sleep $((attempt * 10))
  done
  echo "FATAL: range $2-$3 of $1 failed after retries" >&2
  exit 1
}

# ------------------------------------------------- 2. liveness + metadata
declare -A ETAG
for key in in625 in718; do
  probe="$DOWNLOAD_DIR/.live_$key"
  ETAG[$key]="$(retry_get "${URL[$key]}" 0 0 "$probe" "${SIZE[$key]}")"
  rm -f "$probe"
  echo "live $key etag=${ETAG[$key]} size=${SIZE[$key]}"
done

n_meta=0
while IFS=$'\t' read -r key start end sha; do
  case "$key" in ''|'#'*) continue ;; esac
  piece="$DOWNLOAD_DIR/meta/$key/$start-$end.bin"
  if [ -f "$piece" ] && printf '%s  %s\n' "$sha" "$piece" | sha256sum --check --status; then
    n_meta=$((n_meta + 1)); continue
  fi
  retry_get "${URL[$key]}" "$start" "$((end - 1))" "$piece" "${SIZE[$key]}" "${ETAG[$key]}" >/dev/null
  if ! printf '%s  %s\n' "$sha" "$piece" | sha256sum --check --status; then
    rm -f "$piece"; echo "FATAL: metadata piece $key $start-$end sha256 mismatch" >&2; exit 1
  fi
  n_meta=$((n_meta + 1))
done < "$META_RANGES"
echo "metadata_pieces=$n_meta"
for key in in625 in718; do
  addr="$(python3 -I "$PY" check-meta --key "$key" --meta-dir "$DOWNLOAD_DIR/meta")"
  echo "meta_ok $key FeatureIds data address=$addr"
done

# ------------------------------------------------------------- 3. planes
receipt="$DOWNLOAD_DIR/plane_receipt.tsv"
declare -A OLD_SHA OLD_TAG
if [ -f "$receipt" ]; then
  while IFS=$'\t' read -r name _key _z _s _e sha tag; do
    [ "$name" = "name" ] && continue
    OLD_SHA[$name]="$sha"; OLD_TAG[$name]="$tag"
  done < "$receipt"
fi
printf 'name\tkey\tz\tstart\tend_inclusive\tsha256\tetag\n' > "$receipt.part"
count=0; total=0
while read -r key url size z start end name; do
  out="$DOWNLOAD_DIR/planes/$name"
  len=$((end - start + 1))
  tag="${ETAG[$key]}"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" -eq "$len" ] && [ "${OLD_TAG[$name]:-}" = "$tag" ] \
     && [ "$(sha256sum "$out" | cut -d' ' -f1)" = "${OLD_SHA[$name]:-}" ]; then
    echo "cache_hit $name"
  else
    rm -f "$out"
    retry_get "$url" "$start" "$end" "$out" "$size" "$tag" >/dev/null
  fi
  if ! python3 -I "$PY" check-plane --key "$key" --z "$z" --path "$out"; then
    rm -f "$out"; echo "FATAL: $name failed semantic validation (removed)" >&2; exit 1
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$key" "$z" "$start" "$end" \
    "$(sha256sum "$out" | cut -d' ' -f1)" "$tag" >> "$receipt.part"
  count=$((count + 1)); total=$((total + len))
done < <(python3 -I "$PY" plan)
mv "$receipt.part" "$receipt"

echo "planes=$count plane_bytes=$total"
[ "$count" -eq "$EXPECTED_PLANES" ] || { echo "FATAL: expected $EXPECTED_PLANES planes, got $count" >&2; exit 1; }
[ "$total" -eq "$EXPECTED_PLANE_BYTES" ] || { echo "FATAL: expected $EXPECTED_PLANE_BYTES plane bytes, got $total" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID"
