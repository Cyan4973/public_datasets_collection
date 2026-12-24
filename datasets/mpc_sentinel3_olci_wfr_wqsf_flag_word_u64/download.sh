#!/usr/bin/env bash
# Download 18 pinned Sentinel-3A/3B OLCI OL_2_WFR (Level-2 water, full
# resolution, NT timeliness, EUMETSAT marine centre MAR, processor
# IPF-OL-2 08.01, baseline OL__L2M.004.01.00) wqsf.nc members from the
# Microsoft Planetary Computer collection sentinel-3-olci-wfr-l2-netcdf
# (Copernicus Sentinel data): for each of six water-regime slots the rank-1
# frame and its two documented backups (see discover.sh / README.md).
#
# Only the wqsf.nc member of each SAFE product is fetched (no other bands).
# Network I/O is curl only. Python is used only to parse the anonymous
# Planetary Computer SAS response and to validate the downloaded files (exact
# size, MD5 = STAC file:checksum = Azure Content-MD5, and the HDF5 structure,
# baseline, processor, institution, dtype, shape, filters, chunk count and the
# 57-entry flag table of WQSF via scripts/wqsf.py validate).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_olci_wfr_wqsf_flag_word_u64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
NC_DIR="$DOWNLOAD_DIR/nc"
mkdir -p "$LOG_DIR" "$NC_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
LOG_FILE="$LOG_DIR/download.$RUN_TS.log"
LATEST_LOG="$LOG_DIR/download.latest.log"
exec > >(tee "$LOG_FILE" "$LATEST_LOG") 2>&1

echo "[$(date -Is)] download start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

UA="${PC_UA:-openzl-public-datasets/1.0}"
SAS_ENDPOINT="https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel3euwest/sentinel-3"
VALIDATOR="$RECIPE_DIR/scripts/wqsf.py"
PLAN="$DOWNLOAD_DIR/download_plan.tsv"
EXPECTED_FILES=18
EXPECTED_TOTAL_BYTES=342298480

# Resolved by discover.sh on 2026-12-24 (scripts/select_granules.py): one
# STAC search per slot (slot bbox + window, descending, s3:saline_water >= 50,
# eo:cloud_cover <= 40), then footprint centre inside the slot bbox, NT, href
# _MAR_O_NT_004.SEN3/wqsf.nc, wqsf s3:shape [4090|4091, 4865], ranked by
# (eo:cloud_cover asc, s3:saline_water desc, id); the first three items whose
# 64 KiB header reads OL__L2M.004.01.00 / IPF-OL-2 08.01 are ranks 1..3.
# size_bytes = STAC file:size = blob Content-Length; md5_hex = STAC
# file:checksum = base64-decoded blob Content-MD5 (checked by HEAD).
cat > "$PLAN.tmp" <<'EOF'
slot	item_id	rank	start_utc	absolute_orbit	relative_orbit	saline_water_pct	land_pct	cloud_cover_pct	coastal_pct	inland_water_pct	shape	url	size_bytes	md5_hex
north_pacific_gyre	S3B_OL_2_WFR_20260710T202747_20260710T203047_0179_122_128_2520	1	2026-07-10T20:27:47.255372Z	42750	128	62	1	19	0.004906	0	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/07/10/S3B_OL_2_WFR____20260710T202747_20260710T203047_20260712T020619_0179_122_128_2520_MAR_O_NT_004.SEN3/wqsf.nc	25293976	40be47d3fa88a2d56353f49384838e63
north_pacific_gyre	S3A_OL_2_WFR_20260904T183605_20260904T183905_0179_143_298_2700	2	2026-09-04T18:36:05.153526Z	54941	298	60	0	22	0.006606	0	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/09/04/S3A_OL_2_WFR____20260904T183605_20260904T183905_20260906T004744_0179_143_298_2700_MAR_O_NT_004.SEN3/wqsf.nc	21335887	525cd773f5772fc03fed1289bb3774eb
north_pacific_gyre	S3A_OL_2_WFR_20260903T204015_20260903T204315_0179_143_285_2520	3	2026-09-03T20:40:15.276506Z	54928	285	60	1	23	0.00398	0	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/09/03/S3A_OL_2_WFR____20260903T204015_20260903T204315_20260905T022010_0179_143_285_2520_MAR_O_NT_004.SEN3/wqsf.nc	22864066	ae87bb21bc69874c604989785a234e3f
mediterranean	S3B_OL_2_WFR_20260917T084904_20260917T085204_0179_124_335_2340	1	2026-09-17T08:49:04.392872Z	43727	335	61	31	8	0.006855	0	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/09/17/S3B_OL_2_WFR____20260917T084904_20260917T085204_20260918T125105_0179_124_335_2340_MAR_O_NT_004.SEN3/wqsf.nc	17738740	57659ff5356ada86483d08636958f4b8
mediterranean	S3B_OL_2_WFR_20260921T084520_20260921T084820_0179_125_007_2340	2	2026-09-21T08:45:19.658743Z	43784	7	59	32	10	0.00646	0	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/09/21/S3B_OL_2_WFR____20260921T084520_20260921T084820_20260922T132102_0179_125_007_2340_MAR_O_NT_004.SEN3/wqsf.nc	16893880	9f85259d5095cf88258bc1f3d6e5a305
mediterranean	S3B_OL_2_WFR_20260916T091515_20260916T091815_0179_124_321_2340	3	2026-09-16T09:15:15.326631Z	43713	321	52	38	10	0.007456	0	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/09/16/S3B_OL_2_WFR____20260916T091515_20260916T091815_20260917T132155_0179_124_321_2340_MAR_O_NT_004.SEN3/wqsf.nc	16726235	1f03620b455846dd411abe4fe6fc1458
yellow_east_china_sea	S3B_OL_2_WFR_20261007T014625_20261007T014925_0179_125_231_2340	1	2026-10-07T01:46:25.155734Z	44008	231	63	32	5	0.010777	1	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/10/07/S3B_OL_2_WFR____20261007T014625_20261007T014925_20261008T061635_0179_125_231_2340_MAR_O_NT_004.SEN3/wqsf.nc	15710047	29f8850608ec9224a928932a713e40b9
yellow_east_china_sea	S3A_OL_2_WFR_20260915T015511_20260915T015811_0179_144_060_2340	2	2026-09-15T01:55:11.327725Z	55088	60	52	42	12	0.008948	1	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/09/15/S3A_OL_2_WFR____20260915T015511_20260915T015811_20260916T084621_0179_144_060_2340_MAR_O_NT_004.SEN3/wqsf.nc	14891603	12866c4dc67c124ebeb5f888b774b112
yellow_east_china_sea	S3A_OL_2_WFR_20261028T014011_20261028T014311_0179_145_288_2340	3	2026-10-28T01:40:10.740799Z	55701	288	57	28	15	0.010528	0	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/10/28/S3A_OL_2_WFR____20261028T014011_20261028T014311_20261029T075226_0179_145_288_2340_MAR_O_NT_004.SEN3/wqsf.nc	19845875	1e595714fc7b4d483c73a3b3a3a7b91c
amazon_plume	S3B_OL_2_WFR_20260924T123844_20260924T124144_0180_125_052_2880	1	2026-09-24T12:38:44.105258Z	43829	52	72	0	11	0.006093	0	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/09/24/S3B_OL_2_WFR____20260924T123844_20260924T124144_20260925T182811_0180_125_052_2880_MAR_O_NT_004.SEN3/wqsf.nc	23526208	c47b9812867d63a06b630422f8455586
amazon_plume	S3B_OL_2_WFR_20260927T130111_20260927T130411_0179_125_095_2880	2	2026-09-27T13:01:10.536503Z	43872	95	56	20	12	0.008008	0	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/09/27/S3B_OL_2_WFR____20260927T130111_20260927T130411_20260928T182029_0179_125_095_2880_MAR_O_NT_004.SEN3/wqsf.nc	19885251	4e91416d2f694701255f56462d32d34a
amazon_plume	S3B_OL_2_WFR_20261001T125726_20261001T130026_0179_125_152_2880	3	2026-10-01T12:57:26.470154Z	43929	152	61	14	14	0.007928	0	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/10/01/S3B_OL_2_WFR____20261001T125726_20261001T130026_20261002T184020_0179_125_152_2880_MAR_O_NT_004.SEN3/wqsf.nc	20862402	742feb39a790419eabd4459a4765e019
arabian_sea_gulfs	S3A_OL_2_WFR_20261011T054920_20261011T055220_0180_145_048_2700	1	2026-10-11T05:49:20.462354Z	55461	48	79	2	6	0.002262	0	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/10/11/S3A_OL_2_WFR____20261011T054920_20261011T055220_20261012T104702_0180_145_048_2700_MAR_O_NT_004.SEN3/wqsf.nc	20746061	0f0375c4e57e83a4796c1676b9fb8b13
arabian_sea_gulfs	S3B_OL_2_WFR_20261017T055532_20261017T055832_0180_125_376_2700	2	2026-10-17T05:55:31.531246Z	44153	376	79	6	7	0.002449	0	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/10/17/S3B_OL_2_WFR____20261017T055532_20261017T055832_20261018T112727_0180_125_376_2700_MAR_O_NT_004.SEN3/wqsf.nc	19331892	7a634686a81310ea8c6a68e6e2b4518b
arabian_sea_gulfs	S3B_OL_2_WFR_20261009T060301_20261009T060601_0180_125_262_2700	3	2026-10-09T06:03:01.069758Z	44039	262	57	11	18	0.002842	0	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/10/09/S3B_OL_2_WFR____20261009T060301_20261009T060601_20261010T113619_0180_125_262_2700_MAR_O_NT_004.SEN3/wqsf.nc	16974034	bac8caf51bba30c7e848057b22367984
patagonian_shelf	S3B_OL_2_WFR_20261109T125812_20261109T130112_0179_126_323_3600	1	2026-11-09T12:58:12.435931Z	44485	323	69	27	2	0.006215	0	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/11/09/S3B_OL_2_WFR____20261109T125812_20261109T130112_20261110T182252_0179_126_323_3600_MAR_O_NT_004.SEN3/wqsf.nc	16529306	e530b11c1446c5b33042df19e76d7f82
patagonian_shelf	S3B_OL_2_WFR_20261112T132339_20261112T132639_0179_126_366_3780	2	2026-11-12T13:23:39.214931Z	44528	366	59	37	14	0.007519	1	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/11/12/S3B_OL_2_WFR____20261112T132339_20261112T132639_20261113T174342_0179_126_366_3780_MAR_O_NT_004.SEN3/wqsf.nc	16428011	8e3b95918c01ebf844802870b6301abb
patagonian_shelf	S3A_OL_2_WFR_20261106T131727_20261106T132027_0179_146_038_3780	3	2026-11-06T13:17:27.179205Z	55836	38	51	31	27	0.007403	1	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2026/11/06/S3A_OL_2_WFR____20261106T131727_20261106T132027_20261107T184124_0179_146_038_3780_MAR_O_NT_004.SEN3/wqsf.nc	16715006	1d3c4d62fc76cb828f5f64d5b8dd8f7d
EOF
mv "$PLAN.tmp" "$PLAN"

python3 - "$PLAN" "$EXPECTED_FILES" "$EXPECTED_TOTAL_BYTES" <<'PY'
import csv, re, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8"), delimiter="\t"))
if len(rows) != int(sys.argv[2]):
    raise SystemExit(f"FATAL: plan has {len(rows)} rows, expected {sys.argv[2]}")
if len({r["item_id"] for r in rows}) != len(rows) or len({r["url"] for r in rows}) != len(rows):
    raise SystemExit("FATAL: duplicate item or url in plan")
if len({(r["slot"], r["rank"]) for r in rows}) != len(rows) or {r["rank"] for r in rows} != {"1", "2", "3"}:
    raise SystemExit("FATAL: plan must hold exactly ranks 1..3 per slot")
for r in rows:
    if not re.fullmatch(r"[0-9a-f]{32}", r["md5_hex"]) or not re.fullmatch(
            r"https://sentinel3euwest\.blob\.core\.windows\.net/sentinel-3/OLCI/OL_2_WFR___/.+/S3[AB]_OL_2_WFR____.+_MAR_O_NT_004\.SEN3/wqsf\.nc",
            r["url"]) or r["shape"] not in ("4090x4865", "4091x4865"):
        raise SystemExit(f"FATAL: malformed plan row {r['item_id']}")
total = sum(int(r["size_bytes"]) for r in rows)
if total != int(sys.argv[3]):
    raise SystemExit(f"FATAL: plan bytes {total} != {sys.argv[3]}")
print(f"plan ok rows={len(rows)} bytes={total}")
PY

fsize() {
  if [ -f "$1" ]; then wc -c < "$1" | tr -d ' '; else echo 0; fi
}

# valid_nc <file> <size> <md5_hex> <product_name>
valid_nc() {
  local path="$1" size="$2" md5="$3" product="$4" actual
  actual="$(fsize "$path")"
  if [ "$actual" != "$size" ]; then
    echo "size mismatch path=$path bytes=$actual expected=$size" >&2
    return 1
  fi
  actual="$(md5sum "$path" | cut -d' ' -f1)"
  if [ "$actual" != "$md5" ]; then
    echo "md5 mismatch path=$path md5=$actual expected=$md5" >&2
    return 1
  fi
  python3 "$VALIDATOR" validate "$path" "$product" > "$path.validation.json"
}

SAS_QS=""
get_sas() {
  # Anonymous, short-lived read SAS for the public sentinel-3 container; no
  # account, key, or login is involved. Never logged.
  local response
  response="$(curl --globoff -fsSL --retry 5 --retry-all-errors --retry-delay 3 \
    --connect-timeout 30 --max-time 60 -A "$UA" "$SAS_ENDPOINT")"
  SAS_QS="$(printf '%s' "$response" | python3 -c '
import json, sys
doc = json.load(sys.stdin)
value = str(doc.get("token", "")).lstrip("?")
if not value or "sig=" not in value:
    raise SystemExit("Planetary Computer SAS response has no signature")
print(value)
')"
  echo "sas_ok container=sentinel3euwest/sentinel-3 expiry=$(printf '%s' "$response" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("msft:expiry",""))')"
}

downloaded=0
while IFS=$'\t' read -r slot item rank start aorb rorb saline land cloud coastal inland shape url size md5; do
  [ "$item" != "item_id" ] || continue
  out="$NC_DIR/$item.nc"
  sen3="${url%/*}"
  product="${sen3##*/}"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] && valid_nc "$out" "$size" "$md5" "$product"; then
    echo "cache_hit slot=$slot rank=$rank item=$item bytes=$size"
    downloaded=$((downloaded + 1))
    continue
  fi
  rm -f "$out" "$out.validation.json"
  if [ -z "$SAS_QS" ]; then
    get_sas
  fi
  part="$out.part"
  if [ "$(fsize "$part")" -gt "$size" ]; then
    echo "discarding oversized partial file $part"
    rm -f "$part"
  fi
  echo "fetch slot=$slot rank=$rank item=$item start=$start bytes=$size resume_from=$(fsize "$part")"
  attempt=1
  until [ "$(fsize "$part")" = "$size" ] || \
      curl --globoff -fsSL -C - --retry 10 --retry-all-errors --retry-delay 5 \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 -A "$UA" \
      -o "$part" "${url}?${SAS_QS}" < /dev/null; do
    if [ "$attempt" -ge 4 ]; then
      echo "FATAL: curl failed repeatedly for item=$item" >&2
      exit 1
    fi
    attempt=$((attempt + 1))
    echo "retrying item=$item with a fresh SAS (attempt $attempt)"
    get_sas
    sleep 5
  done
  if ! valid_nc "$part" "$size" "$md5" "$product"; then
    echo "FATAL: downloaded payload failed validation item=$item" >&2
    rm -f "$part" "$part.validation.json"
    exit 1
  fi
  mv "$part.validation.json" "$out.validation.json"
  mv "$part" "$out"
  echo "validated item=$item bytes=$size md5=$md5 $(cat "$out.validation.json")"
  downloaded=$((downloaded + 1))
done < "$PLAN"
SAS_QS=""

found="$(find "$NC_DIR" -maxdepth 1 -type f -name 'S3?_OL_2_WFR_*.nc' | wc -l | tr -d ' ')"
if [ "$downloaded" -ne "$EXPECTED_FILES" ] || [ "$found" -ne "$EXPECTED_FILES" ]; then
  echo "FATAL: expected $EXPECTED_FILES validated files, downloaded=$downloaded found=$found" >&2
  exit 1
fi
total="$(find "$NC_DIR" -maxdepth 1 -type f -name 'S3?_OL_2_WFR_*.nc' -printf '%s\n' | awk '{s+=$1} END {print s}')"
if [ "$total" -ne "$EXPECTED_TOTAL_BYTES" ]; then
  echo "FATAL: downloaded bytes $total != $EXPECTED_TOTAL_BYTES" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$found bytes=$total"
