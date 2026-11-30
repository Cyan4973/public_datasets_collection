#!/usr/bin/env bash
# Download 24 pinned Sentinel-3 SRAL SR_2_WAT (marine L2, NT, baseline G62)
# enhanced-measurement NetCDF4 files from the Microsoft Planetary Computer
# collection sentinel-3-sral-wat-l2-netcdf (Copernicus Sentinel data).
#
# Network I/O is curl only. Python is used only to parse the anonymous
# Planetary Computer SAS response and to validate the downloaded files
# (exact size, MD5 = STAC file:checksum = Azure Content-MD5, and the HDF5
# structure of waveform_20_ku via scripts/s3wf.py validate).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_sral_sar_ku_waveform_u16"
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
VALIDATOR="$RECIPE_DIR/scripts/s3wf.py"
PLAN="$DOWNLOAD_DIR/download_plan.tsv"
EXPECTED_FILES=24
EXPECTED_TOTAL_BYTES=1013161372

# Resolved by discover.sh on 2026-11-30: the 15th of 2026-01 and 2026-03 ..
# 2026-09, three passes per day (alternating 2xS3A+1xS3B / 1xS3A+2xS3B),
# NT timeliness, s3:sar_mode 100, s3:open_ocean >= 90, baseline G62.
# size_bytes = STAC file:size = blob Content-Length; md5_hex = STAC
# file:checksum = base64-decoded blob Content-MD5.
cat > "$PLAN.tmp" <<'EOF'
item_id	platform	start_utc	end_utc	orbit_state	absolute_orbit	relative_orbit	open_ocean_pct	url	size_bytes	md5_hex
S3A_SR_2_WAT_20260115T055802_20260115T064414_2772_135_062__125	Sentinel-3A	2026-01-15T05:58:01.875672Z	2026-01-15T06:44:14.447578Z	ascending	51625	62	99	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/01/15/S3A_SR_2_WAT____20260115T055802_20260115T064414_20260209T202901_2772_135_062__125_MAR_O_NT_G62.SEN3/S3A_SR_2_WAT_ENH__NT_135_125_20260115T055802_20260115T064414_G62.nc	51532657	93e6e134a903cb06831c092c25571b5a
S3B_SR_2_WAT_20260115T120116_20260115T124931_2895_115_308__617	Sentinel-3B	2026-01-15T12:01:15.512469Z	2026-01-15T12:49:31.471566Z	ascending	40235	308	96	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/01/15/S3B_SR_2_WAT____20260115T120116_20260115T124931_20260210T023127_2895_115_308__617_MAR_O_NT_G62.SEN3/S3B_SR_2_WAT_ENH__NT_115_617_20260115T120116_20260115T124931_G62.nc	41473555	aa0f5397961942d3365b0450efa799b2
S3A_SR_2_WAT_20260115T183214_20260115T191912_2818_135_070__140	Sentinel-3A	2026-01-15T18:32:13.501042Z	2026-01-15T19:19:12.499913Z	descending	51633	70	93	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/01/15/S3A_SR_2_WAT____20260115T183214_20260115T191912_20260210T091014_2818_135_070__140_MAR_O_NT_G62.SEN3/S3A_SR_2_WAT_ENH__NT_135_140_20260115T183214_20260115T191912_G62.nc	46787242	bb144b63286478f70fd74671285d110f
S3B_SR_2_WAT_20260315T053541_20260315T062053_2712_117_376__752	Sentinel-3B	2026-03-15T05:35:40.524990Z	2026-03-15T06:20:52.927762Z	descending	41073	376	99	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/03/15/S3B_SR_2_WAT____20260315T053541_20260315T062053_20260409T211633_2712_117_376__752_MAR_O_NT_G62.SEN3/S3B_SR_2_WAT_ENH__NT_117_752_20260315T053541_20260315T062053_G62.nc	36712589	31c174f47bb5eacd97f99108039d90e7
S3A_SR_2_WAT_20260315T120955_20260315T125818_2903_137_137__275	Sentinel-3A	2026-03-15T12:09:54.514437Z	2026-03-15T12:58:18.487969Z	ascending	52470	137	94	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/03/15/S3A_SR_2_WAT____20260315T120955_20260315T125818_20260410T033939_2903_137_137__275_MAR_O_NT_G62.SEN3/S3A_SR_2_WAT_ENH__NT_137_275_20260315T120955_20260315T125818_G62.nc	40019768	0c542bef14e7dab012637b30a1024c20
S3B_SR_2_WAT_20260315T172235_20260315T181058_2903_117_383__766	Sentinel-3B	2026-03-15T17:22:34.517000Z	2026-03-15T18:10:58.120398Z	descending	41080	383	95	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/03/15/S3B_SR_2_WAT____20260315T172235_20260315T181058_20260410T090358_2903_117_383__766_MAR_O_NT_G62.SEN3/S3B_SR_2_WAT_ENH__NT_117_766_20260315T172235_20260315T181058_G62.nc	40814073	d50eff32c6717df2cb712dc523bac046
S3A_SR_2_WAT_20260415T061043_20260415T065611_2728_138_191__382	Sentinel-3A	2026-04-15T06:10:42.522697Z	2026-04-15T06:56:11.036858Z	descending	52909	191	92	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/04/15/S3A_SR_2_WAT____20260415T061043_20260415T065611_20260510T215613_2728_138_191__382_MAR_O_NT_G62.SEN3/S3A_SR_2_WAT_ENH__NT_138_382_20260415T061043_20260415T065611_G62.nc	33778730	0fe48c79e38bb74a15260fd359ac3eda
S3B_SR_2_WAT_20260415T112756_20260415T121556_2880_119_051__103	Sentinel-3B	2026-04-15T11:27:55.528199Z	2026-04-15T12:15:56.496047Z	ascending	41518	51	97	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/04/15/S3B_SR_2_WAT____20260415T112756_20260415T121556_20260511T032148_2880_119_051__103_MAR_O_NT_G62.SEN3/S3B_SR_2_WAT_ENH__NT_119_103_20260415T112756_20260415T121556_G62.nc	48881714	52dc70f807f66e7d2d07f61cb502e6a9
S3A_SR_2_WAT_20260415T175738_20260415T184556_2898_138_198__396	Sentinel-3A	2026-04-15T17:57:37.537830Z	2026-04-15T18:45:56.048345Z	descending	52916	198	97	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/04/15/S3A_SR_2_WAT____20260415T175738_20260415T184556_20260511T094602_2898_138_198__396_MAR_O_NT_G62.SEN3/S3A_SR_2_WAT_ENH__NT_138_396_20260415T175738_20260415T184556_G62.nc	43113223	24b313a9017e8ba606ac9c1f2c1c2a5a
S3B_SR_2_WAT_20260515T055430_20260515T064002_2732_120_091__182	Sentinel-3B	2026-05-15T05:54:29.502266Z	2026-05-15T06:40:01.581013Z	descending	41943	91	98	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/05/15/S3B_SR_2_WAT____20260515T055430_20260515T064002_20260609T214944_2732_120_091__182_MAR_O_NT_G62.SEN3/S3B_SR_2_WAT_ENH__NT_120_182_20260515T055430_20260515T064002_G62.nc	37867322	03c6d2b86d336319b80f497f201da474
S3A_SR_2_WAT_20260515T113608_20260515T122148_2740_139_237__474	Sentinel-3A	2026-05-15T11:36:07.505360Z	2026-05-15T12:21:47.811283Z	descending	53340	237	100	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/05/15/S3A_SR_2_WAT____20260515T113608_20260515T122148_20260610T031145_2740_139_237__474_MAR_O_NT_G62.SEN3/S3A_SR_2_WAT_ENH__NT_139_474_20260515T113608_20260515T122148_G62.nc	54221768	e83fcbef40f1a5d2977f3ab8ed032109
S3B_SR_2_WAT_20260515T174124_20260515T182946_2902_120_098__196	Sentinel-3B	2026-05-15T17:41:23.501718Z	2026-05-15T18:29:46.176091Z	descending	41950	98	96	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/05/15/S3B_SR_2_WAT____20260515T174124_20260515T182946_20260610T090124_2902_120_098__196_MAR_O_NT_G62.SEN3/S3B_SR_2_WAT_ENH__NT_120_196_20260515T174124_20260515T182946_G62.nc	42628060	a6e7984182bc826cc01f7ad9affa3211
S3A_SR_2_WAT_20260615T054259_20260615T062925_2786_140_290__581	Sentinel-3A	2026-06-15T05:42:58.723294Z	2026-06-15T06:29:25.481799Z	ascending	53778	290	100	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/06/15/S3A_SR_2_WAT____20260615T054259_20260615T062925_20260710T210328_2786_140_290__581_MAR_O_NT_G62.SEN3/S3A_SR_2_WAT_ENH__NT_140_581_20260615T054259_20260615T062925_G62.nc	51385968	17e0511bd3769a1050abb40afc4a8db9
S3B_SR_2_WAT_20260615T114633_20260615T123441_2888_121_151__303	Sentinel-3B	2026-06-15T11:46:33.221990Z	2026-06-15T12:34:41.491384Z	ascending	42388	151	97	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/06/15/S3B_SR_2_WAT____20260615T114633_20260615T123441_20260711T033936_2888_121_151__303_MAR_O_NT_G62.SEN3/S3B_SR_2_WAT_ENH__NT_121_303_20260615T114633_20260615T123441_G62.nc	45739011	dc1efe0285d2d6fb381f0a6cb2db58b2
S3A_SR_2_WAT_20260615T163521_20260615T172314_2872_140_297__594	Sentinel-3A	2026-06-15T16:35:20.515615Z	2026-06-15T17:23:13.501755Z	descending	53785	297	96	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/06/15/S3A_SR_2_WAT____20260615T163521_20260615T172314_20260711T081532_2872_140_297__594_MAR_O_NT_G62.SEN3/S3A_SR_2_WAT_ENH__NT_140_594_20260615T163521_20260615T172314_G62.nc	39828761	8d41c25bb501c4b03297134fc8eeee5a
S3B_SR_2_WAT_20260715T061311_20260715T065838_2727_122_191__382	Sentinel-3B	2026-07-15T06:13:10.512833Z	2026-07-15T06:58:38.199147Z	descending	42813	191	94	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/07/15/S3B_SR_2_WAT____20260715T061311_20260715T065838_20260809T222545_2727_122_191__382_MAR_O_NT_G62.SEN3/S3B_SR_2_WAT_ENH__NT_122_382_20260715T061311_20260715T065838_G62.nc	32677465	b9f785ff5eed73117d577ad7e2930e0e
S3A_SR_2_WAT_20260715T124725_20260715T133548_2903_141_337__675	Sentinel-3A	2026-07-15T12:47:24.994596Z	2026-07-15T13:35:48.484607Z	ascending	54210	337	94	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/07/15/S3A_SR_2_WAT____20260715T124725_20260715T133548_20260810T043952_2903_141_337__675_MAR_O_NT_G62.SEN3/S3A_SR_2_WAT_ENH__NT_141_675_20260715T124725_20260715T133548_G62.nc	36107970	3c1eab678c25aa8e1a7a1d989cb115f3
S3B_SR_2_WAT_20260715T180006_20260715T184824_2898_122_198__396	Sentinel-3B	2026-07-15T18:00:05.515728Z	2026-07-15T18:48:24.138649Z	descending	42820	198	96	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/07/15/S3B_SR_2_WAT____20260715T180006_20260715T184824_20260810T094045_2898_122_198__396_MAR_O_NT_G62.SEN3/S3B_SR_2_WAT_ENH__NT_122_396_20260715T180006_20260715T184824_G62.nc	43243008	a05e5bb97eb44476bbf543442b62f54c
S3A_SR_2_WAT_20260815T050706_20260815T055225_2719_143_005__010	Sentinel-3A	2026-08-15T05:07:05.505037Z	2026-08-15T05:52:24.577374Z	descending	54648	5	98	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/08/15/S3A_SR_2_WAT____20260815T050706_20260815T055225_20260909T205303_2719_143_005__010_MAR_O_NT_G62.SEN3/S3A_SR_2_WAT_ENH__NT_143_010_20260815T050706_20260815T055225_G62.nc	35025159	d958b23ee13a187cd1ad9999d8a7307c
S3B_SR_2_WAT_20260815T120502_20260815T125321_2899_123_251__503	Sentinel-3B	2026-08-15T12:05:01.720115Z	2026-08-15T12:53:21.481442Z	ascending	43258	251	96	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/08/15/S3B_SR_2_WAT____20260815T120502_20260815T125321_20260910T034427_2899_123_251__503_MAR_O_NT_G62.SEN3/S3B_SR_2_WAT_ENH__NT_123_503_20260815T120502_20260815T125321_G62.nc	41345271	cb41909a6d172b701d6cfcfe91d0387c
S3A_SR_2_WAT_20260815T175039_20260815T183437_2638_143_012__025	Sentinel-3A	2026-08-15T17:50:38.558650Z	2026-08-15T18:34:37.008556Z	ascending	54655	12	95	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/08/15/S3A_SR_2_WAT____20260815T175039_20260815T183437_20260910T091405_2638_143_012__025_MAR_O_NT_G62.SEN3/S3A_SR_2_WAT_ENH__NT_143_025_20260815T175039_20260815T183437_G62.nc	37891233	49de5a9ce56cfcea17fa06fc92494556
S3B_SR_2_WAT_20260915T051908_20260915T060540_2792_124_304__609	Sentinel-3B	2026-09-15T05:19:08.081334Z	2026-09-15T06:05:40.498935Z	ascending	43696	304	98	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/09/15/S3B_SR_2_WAT____20260915T051908_20260915T060540_20261010T210216_2792_124_304__609_MAR_O_NT_G62.SEN3/S3B_SR_2_WAT_ENH__NT_124_609_20260915T051908_20260915T060540_G62.nc	51122926	7b0e1d6efe44e665f1fdd3f66890c947
S3A_SR_2_WAT_20260915T123955_20260915T132818_2903_144_066__133	Sentinel-3A	2026-09-15T12:39:54.596180Z	2026-09-15T13:28:18.496122Z	ascending	55094	66	95	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/09/15/S3A_SR_2_WAT____20260915T123955_20260915T132818_20261011T040231_2903_144_066__133_MAR_O_NT_G62.SEN3/S3A_SR_2_WAT_ENH__NT_144_133_20260915T123955_20260915T132818_G62.nc	37626931	c9ccaf69edddbab36602b7509be3464e
S3B_SR_2_WAT_20260915T175235_20260915T184056_2901_124_312__624	Sentinel-3B	2026-09-15T17:52:34.508250Z	2026-09-15T18:40:56.282411Z	descending	43704	312	94	https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/2026/09/15/S3B_SR_2_WAT____20260915T175235_20260915T184056_20261011T094252_2901_124_312__624_MAR_O_NT_G62.SEN3/S3B_SR_2_WAT_ENH__NT_124_624_20260915T175235_20260915T184056_G62.nc	43336968	d6dce3db967718a385cc2fd03e1eb138
EOF
mv "$PLAN.tmp" "$PLAN"

python3 - "$PLAN" "$EXPECTED_FILES" "$EXPECTED_TOTAL_BYTES" <<'PY'
import csv, re, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8"), delimiter="\t"))
if len(rows) != int(sys.argv[2]):
    raise SystemExit(f"FATAL: plan has {len(rows)} rows, expected {sys.argv[2]}")
if len({r["item_id"] for r in rows}) != len(rows) or len({r["url"] for r in rows}) != len(rows):
    raise SystemExit("FATAL: duplicate item or url in plan")
for r in rows:
    if not re.fullmatch(r"[0-9a-f]{32}", r["md5_hex"]) or not r["url"].startswith("https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_WAT___/"):
        raise SystemExit(f"FATAL: malformed plan row {r['item_id']}")
total = sum(int(r["size_bytes"]) for r in rows)
if total != int(sys.argv[3]):
    raise SystemExit(f"FATAL: plan bytes {total} != {sys.argv[3]}")
print(f"plan ok rows={len(rows)} bytes={total}")
PY

fsize() {
  if [ -f "$1" ]; then wc -c < "$1" | tr -d ' '; else echo 0; fi
}

md5_hex() {
  md5sum "$1" | cut -d' ' -f1
}

# valid_nc <file> <size> <md5_hex> <product_prefix>
valid_nc() {
  local path="$1" size="$2" md5="$3" prefix="$4" actual
  actual="$(fsize "$path")"
  if [ "$actual" != "$size" ]; then
    echo "size mismatch path=$path bytes=$actual expected=$size" >&2
    return 1
  fi
  actual="$(md5_hex "$path")"
  if [ "$actual" != "$md5" ]; then
    echo "md5 mismatch path=$path md5=$actual expected=$md5" >&2
    return 1
  fi
  python3 "$VALIDATOR" validate "$path" "$prefix" > "$path.validation.json"
}

SAS_QS=""
get_sas() {
  # Anonymous, short-lived read SAS for the public sentinel-3 container; no
  # account, key, or login is involved.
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
while IFS=$'\t' read -r item platform start end state aorb rorb ocean url size md5; do
  [ "$item" != "item_id" ] || continue
  out="$NC_DIR/$item.nc"
  sen3="${url%/*}"
  prefix="${sen3##*/}"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] && valid_nc "$out" "$size" "$md5" "$prefix"; then
    echo "cache_hit item=$item bytes=$size"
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
  echo "fetch item=$item platform=$platform start=$start bytes=$size resume_from=$(fsize "$part")"
  attempt=1
  until [ "$(fsize "$part")" = "$size" ] || \
      curl --globoff -fsSL -C - --retry 10 --retry-all-errors --retry-delay 5 \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 -A "$UA" \
      -o "$part" "${url}?${SAS_QS}"; do
    if [ "$attempt" -ge 4 ]; then
      echo "FATAL: curl failed repeatedly for item=$item" >&2
      exit 1
    fi
    attempt=$((attempt + 1))
    echo "retrying item=$item with a fresh SAS (attempt $attempt)"
    get_sas
    sleep 5
  done
  if ! valid_nc "$part" "$size" "$md5" "$prefix"; then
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

found="$(find "$NC_DIR" -maxdepth 1 -type f -name 'S3?_SR_2_WAT_*.nc' | wc -l | tr -d ' ')"
if [ "$downloaded" -ne "$EXPECTED_FILES" ] || [ "$found" -ne "$EXPECTED_FILES" ]; then
  echo "FATAL: expected $EXPECTED_FILES validated files, downloaded=$downloaded found=$found" >&2
  exit 1
fi
total="$(find "$NC_DIR" -maxdepth 1 -type f -name 'S3?_SR_2_WAT_*.nc' -printf '%s\n' | awk '{s+=$1} END {print s}')"
if [ "$total" -ne "$EXPECTED_TOTAL_BYTES" ]; then
  echo "FATAL: downloaded bytes $total != $EXPECTED_TOTAL_BYTES" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$found bytes=$total"
