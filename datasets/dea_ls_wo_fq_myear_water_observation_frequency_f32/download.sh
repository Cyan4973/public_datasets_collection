#!/usr/bin/env bash
# Download the 24 pinned DEA Water Observations Statistics multi-year summary
# tiles (ga_ls_wo_fq_myear_3, dataset version 1.6.0, period 1986--P35Y,
# maturity "final") listed in sources.tsv from the public anonymous AWS Open
# Data bucket dea-public-data: for each tile the *_frequency.tif COG, the
# per-dataset .sha1 sidecar and the per-dataset stac-item.json.
# count_wet / count_clear are not fetched. No live listing: URLs, sizes and
# SHA-1 are pinned in sources.tsv; scripts/discover.sh + scripts/select_plan.py
# document how the tiles were screened and chosen (screen.tsv).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="dea_ls_wo_fq_myear_water_observation_frequency_f32"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
mkdir -p "$LOG_DIR" "$DOWNLOAD_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

UA="openzl-public-datasets/1.0 ($DATASET_ID)"
EXPECTED_TILES=24
EXPECTED_TIF_BYTES=824182244

# ---- validate the pinned plan before any network access -------------------
python3 -I -B - "$SOURCES" "$EXPECTED_TILES" "$EXPECTED_TIF_BYTES" <<'PY'
import csv, re, sys
path, n_expected, bytes_expected = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
rows = list(csv.DictReader(open(path, encoding="utf-8", newline=""), delimiter="\t"))
assert len(rows) == n_expected, f"plan rows {len(rows)} != {n_expected}"
assert sum(int(r["size"]) for r in rows) == bytes_expected, "plan byte total mismatch"
assert len({r["tile"] for r in rows}) == n_expected, "duplicate tile"
for r in rows:
    m = re.fullmatch(r"x(\d\d)y(\d\d)", r["tile"])
    assert m, r["tile"]
    x, y = m.groups()
    want = (f"https://dea-public-data.s3.ap-southeast-2.amazonaws.com/derivative/ga_ls_wo_fq_myear_3/1-6-0/"
            f"x{x}/y{y}/1986--P35Y/ga_ls_wo_fq_myear_3_x{x}y{y}_1986--P35Y_final_frequency.tif")
    assert r["url"] == want, f"unexpected URL for {r['tile']}: {r['url']}"
    assert re.fullmatch(r"[0-9a-f]{40}", r["sha1"]), r["tile"]
    assert 20_000_000 < int(r["size"]) < 45_000_000, r["tile"]
    assert int(r["min_tile_bytes"]) >= 900_000 and float(r["ov_nan"]) <= 0.02 and float(r["ov_dry"]) >= 0.05, r["tile"]
print(f"plan_ok tiles={len(rows)} tif_bytes={bytes_expected}")
PY

fetch() {
  # fetch URL OUT SIZE  (SIZE empty -> small metadata file, no resume)
  local url="$1" out="$2" size="$3" part="$2.part" attempt
  if [ -z "$size" ]; then
    curl -fsSL --retry 10 --retry-delay 5 --connect-timeout 30 --max-time 300 -A "$UA" -o "$part" "$url"
    mv "$part" "$out"
    return 0
  fi
  for attempt in 1 2 3 4; do
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" = "$size" ]; then break; fi
    echo "fetch $(basename "$out") attempt=$attempt bytes=$size"
    if curl -fsSL -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        --connect-timeout 30 -A "$UA" -o "$part" "$url"; then
      [ "$(stat -c %s "$part")" = "$size" ] && break
      echo "WARN: size mismatch for $out: got $(stat -c %s "$part") want $size" >&2
      if [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
    else
      echo "WARN: curl failed for $url (attempt $attempt); resuming" >&2
    fi
    sleep $((attempt * 10))
  done
  [ -f "$part" ] && [ "$(stat -c %s "$part")" = "$size" ] || { echo "FATAL: could not fetch $url" >&2; exit 1; }
  mv "$part" "$out"
}

tif_ok() {
  # tif_ok PATH SIZE SHA1 -> 0 when size, SHA-1 and TIFF magic all match
  local path="$1" size="$2" sha="$3"
  [ -f "$path" ] || return 1
  [ "$(stat -c %s "$path")" = "$size" ] || return 1
  [ "$(od -An -tx1 -N4 "$path" | tr -d ' \n')" = "49492a00" ] || return 1
  [ "$(sha1sum "$path" | cut -d ' ' -f1)" = "$sha" ] || return 1
}

fetched=0
cached=0
while IFS=$'\t' read -r tile url size sha1 etag ifd0 mintile ovnan ovwet ovdry ovmean; do
  [ "$tile" != "tile" ] || continue
  tdir="$DOWNLOAD_DIR/$tile"
  mkdir -p "$tdir"
  name="$(basename "$url")"
  stem="${url%_frequency.tif}"
  sbase="$(basename "$stem")"
  for meta in sha1 stac-item.json; do
    if [ "${FORCE_DOWNLOAD:-0}" = "1" ] || [ ! -s "$tdir/$sbase.$meta" ]; then
      fetch "$stem.$meta" "$tdir/$sbase.$meta" ""
    fi
  done
  # the producer's .sha1 sidecar must list the same digest as the pinned plan
  side="$(awk -v f="$name" '$2 == f {print $1}' "$tdir/$sbase.sha1")"
  [ "$side" = "$sha1" ] || { echo "FATAL: sidecar SHA-1 for $name is '$side', plan has $sha1" >&2; exit 1; }
  # and the STAC item we fetched must match its sidecar digest too
  side_item="$(awk -v f="$sbase.stac-item.json" '$2 == f {print $1}' "$tdir/$sbase.sha1")"
  [ "$side_item" = "$(sha1sum "$tdir/$sbase.stac-item.json" | cut -d ' ' -f1)" ] || {
    echo "FATAL: $sbase.stac-item.json does not match its sidecar SHA-1" >&2; rm -f "$tdir/$sbase.stac-item.json"; exit 1; }
  out="$tdir/$name"
  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && tif_ok "$out" "$size" "$sha1"; then
    cached=$((cached + 1)); echo "cache_hit $tile bytes=$size"; continue
  fi
  rm -f "$out"
  fetch "$url" "$out" "$size"
  if ! tif_ok "$out" "$size" "$sha1"; then
    echo "FATAL: $name failed size/SHA-1/TIFF-magic validation" >&2
    rm -f "$out"; exit 1
  fi
  fetched=$((fetched + 1))
done < "$SOURCES"
echo "transfer_done fetched=$fetched cached=$cached"

# ---- semantic validation: STAC item metadata and exact TIFF layout --------
python3 -I -B - "$RECIPE_DIR/scripts" "$SOURCES" "$DOWNLOAD_DIR" <<'PY'
import csv, json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import wofs_cog
rows = list(csv.DictReader(open(sys.argv[2], encoding="utf-8", newline=""), delimiter="\t"))
root = Path(sys.argv[3])
records, total = [], 0
for r in rows:
    tdir = root / r["tile"]
    name = os.path.basename(r["url"])
    sbase = name[: -len("_frequency.tif")]
    item = json.loads((tdir / f"{sbase}.stac-item.json").read_text(encoding="utf-8"))
    p = item["properties"]
    want = {"odc:product": "ga_ls_wo_fq_myear_3", "odc:dataset_version": "1.6.0", "dea:dataset_maturity": "final",
            "odc:region_code": r["tile"], "odc:product_family": "wo", "start_datetime": "1986-01-01T00:00:00Z",
            "end_datetime": "2020-12-31T23:59:59.999999Z"}
    for k, v in want.items():
        if p.get(k) != v:
            raise SystemExit(f"{r['tile']}: STAC {k}={p.get(k)!r}, expected {v!r}")
    asset = item["assets"]["frequency"]
    if asset.get("href") != name or list(asset.get("proj:shape", [])) != [3200, 3200]:
        raise SystemExit(f"{r['tile']}: STAC frequency asset {asset.get('href')} {asset.get('proj:shape')}")
    path = tdir / name
    lay = wofs_cog.layout(path.read_bytes())  # raises on any unexpected layout
    if (lay["width"], lay["height"], lay["tile"]) != (3200, 3200, 800) or sum(lay["counts"]) != int(r["ifd0_bytes"]):
        raise SystemExit(f"{name}: IFD0 layout differs from the plan")
    total += path.stat().st_size
    records.append({"file": name, "bytes": path.stat().st_size, "sha1": r["sha1"], "ifd0_bytes": sum(lay["counts"])})
if total != sum(int(r["size"]) for r in rows):
    raise SystemExit("downloaded byte total differs from plan")
(root / "download_inventory.json").write_text(json.dumps({"dataset_id": "dea_ls_wo_fq_myear_water_observation_frequency_f32",
    "files": len(records), "tif_bytes": total, "records": records}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(f"semantic_validation=ok files={len(records)} tif_bytes={total}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
