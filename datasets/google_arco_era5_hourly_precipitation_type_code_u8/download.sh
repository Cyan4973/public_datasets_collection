#!/usr/bin/env bash
# Fetch the pinned ARCO-ERA5 Zarr v2 objects for the ptype recipe:
#   - consolidated metadata (.zmetadata; rewritten daily, so validated by content, not hash)
#   - the CDS catalogue record for reanalysis-era5-single-levels (licence evidence)
#   - 206 precipitation_type chunks [1,721,1440] at a 3,701-hour stride from 1940-01-02T00
#   - 12 time-coordinate chunks and the latitude/longitude coordinate chunks
# Every Zarr object is pinned by size and GCS MD5 in chunk_plan.tsv; anything else fails.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="google_arco_era5_hourly_precipitation_type_code_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR/zarr" "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

BASE_URL="https://storage.googleapis.com/gcp-public-data-arco-era5/ar/full_37-1h-0p25deg-chunk-1.zarr-v3"
CDS_URL="https://cds.climate.copernicus.eu/api/catalogue/v1/collections/reanalysis-era5-single-levels"
PLAN="$RECIPE_DIR/chunk_plan.tsv"
EXPECTED_PLAN_SHA256="86fb1da0ae82a49c6cdaf1900ade1439f8adc8279af5648cb8f970c8a6bf22ae"
UA="openzl-public-datasets-arco-era5-ptype/1.0"
JOBS="${ARCO_DOWNLOAD_JOBS:-8}"

if [[ "$(sha256sum "$PLAN" | awk '{print $1}')" != "$EXPECTED_PLAN_SHA256" ]]; then
  echo "FATAL: chunk_plan.tsv does not match the pinned plan hash" >&2
  exit 1
fi

# Small metadata objects: always refreshed (both are small and the zmetadata changes daily).
curl --globoff -fsSL --retry 5 --retry-delay 3 --retry-all-errors --max-time 300 \
  --max-filesize 5000000 --user-agent "$UA" \
  -o "$DOWNLOAD_DIR/zmetadata.json.part" "$BASE_URL/.zmetadata"
mv "$DOWNLOAD_DIR/zmetadata.json.part" "$DOWNLOAD_DIR/zmetadata.json"
curl --globoff -fsSL --retry 5 --retry-delay 3 --retry-all-errors --max-time 300 \
  --max-filesize 5000000 --user-agent "$UA" \
  -o "$DOWNLOAD_DIR/cds_catalogue_era5_single_levels.json.part" "$CDS_URL"
mv "$DOWNLOAD_DIR/cds_catalogue_era5_single_levels.json.part" \
   "$DOWNLOAD_DIR/cds_catalogue_era5_single_levels.json"
echo "zmetadata sha256=$(sha256sum "$DOWNLOAD_DIR/zmetadata.json" | awk '{print $1}')"

export DOWNLOAD_DIR PLAN BASE_URL UA JOBS
python3 -I - <<'PY'
import base64
import csv
import hashlib
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

dl = Path(os.environ["DOWNLOAD_DIR"])
base = os.environ["BASE_URL"]
ua = os.environ["UA"]
jobs = int(os.environ["JOBS"])
if not 1 <= jobs <= 32:
    raise SystemExit("ARCO_DOWNLOAD_JOBS must be 1..32")

# ---- semantic validation of the consolidated metadata
meta = json.loads((dl / "zmetadata.json").read_text(encoding="utf-8"))["metadata"]
attrs = meta[".zattrs"]
if attrs.get("valid_time_start") != "1940-01-01":
    raise SystemExit(f"unexpected valid_time_start {attrs.get('valid_time_start')}")
if str(attrs.get("valid_time_stop", "")) < "2026-07-21":
    raise SystemExit(f"valid_time_stop {attrs.get('valid_time_stop')} precedes the last planned hour")
za = meta["precipitation_type/.zarray"]
zt = meta["precipitation_type/.zattrs"]
expect = {"chunks": [1, 721, 1440], "dtype": "<f4", "fill_value": "NaN", "filters": None,
          "order": "C", "zarr_format": 2}
for k, v in expect.items():
    if za.get(k) != v:
        raise SystemExit(f"precipitation_type .zarray {k}={za.get(k)!r}, expected {v!r}")
comp = za.get("compressor") or {}
if (comp.get("id"), comp.get("cname"), comp.get("shuffle")) != ("blosc", "lz4", 1):
    raise SystemExit(f"unexpected compressor {comp}")
if za["shape"][1:] != [721, 1440] or za["shape"][0] < 1111056:
    raise SystemExit(f"unexpected shape {za['shape']}")
if zt.get("_ARRAY_DIMENSIONS") != ["time", "latitude", "longitude"] or zt.get("short_name") != "ptype" \
        or zt.get("units") != "code table (4.201)":
    raise SystemExit(f"unexpected precipitation_type attrs {zt}")
tz = meta["time/.zarray"]
if tz.get("chunks") != [67706] or tz.get("dtype") != "<i8" \
        or meta["time/.zattrs"].get("units") != "hours since 1900-01-01 00:00:00":
    raise SystemExit("unexpected time coordinate metadata")
for c, n in (("latitude", 721), ("longitude", 1440)):
    if meta[f"{c}/.zarray"].get("shape") != [n] or meta[f"{c}/.zarray"].get("dtype") != "<f4":
        raise SystemExit(f"unexpected {c} metadata")
print(f"zmetadata ok valid_time_stop={attrs['valid_time_stop']} "
      f"valid_time_stop_era5t={attrs.get('valid_time_stop_era5t')} last_updated={attrs.get('last_updated')}")

cds = json.loads((dl / "cds_catalogue_era5_single_levels.json").read_text(encoding="utf-8"))
if cds.get("license") != "CC-BY-4.0" or cds.get("id") != "reanalysis-era5-single-levels":
    raise SystemExit(f"CDS catalogue licence changed: {cds.get('license')!r}")
print("cds catalogue licence=CC-BY-4.0 doi=%s" % cds.get("sci:doi"))

# ---- pinned Zarr objects
rows = list(csv.DictReader(open(os.environ["PLAN"], encoding="utf-8", newline=""), delimiter="\t"))
kinds = {}
for r in rows:
    kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
if kinds != {"precipitation_type": 206, "time": 12, "latitude": 1, "longitude": 1}:
    raise SystemExit(f"unexpected plan composition {kinds}")


def md5(p: Path) -> str:
    h = hashlib.md5()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def fetch(r):
    size = int(r["size_bytes"])
    out = dl / "zarr" / r["kind"] / r["key"]
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.is_file() and out.stat().st_size == size and md5(out) == r["md5_hex"]:
        return r, "cache_hit"
    part = out.with_name(out.name + ".part")
    url = f"{base}/{r['kind']}/{r['key']}"
    for attempt in (1, 2):
        if part.exists() and part.stat().st_size >= size:
            # complete (or oversized) leftover .part: never resume past the end (HTTP 416)
            if part.stat().st_size == size and md5(part) == r["md5_hex"]:
                part.replace(out)
                return r, "resumed_complete"
            part.unlink()
        cp = subprocess.run(
            ["curl", "--globoff", "-fL", "-sS", "-C", "-", "--retry", "10", "--retry-delay", "5",
             "--retry-all-errors", "--connect-timeout", "30", "--speed-limit", "1024",
             "--speed-time", "120", "--user-agent", ua, "-o", str(part), url],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        ok = cp.returncode == 0 and part.is_file() and part.stat().st_size == size and md5(part) == r["md5_hex"]
        if ok:
            # Blosc header sanity: cbytes must equal object size (rejects HTML/error bodies)
            head = part.read_bytes()[:16]
            if len(head) == 16 and int.from_bytes(head[12:16], "little") == size:
                part.replace(out)
                return r, "fetched"
            raise RuntimeError(f"{url}: payload is not a Blosc frame of the pinned size")
        part.unlink(missing_ok=True)
        err = cp.stderr.decode("utf-8", "replace").strip()
        if attempt == 2:
            raise RuntimeError(f"{url}: download/identity failure (rc={cp.returncode}) {err}")


total = 0
with ThreadPoolExecutor(max_workers=jobs) as pool:
    futs = [pool.submit(fetch, r) for r in rows]
    for n, fut in enumerate(as_completed(futs), 1):
        r, status = fut.result()
        total += int(r["size_bytes"])
        if status == "fetched" or n % 50 == 0 or n == len(rows):
            print(f"{status} {r['kind']}/{r['key']} bytes={r['size_bytes']} progress={n}/{len(rows)}")
print(f"zarr objects ok count={len(rows)} bytes={total}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
