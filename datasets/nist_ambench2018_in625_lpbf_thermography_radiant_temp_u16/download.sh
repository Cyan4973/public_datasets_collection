#!/usr/bin/env bash
# Fetch only the selected per-layer MATLAB files of NIST AM-Bench 2018
# record mds11dn8h01j (doi:10.18434/M31935), "In situ thermography of the
# metal bridge structures": for each of 115 ten-layer zips, one HTTP Range
# request for the byte range of the layer-NN5 .mat member's local file record
# (offsets, sizes and CRC32 pinned in scripts/members.tsv from the zip
# central directories; see discover.sh). The rest of each zip (other layers,
# MP4 videos) is never downloaded. Also fetches the RMM record (license,
# access level and pinned zip sizes/sha256 re-checked) and the 4,890-byte
# "MATLAB functions.zip" (sha256 pinned; documents radiant temperature in
# degC and the 0 = not-measurable convention).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nist_ambench2018_in625_lpbf_thermography_radiant_temp_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
REC_DIR="$DOWNLOAD_DIR/records"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-nist-ambench2018/1.0"
BASE="https://data.nist.gov/od/ds/6F0C74FF99CC53D5E05324570681FA761935"
mkdir -p "$DOWNLOAD_DIR" "$REC_DIR" "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. RMM record: license, access level, and every pinned zip's size/sha256/URL.
rmm="$DOWNLOAD_DIR/rmm_record.json"
curl -fsSL --retry 5 --retry-delay 3 --max-time 180 --max-filesize 5000000 \
  -A "$UA" -o "$rmm.part" "https://data.nist.gov/rmm/records?@id=ark:/88434/mds11dn8h01j"
mv "$rmm.part" "$rmm"
python3 -I - "$RECIPE_DIR/scripts" "$rmm" <<'PY'
import json, sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
from pathlib import Path
import ambench18_lib as L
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
rows = L.load_members(Path(sys.argv[1]).parent)
if len(rows) < L.MIN_LAYERS:
    raise SystemExit(f"members.tsv lists only {len(rows)} layers")
for row in rows:
    c = comps.get(row["zip"])
    if c is None:
        raise SystemExit(f"{row['zip']} not listed in the RMM record")
    h = (c.get("checksum") or {}).get("hash")
    if int(c.get("size") or -1) != row["zip_size"] or h != row["zip_sha256"] or c.get("downloadURL") != f"{L.DS_BASE}/{row['zip']}":
        raise SystemExit(f"{row['zip']} differs from pin: size={c.get('size')} sha256={h} url={c.get('downloadURL')}")
c = comps.get(L.MATFUN_NAME)
if c is None or int(c.get("size") or -1) != L.MATFUN_SIZE or (c.get("checksum") or {}).get("hash") != L.MATFUN_SHA256:
    raise SystemExit("MATLAB functions.zip component differs from pin")
print(f"license_check=ok {r.get('license')} accessLevel={r.get('accessLevel')} version={r.get('version')} "
      f"doi={r.get('doi')} pinned_zips={len(rows)}")
PY

# 2. MATLAB helper functions (4,890 bytes, sha256 pinned): unit/zero semantics.
mf="$DOWNLOAD_DIR/MATLAB_functions.zip"
if [ ! -f "$mf" ] || [ "$(sha256sum "$mf" | cut -d' ' -f1)" != "6abbee23623b91e2aeaad05e2a22653c3b0dd432f1bc3a62efb2e2ac6880f34b" ]; then
  curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --max-filesize 100000 \
    -A "$UA" -o "$mf.part" "$BASE/MATLAB%20functions.zip"
  got="$(sha256sum "$mf.part" | cut -d' ' -f1)"
  if [ "$got" != "6abbee23623b91e2aeaad05e2a22653c3b0dd432f1bc3a62efb2e2ac6880f34b" ]; then
    echo "FATAL: MATLAB functions.zip sha256 $got differs from pin" >&2; exit 1
  fi
  mv "$mf.part" "$mf"
fi
python3 -I - "$mf" <<'PY'
import sys, zipfile
z = zipfile.ZipFile(sys.argv[1])
src = z.read("ConvertToTrueTemp.m").decode("latin-1")
vid = z.read("MakeRadiantTempThermalVideo.m").decode("latin-1")
for needle in ("points that were not measurable", 'temperature of "0" are still "0"', "double(RadiantTemp)+273.15"):
    if needle not in src:
        raise SystemExit(f"ConvertToTrueTemp.m no longer contains {needle!r}")
if "Radiant temperature (\\circC)" not in vid:
    raise SystemExit("MakeRadiantTempThermalVideo.m no longer labels radiant temperature in degC")
print("semantics_check=ok (radiant temperature degC; 0 = not measurable)")
PY

# 3. One Range request per selected layer .mat member (exact local-record
#    byte range). --max-filesize rejects servers that ignore Range and send
#    the whole zip (HTTP 200); the received length must equal the range.
n_ok=0; n_cached=0
while IFS=$'\t' read -r build layer region zip zip_size zip_sha member rs re csize usize crc; do
  [ "$build" = "build" ] && continue
  out="$REC_DIR/b${build}_l$(printf %03d "$layer").zrec"
  want=$((re - rs + 1))
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$want" ]; then
    n_cached=$((n_cached + 1)); continue
  fi
  attempt=0
  while :; do
    attempt=$((attempt + 1))
    rm -f "$out.part"
    if curl -fL -sS -A "$UA" --retry 5 --retry-delay 5 --connect-timeout 30 \
         --speed-limit 1024 --speed-time 120 --max-filesize $((want + 64)) \
         -r "$rs-$re" -o "$out.part" "$BASE/$zip" \
       && [ "$(stat -c %s "$out.part")" = "$want" ]; then
      mv "$out.part" "$out"; n_ok=$((n_ok + 1)); break
    fi
    echo "WARN: attempt $attempt for $member ($zip bytes $rs-$re) failed or wrong length" >&2
    if [ "$attempt" -ge 6 ]; then
      echo "FATAL: could not fetch $member after $attempt attempts" >&2; exit 1
    fi
    sleep $((attempt * 5))
  done
done < "$RECIPE_DIR/scripts/members.tsv"
echo "range_fetch=ok fetched=$n_ok cached=$n_cached"

# 4. Semantic check of every record: local header names the pinned member,
#    raw deflate inflates to the pinned size with the pinned CRC32, and the
#    result is a little-endian MATLAB 5.0 or 7.3 MAT-file. Bad records are
#    moved aside (.bad) so a re-run refetches them.
python3 -I - "$RECIPE_DIR" "$REC_DIR" <<'PY'
import sys
from pathlib import Path
sys.dont_write_bytecode = True
recipe, rec_dir = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(recipe / "scripts"))
import ambench18_lib as L
bad, fmts, total = [], {}, 0
for row in L.load_members(recipe):
    p = rec_dir / f"b{row['build']}_l{row['layer']:03d}.zrec"
    raw = p.read_bytes()
    total += len(raw)
    try:
        mat = L.inflate_zip_record(raw, row)
        head = mat[:19]
        if head not in (b"MATLAB 5.0 MAT-file", b"MATLAB 7.3 MAT-file") or mat[126:128] != b"IM":
            raise ValueError(f"unexpected MAT header {mat[:24]!r}")
        fmts[head.decode()] = fmts.get(head.decode(), 0) + 1
    except Exception as exc:
        p.rename(p.with_suffix(".zrec.bad"))
        bad.append(f"{row['member']}: {exc}")
if bad:
    raise SystemExit("FATAL: invalid records (moved aside, re-run to refetch):\n  " + "\n  ".join(bad))
print(f"semantic_check=ok records={sum(fmts.values())} bytes={total} formats={fmts}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
