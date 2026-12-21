#!/usr/bin/env bash
# Download 24 pinned Sentinel-3A OLCI OL_2_LFR (Level-2 land, full resolution,
# NT timeliness, collection-3 baseline, IPF-OL-2 06.21) lqsf.nc members from
# the Microsoft Planetary Computer collection sentinel-3-olci-lfr-l2-netcdf
# (Copernicus Sentinel data): for each month 2025-12 .. 2026-11 the rank-1
# granule and its documented rank-2 backup (see discover.sh / README.md).
#
# Only the lqsf.nc member of each SAFE product is fetched (no other bands).
# Network I/O is curl only. Python is used only to parse the anonymous
# Planetary Computer SAS response and to validate the downloaded files (exact
# size, MD5 = STAC file:checksum = Azure Content-MD5, and the HDF5 structure,
# baseline, processor, dtype, shape, filters and 25-entry flag table of LQSF
# via scripts/lqsf.py validate).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_olci_lfr_lqsf_flag_word_u32"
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
VALIDATOR="$RECIPE_DIR/scripts/lqsf.py"
PLAN="$DOWNLOAD_DIR/download_plan.tsv"
EXPECTED_FILES=24
EXPECTED_TOTAL_BYTES=115488291

# Resolved by discover.sh on 2026-12-20: one STAC search per month
# 2025-12 .. 2026-11 (Sentinel-3A, descending, s3:land >= 50,
# 20 <= eo:cloud_cover <= 50), then s3:saline_water <= 5, NT, href
# _PS1_O_NT_003.SEN3/lqsf.nc, lqsf s3:shape [4090|4091, 4865], ranked by
# (s3:land desc, eo:cloud_cover asc, id); rank 1 = sample, rank 2 = backup.
# size_bytes = STAC file:size = blob Content-Length; md5_hex = STAC
# file:checksum = base64-decoded blob Content-MD5. 256 KiB header range reads
# on all 24 files confirmed processing_baseline OL__L2L.003.00.01 (2025-12 ..
# 2026-09) / OL__L2L.003.00.02 (2026-10 .. 2026-11), source IPF-OL-2 06.21,
# institution PS1 and the identical 25-entry flag_masks table.
cat > "$PLAN.tmp" <<'EOF'
month	item_id	rank	start_utc	absolute_orbit	relative_orbit	land_pct	cloud_cover_pct	saline_water_pct	inland_water_pct	shape	url	size_bytes	md5_hex
2025-12	S3A_OL_2_LFR_20251204T134844_20251204T135144_0180_133_238_3420	1	2025-12-04T13:48:43.817992Z	51031	238	75	21	0	1	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2025/12/04/S3A_OL_2_LFR____20251204T134844_20251204T135144_20251205T173632_0180_133_238_3420_PS1_O_NT_003.SEN3/lqsf.nc	4377713	c25fef6ed90f8ce774fef39773425053
2025-12	S3A_OL_2_LFR_20251228T132018_20251228T132318_0179_134_195_3060	2	2025-12-28T13:20:17.891362Z	51373	195	75	21	0	2	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2025/12/28/S3A_OL_2_LFR____20251228T132018_20251228T132318_20251229T171112_0179_134_195_3060_PS1_O_NT_003.SEN3/lqsf.nc	6996783	b92b63f6e32aedb52d34f1086d6e9227
2026-01	S3A_OL_2_LFR_20260114T091112_20260114T091412_0179_135_050_2700	1	2026-01-14T09:11:12.034993Z	51613	50	76	20	0	0	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/01/14/S3A_OL_2_LFR____20260114T091112_20260114T091412_20260115T130835_0179_135_050_2700_PS1_O_NT_003.SEN3/lqsf.nc	4123739	00ad6a06cc073986e385473e77127250
2026-01	S3A_OL_2_LFR_20260117T130437_20260117T130737_0179_135_095_3240	2	2026-01-17T13:04:36.691115Z	51658	95	76	20	0	1	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/01/17/S3A_OL_2_LFR____20260117T130437_20260117T130737_20260118T164946_0179_135_095_3240_PS1_O_NT_003.SEN3/lqsf.nc	3538310	e926c80d061bc457042967e0be6e09e6
2026-02	S3A_OL_2_LFR_20260203T103031_20260203T103331_0179_135_336_2520	1	2026-02-03T10:30:30.775209Z	51899	336	71	24	1	0	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/02/03/S3A_OL_2_LFR____20260203T103031_20260203T103331_20260204T143023_0179_135_336_2520_PS1_O_NT_003.SEN3/lqsf.nc	2177378	64c9456886cbe147edc7e17127b1a59d
2026-02	S3A_OL_2_LFR_20260218T071648_20260218T071948_0179_136_163_2340	2	2026-02-18T07:16:47.664649Z	52111	163	70	22	0	6	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/02/18/S3A_OL_2_LFR____20260218T071648_20260218T071948_20260219T112608_0179_136_163_2340_PS1_O_NT_003.SEN3/lqsf.nc	5474393	4d640229db23e3267c91572eb617a570
2026-03	S3A_OL_2_LFR_20260323T131938_20260323T132238_0179_137_252_3240	1	2026-03-23T13:19:38.442876Z	52585	252	76	20	0	1	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/03/23/S3A_OL_2_LFR____20260323T131938_20260323T132238_20260324T172051_0179_137_252_3240_PS1_O_NT_003.SEN3/lqsf.nc	3619469	d2566cf88db8c0afc75930e41ef83078
2026-03	S3A_OL_2_LFR_20260330T100724_20260330T101024_0179_137_350_2700	2	2026-03-30T10:07:23.889300Z	52683	350	76	20	0	0	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/03/30/S3A_OL_2_LFR____20260330T100724_20260330T101024_20260331T140546_0179_137_350_2700_PS1_O_NT_003.SEN3/lqsf.nc	4327140	dcab82e1d196cc1621b1a742851d095a
2026-04	S3A_OL_2_LFR_20260416T125715_20260416T130015_0179_138_209_3240	1	2026-04-16T12:57:15.486069Z	52927	209	76	20	0	1	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/04/16/S3A_OL_2_LFR____20260416T125715_20260416T130015_20260417T164913_0179_138_209_3240_PS1_O_NT_003.SEN3/lqsf.nc	3197904	3dd65f5e6f5c0a19bbced4f9fe34aef7
2026-04	S3A_OL_2_LFR_20260423T061701_20260423T062001_0179_138_305_2340	2	2026-04-23T06:17:00.630056Z	53023	305	76	20	0	8	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/04/23/S3A_OL_2_LFR____20260423T061701_20260423T062001_20260424T104218_0179_138_305_2340_PS1_O_NT_003.SEN3/lqsf.nc	5603073	5813571e027642443daf59387eb661a1
2026-05	S3A_OL_2_LFR_20260524T060718_20260524T061018_0179_139_362_1980	1	2026-05-24T06:07:17.505829Z	53465	362	77	20	0	2	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/05/24/S3A_OL_2_LFR____20260524T060718_20260524T061018_20260525T105319_0179_139_362_1980_PS1_O_NT_003.SEN3/lqsf.nc	4665685	e05848a51cb5e68e5ad5a39030effb2d
2026-05	S3A_OL_2_LFR_20260527T163839_20260527T164139_0179_140_026_2160	2	2026-05-27T16:38:38.834668Z	53514	26	77	20	0	11	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/05/27/S3A_OL_2_LFR____20260527T163839_20260527T164139_20260528T211044_0179_140_026_2160_PS1_O_NT_003.SEN3/lqsf.nc	4510689	71f5a948ffa7f109a1cfc4a1f5aaf830
2026-06	S3A_OL_2_LFR_20260628T041550_20260628T041850_0179_141_090_1800	1	2026-06-28T04:15:50.046807Z	53963	90	77	20	0	2	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/06/28/S3A_OL_2_LFR____20260628T041550_20260628T041850_20260629T085700_0179_141_090_1800_PS1_O_NT_003.SEN3/lqsf.nc	5097285	54c4328cee5271d615ee5fb24fc871ec
2026-06	S3A_OL_2_LFR_20260605T074904_20260605T075204_0179_140_149_2700	2	2026-06-05T07:49:03.820889Z	53637	149	76	20	0	0	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/06/05/S3A_OL_2_LFR____20260605T074904_20260605T075204_20260606T120340_0179_140_149_2700_PS1_O_NT_003.SEN3/lqsf.nc	4061063	cda22d522511673a277f194dc90f4215
2026-07	S3A_OL_2_LFR_20260725T055947_20260725T060247_0179_142_091_1980	1	2026-07-25T05:59:46.952663Z	54349	91	77	20	0	3	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/07/25/S3A_OL_2_LFR____20260725T055947_20260725T060247_20260726T101323_0179_142_091_1980_PS1_O_NT_003.SEN3/lqsf.nc	4185371	b1c1006dfef454b73b043859a6d6eef1
2026-07	S3A_OL_2_LFR_20260726T034937_20260726T035237_0179_142_104_1800	2	2026-07-26T03:49:36.735297Z	54362	104	77	20	0	1	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/07/26/S3A_OL_2_LFR____20260726T034937_20260726T035237_20260727T080849_0179_142_104_1800_PS1_O_NT_003.SEN3/lqsf.nc	4380084	6c8e0f9a178eddc29d3193a450ef3802
2026-08	S3A_OL_2_LFR_20260810T072548_20260810T072848_0179_142_320_1980	1	2026-08-10T07:25:47.840674Z	54578	320	77	20	0	2	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/08/10/S3A_OL_2_LFR____20260810T072548_20260810T072848_20260811T113538_0179_142_320_1980_PS1_O_NT_003.SEN3/lqsf.nc	7290030	c958605fe8d66ddeea867f8daae3d1c5
2026-08	S3A_OL_2_LFR_20260803T052907_20260803T053207_0180_142_219_2160	2	2026-08-03T05:29:06.770907Z	54477	219	76	20	0	2	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/08/03/S3A_OL_2_LFR____20260803T052907_20260803T053207_20260804T120336_0180_142_219_2160_PS1_O_NT_003.SEN3/lqsf.nc	6312999	9a63f247741deee4fe685452ecd0c4c6
2026-09	S3A_OL_2_LFR_20260910T022206_20260910T022506_0179_143_374_2160	1	2026-09-10T02:22:06.040225Z	55017	374	76	20	0	1	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/09/10/S3A_OL_2_LFR____20260910T022206_20260910T022506_20260911T063448_0179_143_374_2160_PS1_O_NT_003.SEN3/lqsf.nc	3046062	909967cd8ca97fd357c75294b6f8da3f
2026-09	S3A_OL_2_LFR_20260911T051754_20260911T052054_0179_144_005_2160	2	2026-09-11T05:17:53.659662Z	55033	5	76	20	0	3	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/09/11/S3A_OL_2_LFR____20260911T051754_20260911T052054_20260912T091958_0179_144_005_2160_PS1_O_NT_003.SEN3/lqsf.nc	4882758	e0835f89eecc109ead8302008205f0b8
2026-10	S3A_OL_2_LFR_20261021T062127_20261021T062427_0179_145_191_2160	1	2026-10-21T06:21:26.568796Z	55604	191	77	20	0	9	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/10/21/S3A_OL_2_LFR____20261021T062127_20261021T062427_20261022T104518_0179_145_191_2160_PS1_O_NT_003.SEN3/lqsf.nc	5676789	6dd7612e550449ce0229f721c9492c81
2026-10	S3A_OL_2_LFR_20261022T160111_20261022T160411_0179_145_211_2160	2	2026-10-22T16:01:10.874030Z	55624	211	77	20	0	20	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/10/22/S3A_OL_2_LFR____20261022T160111_20261022T160411_20261023T200517_0179_145_211_2160_PS1_O_NT_003.SEN3/lqsf.nc	6318771	c77530940f0a52c9cdec94a3722e2a91
2026-11	S3A_OL_2_LFR_20261101T063625_20261101T063925_0179_145_348_2160	1	2026-11-01T06:36:24.694925Z	55761	348	76	20	0	17	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/11/01/S3A_OL_2_LFR____20261101T063625_20261101T063925_20261102T102417_0179_145_348_2160_PS1_O_NT_003.SEN3/lqsf.nc	5594883	39540a56047e653d9d3f1e49ac754ce4
2026-11	S3A_OL_2_LFR_20261103T054403_20261103T054703_0179_145_376_2160	2	2026-11-03T05:44:03.255273Z	55789	376	76	20	0	3	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/11/03/S3A_OL_2_LFR____20261103T054403_20261103T054703_20261104T095039_0179_145_376_2160_PS1_O_NT_003.SEN3/lqsf.nc	6029920	6485d564389c2cc3d50ccfe1803bfe9b
EOF
mv "$PLAN.tmp" "$PLAN"

python3 - "$PLAN" "$EXPECTED_FILES" "$EXPECTED_TOTAL_BYTES" <<'PY'
import csv, re, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8"), delimiter="\t"))
if len(rows) != int(sys.argv[2]):
    raise SystemExit(f"FATAL: plan has {len(rows)} rows, expected {sys.argv[2]}")
if len({r["item_id"] for r in rows}) != len(rows) or len({r["url"] for r in rows}) != len(rows):
    raise SystemExit("FATAL: duplicate item or url in plan")
if len({(r["month"], r["rank"]) for r in rows}) != len(rows) or {r["rank"] for r in rows} != {"1", "2"}:
    raise SystemExit("FATAL: plan must hold exactly ranks 1 and 2 per month")
for r in rows:
    if not re.fullmatch(r"[0-9a-f]{32}", r["md5_hex"]) or not re.fullmatch(
            r"https://sentinel3euwest\.blob\.core\.windows\.net/sentinel-3/OLCI/OL_2_LFR___/.+/S3A_OL_2_LFR____.+_PS1_O_NT_003\.SEN3/lqsf\.nc",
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
while IFS=$'\t' read -r month item rank start aorb rorb land cloud saline inland shape url size md5; do
  [ "$item" != "item_id" ] || continue
  out="$NC_DIR/$item.nc"
  sen3="${url%/*}"
  product="${sen3##*/}"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] && valid_nc "$out" "$size" "$md5" "$product"; then
    echo "cache_hit month=$month rank=$rank item=$item bytes=$size"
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
  echo "fetch month=$month rank=$rank item=$item start=$start bytes=$size resume_from=$(fsize "$part")"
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

found="$(find "$NC_DIR" -maxdepth 1 -type f -name 'S3A_OL_2_LFR_*.nc' | wc -l | tr -d ' ')"
if [ "$downloaded" -ne "$EXPECTED_FILES" ] || [ "$found" -ne "$EXPECTED_FILES" ]; then
  echo "FATAL: expected $EXPECTED_FILES validated files, downloaded=$downloaded found=$found" >&2
  exit 1
fi
total="$(find "$NC_DIR" -maxdepth 1 -type f -name 'S3A_OL_2_LFR_*.nc' -printf '%s\n' | awk '{s+=$1} END {print s}')"
if [ "$total" -ne "$EXPECTED_TOTAL_BYTES" ]; then
  echo "FATAL: downloaded bytes $total != $EXPECTED_TOTAL_BYTES" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$found bytes=$total"
