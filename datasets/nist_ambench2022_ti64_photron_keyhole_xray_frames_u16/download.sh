#!/usr/bin/env bash
# Fetch the two pinned raw X-ray image zips of NIST mds2-2525 (Asynchronous
# AM Bench 2022, Ti-6Al-4V spot and scan melting, APS 32-ID-B), after
# re-checking the NIST open license, access level and pinned sizes/sha256 in
# the live RMM record. Also fetches the record README (provenance only).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nist_ambench2022_ti64_photron_keyhole_xray_frames_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-nist-ambench2022/1.0"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. RMM record (small JSON): license, access level, and the pinned
#    components (filepath, size, sha256, downloadURL) must match.
rmm="$DOWNLOAD_DIR/rmm_record.json"
curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --max-filesize 5000000 \
  -A "$UA" -o "$rmm.part" "https://data.nist.gov/rmm/records?@id=ark:/88434/mds2-2525"
mv "$rmm.part" "$rmm"
plan="$(python3 -I - "$RECIPE_DIR/scripts" "$rmm" <<'PY'
import json, sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import ambench_lib as L
d = json.load(open(sys.argv[2], encoding="utf-8"))
recs = d.get("ResultData") or []
if len(recs) != 1:
    raise SystemExit(f"expected one RMM record, got {len(recs)}")
r = recs[0]
if r.get("license") != L.LICENSE_URL:
    raise SystemExit(f"unexpected license {r.get('license')!r}")
if r.get("accessLevel") != "public":
    raise SystemExit(f"unexpected accessLevel {r.get('accessLevel')!r}")
comps = {c.get("filepath"): c for c in r.get("components", []) if c.get("filepath")}
for run in L.RUNS:
    c = comps.get(run["filepath"])
    if c is None:
        raise SystemExit(f"{run['filepath']} not listed in the RMM record")
    h = (c.get("checksum") or {}).get("hash")
    if int(c.get("size", -1)) != run["size"] or h != run["sha256"] or c.get("downloadURL") != run["url"]:
        raise SystemExit(f"{run['filepath']} differs from pin: size={c.get('size')} sha256={h} url={c.get('downloadURL')}")
    print(run["run"], run["url"], run["local"], run["size"], run["sha256"])
c = comps.get(L.README_NAME)
if c is None or int(c.get("size", -1)) != L.README_SIZE or (c.get("checksum") or {}).get("hash") != L.README_SHA256:
    raise SystemExit("README component differs from pin")
print(f"license_check=ok {r.get('license')} accessLevel={r.get('accessLevel')} version={r.get('version')} doi={r.get('doi')}", file=sys.stderr)
PY
)"

# 2. Record README (small, sha256 pinned): provenance only.
readme="$DOWNLOAD_DIR/2525_README_v200.txt"
curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --max-filesize 1000000 \
  -A "$UA" -o "$readme.part" "https://data.nist.gov/od/ds/ark:/88434/mds2-2525/2525_README_v200.txt"
got="$(sha256sum "$readme.part" | cut -d' ' -f1)"
if [ "$got" != "936f4c166b448f4b5a27d1e2b2465f9c2db1be073a7bffd54d45eb4259120a65" ]; then
  echo "FATAL: README sha256 $got differs from pin" >&2; exit 1
fi
mv "$readme.part" "$readme"
grep -q "32-ID-B beamline of Advanced Photon Source" "$readme" \
  || { echo "FATAL: README no longer names the APS 32-ID-B beamline" >&2; exit 1; }

# 3. Raw image zips: resumable, stall-based abort (no hard --max-time).
fetch() {
  local run="$1" url="$2" local_name="$3" size="$4" sha="$5"
  local out="$DOWNLOAD_DIR/$local_name" part="$DOWNLOAD_DIR/$local_name.part"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    echo "cache_hit $run bytes=$size"
  else
    rm -f "$out"
    local attempt=0 have
    while :; do
      have=0; [ -f "$part" ] && have="$(stat -c %s "$part")"
      if [ "$have" -gt "$size" ]; then
        echo "WARN: $part larger than pinned size; restarting" >&2
        rm -f "$part"; have=0
      fi
      [ "$have" = "$size" ] && break
      attempt=$((attempt + 1))
      if [ "$attempt" -gt 10 ]; then
        echo "FATAL: $run incomplete after 10 attempts ($have/$size)" >&2
        return 1
      fi
      curl -fL -sS -A "$UA" -C - --retry 10 --retry-delay 5 --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 -o "$part" "$url" \
        || { echo "WARN: curl attempt $attempt for $run failed; resuming" >&2; sleep 5; }
    done
    mv "$part" "$out"
  fi
  local got
  got="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ "$got" != "$sha" ]; then
    mv "$out" "$out.bad"
    echo "FATAL: $run sha256 $got != pinned $sha (moved aside as .bad; re-run to refetch)" >&2
    return 1
  fi
  echo "fetched $run bytes=$size sha256=$got"
}

while read -r run url local_name size sha; do
  [ -n "$run" ] || continue
  fetch "$run" "$url" "$local_name" "$size" "$sha"
done <<< "$plan"

# 4. Semantic check: zip central directory lists exactly frames 1..451 of the
#    expected run plus .cih/Thumbs.db, and the first frame inflates to a
#    16-bit uncompressed little-endian TIFF of the expected geometry with
#    12-bit MSB-aligned values.
python3 -I - "$RECIPE_DIR/scripts" "$DOWNLOAD_DIR" <<'PY'
import sys
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import ambench_lib as L
dl = Path(sys.argv[2])
for run in L.RUNS:
    p = dl / run["local"]
    with p.open("rb") as fh:
        entries = L.read_central_directory(fh, p.stat().st_size)
        frames = L.check_zip_layout(run, entries)
        fn, e = frames[0]
        pix = L.frame_pixels(L.read_member(fh, e), run["width"], run["height"])
        st = L.frame_stats(pix)
        if st["lsb_nonzero_values"] or L.classify(st) is not None:
            raise SystemExit(f"{run['run']}: first frame not a 12-bit MSB-aligned beam-on frame: {st}")
    print(f"semantic_check=ok {run['run']} frames={len(frames)} geometry={run['width']}x{run['height']} "
          f"first_median={st['median']} distinct={st['distinct_values']}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
