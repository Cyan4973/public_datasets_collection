#!/usr/bin/env bash
# Download the 5 pinned DEA Landsat Fractional Cover Collection 3 (ga_ls_fc_3,
# dataset version 2.5.1, Landsat-8 OLI, maturity "final") scenes listed in
# sources.tsv from the public anonymous AWS Open Data bucket dea-public-data:
# for each scene the PV, NPV and BS GeoTIFFs (UE is not fetched), the per-
# dataset .sha1 sidecar and the per-dataset stac-item.json.
# No live STAC search: titles, URLs, sizes and SHA-1 are pinned in
# sources.tsv; scripts/discover.sh + scripts/select_plan.py document how the
# scenes were chosen.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="dea_ls_fractional_cover_pv_npv_bs_u8"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
mkdir -p "$LOG_DIR" "$DOWNLOAD_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

UA="openzl-public-datasets/1.0 ($DATASET_ID)"
EXPECTED_SCENES=5
EXPECTED_TIF_BYTES=347896106

# ---- validate the pinned plan before any network access -------------------
python3 -I -B - "$SOURCES" "$EXPECTED_SCENES" "$EXPECTED_TIF_BYTES" <<'PY'
import csv, re, sys
path, n_expected, bytes_expected = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
rows = list(csv.DictReader(open(path, encoding="utf-8", newline=""), delimiter="\t"))
assert len(rows) == n_expected, f"plan rows {len(rows)} != {n_expected}"
assert sum(int(r[f"{b}_size"]) for r in rows for b in ("pv", "npv", "bs")) == bytes_expected, "plan byte total mismatch"
assert len({r["region_code"] for r in rows}) == n_expected, "duplicate path/row"
assert len({r["region"] for r in rows}) == n_expected, "duplicate selection region"
for r in rows:
    m = re.fullmatch(r"ga_ls_fc_3_(\d{3})(\d{3})_(\d{4})-(\d\d)-(\d\d)_final", r["title"])
    assert m, r["title"]
    path_, row_, y, mo, d = m.groups()
    assert r["region_code"] == path_ + row_, r["title"]
    want = (f"https://dea-public-data.s3.ap-southeast-2.amazonaws.com/derivative/ga_ls_fc_3/2-5-1/"
            f"{path_}/{row_}/{y}/{mo}/{d}/{r['title']}")
    assert r["base_url"] == want, f"unexpected URL for {r['title']}: {r['base_url']}"
    for b in ("pv", "npv", "bs"):
        assert re.fullmatch(r"[0-9a-f]{40}", r[f"{b}_sha1"]), (r["title"], b)
        assert 5_000_000 < int(r[f"{b}_size"]) < 60_000_000, (r["title"], b)
    assert float(r["overview_nodata_share"]) <= 0.45 and float(r["cloud_cover"]) < 2 and float(r["fmask_water"]) < 1
print(f"plan_ok scenes={len(rows)} tif_bytes={bytes_expected}")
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
while IFS=$'\t' read -r region title datetime region_code cloud water ovnd height width \
    pv_size pv_sha1 npv_size npv_sha1 bs_size bs_sha1 base_url; do
  [ "$region" != "region" ] || continue
  sdir="$DOWNLOAD_DIR/$title"
  mkdir -p "$sdir"
  for meta in sha1 stac-item.json; do
    if [ "${FORCE_DOWNLOAD:-0}" = "1" ] || [ ! -s "$sdir/$title.$meta" ]; then
      fetch "$base_url.$meta" "$sdir/$title.$meta" ""
    fi
  done
  for band in pv npv bs; do
    case "$band" in
      pv) size="$pv_size"; sha="$pv_sha1" ;;
      npv) size="$npv_size"; sha="$npv_sha1" ;;
      bs) size="$bs_size"; sha="$bs_sha1" ;;
    esac
    out="$sdir/${title}_${band}.tif"
    # the producer's .sha1 sidecar must list the same digest as the pinned plan
    side="$(awk -v f="${title}_${band}.tif" '$2 == f {print $1}' "$sdir/$title.sha1")"
    [ "$side" = "$sha" ] || { echo "FATAL: sidecar SHA-1 for ${title}_${band}.tif is '$side', plan has $sha" >&2; exit 1; }
    if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && tif_ok "$out" "$size" "$sha"; then
      cached=$((cached + 1)); echo "cache_hit $title band=$band bytes=$size"; continue
    fi
    rm -f "$out"
    fetch "${base_url}_${band}.tif" "$out" "$size"
    if ! tif_ok "$out" "$size" "$sha"; then
      echo "FATAL: ${title}_${band}.tif failed size/SHA-1/TIFF-magic validation" >&2
      rm -f "$out"; exit 1
    fi
    fetched=$((fetched + 1))
  done
done < "$SOURCES"
echo "transfer_done fetched=$fetched cached=$cached"

# ---- semantic validation: STAC item metadata and exact TIFF layout --------
python3 -I -B - "$RECIPE_DIR/scripts" "$SOURCES" "$DOWNLOAD_DIR" <<'PY'
import csv, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import fc_cog
rows = list(csv.DictReader(open(sys.argv[2], encoding="utf-8", newline=""), delimiter="\t"))
root = Path(sys.argv[3])
records, total = [], 0
for r in rows:
    sdir = root / r["title"]
    item = json.loads((sdir / f"{r['title']}.stac-item.json").read_text(encoding="utf-8"))
    p = item["properties"]
    want = {"platform": "landsat-8", "odc:dataset_version": "2.5.1", "dea:dataset_maturity": "final",
            "odc:region_code": r["region_code"], "odc:product_family": "fc"}
    for k, v in want.items():
        if p.get(k) != v:
            raise SystemExit(f"{r['title']}: STAC {k}={p.get(k)!r}, expected {v!r}")
    if list(p["proj:shape"]) != [int(r["height"]), int(r["width"])]:
        raise SystemExit(f"{r['title']}: STAC proj:shape {p['proj:shape']} != plan")
    for band in ("pv", "npv", "bs"):
        path = sdir / f"{r['title']}_{band}.tif"
        lay = fc_cog.layout(path.read_bytes())  # raises on any unexpected layout
        if (lay["width"], lay["height"]) != (int(r["width"]), int(r["height"])):
            raise SystemExit(f"{path.name}: TIFF size {lay['width']}x{lay['height']} != plan")
        total += path.stat().st_size
        records.append({"file": path.name, "bytes": path.stat().st_size, "sha1": r[f"{band}_sha1"],
                        "width": lay["width"], "height": lay["height"]})
(root / "download_inventory.json").write_text(json.dumps({"dataset_id": "dea_ls_fractional_cover_pv_npv_bs_u8",
    "files": len(records), "tif_bytes": total, "records": records}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(f"semantic_validation=ok files={len(records)} tif_bytes={total}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
