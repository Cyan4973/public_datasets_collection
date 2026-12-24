#!/usr/bin/env bash
# Download 48 pinned Sentinel-3A OLCI OL_2_LFR (Level-2 land, full resolution,
# NT timeliness, collection-3 baseline, IPF-OL-2 06.21, PS1) iwv.nc members
# from the Microsoft Planetary Computer collection sentinel-3-olci-lfr-l2-netcdf
# (Copernicus Sentinel data): 24 slots (12 months 2025-12 .. 2026-11 x 2 of 3
# longitude sectors, rotating), each with a rank-1 granule and its documented
# rank-2 backup (see discover.sh / README.md).
#
# Only the iwv.nc member of each SAFE product is fetched (no other bands).
# Network I/O is curl only. Python is used only to parse the anonymous
# Planetary Computer SAS response and to validate the downloaded files (exact
# size, MD5 = STAC file:checksum = Azure Content-MD5, and the HDF5 structure,
# baseline, processor, title, dtype, shape, chunking, filters, _FillValue,
# scale_factor, add_offset, units and long_name of IWV via
# scripts/iwv.py validate).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_olci_lfr_iwv_water_vapour_u8"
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
VALIDATOR="$RECIPE_DIR/scripts/iwv.py"
PLAN="$DOWNLOAD_DIR/download_plan.tsv"
EXPECTED_FILES=48
EXPECTED_TOTAL_BYTES=543962041

# Resolved by discover.sh on 2026-12-24: one STAC search per month
# 2025-12 .. 2026-11 (Sentinel-3A, descending, s3:land >= 60), then NT, href
# _PS1_O_NT_003.SEN3/iwv.nc, iwv s3:shape [4090|4091, 4865]; bbox-centre
# longitude sector AMER [-180,-20) / AFR_EUR [-20,60) / ASIA_AUS [60,180];
# per month two sectors (skipped sector rotates AMER, AFR_EUR, ASIA_AUS);
# per slot ranked by (s3:land desc, eo:cloud_cover asc, id); rank 1 = sample,
# rank 2 = backup. size_bytes = STAC file:size = blob Content-Length;
# md5_hex = STAC file:checksum = base64-decoded blob Content-MD5. 64 KiB
# header range reads on all 48 files confirmed processing_baseline
# OL__L2L.003.00.01 (39 files) / OL__L2L.003.00.02 (9 files, 2026-10 ..
# 2026-11), source IPF-OL-2 06.21, institution PS1, IWV uint8 chunked
# 1364x1622 (9 chunks), shuffle(1)+deflate, _FillValue 255, scale_factor
# float32 0x3e999999, add_offset 0.0, units kg.m-2.
cat > "$PLAN.tmp" <<'PLAN_EOF'
month	sector	item_id	rank	start_utc	absolute_orbit	relative_orbit	land_pct	cloud_cover_pct	saline_water_pct	center_lat	center_lon	shape	url	size_bytes	md5_hex
2025-12	AFR_EUR	S3A_OL_2_LFR_20251220T081848_20251220T082148_0180_134_078_2700	1	2025-12-20T08:18:48.401180Z	51256	78	96	0	0	14.42	24.37	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2025/12/20/S3A_OL_2_LFR____20251220T081848_20251220T082148_20251221T121737_0180_134_078_2700_PS1_O_NT_003.SEN3/iwv.nc	8291102	1eec361f75a291f9f6c0b67f8b59bc14
2025-12	AFR_EUR	S3A_OL_2_LFR_20251230T085958_20251230T090258_0179_134_221_2700	2	2025-12-30T08:59:57.701300Z	51399	221	96	0	0	14.42	14.08	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2025/12/30/S3A_OL_2_LFR____20251230T085958_20251230T090258_20251231T125440_0179_134_221_2700_PS1_O_NT_003.SEN3/iwv.nc	8722106	408345d0486701b68608fbd3a2dadd6c
2025-12	ASIA_AUS	S3A_OL_2_LFR_20251227T002435_20251227T002735_0180_134_173_3420	1	2025-12-27T00:24:35.100009Z	51351	173	94	0	3	-27.78	135.41	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2025/12/27/S3A_OL_2_LFR____20251227T002435_20251227T002735_20251228T040423_0180_134_173_3420_PS1_O_NT_003.SEN3/iwv.nc	8840600	739d09829d982f66e1920c28a6a17e96
2025-12	ASIA_AUS	S3A_OL_2_LFR_20251208T001705_20251208T002005_0179_133_287_3420	2	2025-12-08T00:17:04.503024Z	51080	287	93	3	1	-27.79	137.28	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2025/12/08/S3A_OL_2_LFR____20251208T001705_20251208T002005_20251209T040414_0179_133_287_3420_PS1_O_NT_003.SEN3/iwv.nc	9815864	c1aabe27b3e55f5815681782b084731f
2026-01	AMER	S3A_OL_2_LFR_20260115T170357_20260115T170657_0179_135_069_2340	1	2026-01-15T17:03:57.121896Z	51632	69	86	7	0	35.53	-103.22	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/01/15/S3A_OL_2_LFR____20260115T170357_20260115T170657_20260116T210332_0179_135_069_2340_PS1_O_NT_003.SEN3/iwv.nc	10151491	b90f5f15bd00e13ff3e6b6b4fe5a8ebb
2026-01	AMER	S3A_OL_2_LFR_20260117T130437_20260117T130737_0179_135_095_3240	2	2026-01-17T13:04:36.691115Z	51658	95	76	20	0	-17.28	-52.34	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/01/17/S3A_OL_2_LFR____20260117T130437_20260117T130737_20260118T164946_0179_135_095_3240_PS1_O_NT_003.SEN3/iwv.nc	12815257	d77d2639257891b4193e25621a638a9d
2026-01	ASIA_AUS	S3A_OL_2_LFR_20260123T002435_20260123T002735_0179_135_173_3420	1	2026-01-23T00:24:35.200927Z	51736	173	94	0	3	-27.79	135.41	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/01/23/S3A_OL_2_LFR____20260123T002435_20260123T002735_20260124T040540_0179_135_173_3420_PS1_O_NT_003.SEN3/iwv.nc	10883566	ab53a37a11ad07018324a983373e053f
2026-01	ASIA_AUS	S3A_OL_2_LFR_20260120T000209_20260120T000509_0179_135_130_3420	2	2026-01-20T00:02:09.256794Z	51693	130	92	5	0	-27.79	141.02	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/01/20/S3A_OL_2_LFR____20260120T000209_20260120T000509_20260121T035408_0179_135_130_3420_PS1_O_NT_003.SEN3/iwv.nc	12222671	683c31d2a5b2829c9dc1a28ef42226f4
2026-02	AMER	S3A_OL_2_LFR_20260217T130056_20260217T130356_0179_136_152_3240	1	2026-02-17T13:00:55.991327Z	52100	152	85	12	0	-17.28	-51.41	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/02/17/S3A_OL_2_LFR____20260217T130056_20260217T130356_20260218T164713_0179_136_152_3240_PS1_O_NT_003.SEN3/iwv.nc	13599158	7c74cd80fd6a74b207a1271c0c1c1dd9
2026-02	AMER	S3A_OL_2_LFR_20260209T131124_20260209T131424_0180_136_038_3420	2	2026-02-09T13:11:23.651816Z	51986	38	81	11	5	-27.79	-56.28	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/02/09/S3A_OL_2_LFR____20260209T131124_20260209T131424_20260210T165238_0180_136_038_3420_PS1_O_NT_003.SEN3/iwv.nc	15468455	37276c9f6760ac7700e902a2d48798b1
2026-02	AFR_EUR	S3A_OL_2_LFR_20260201T094453_20260201T094753_0180_135_307_2700	1	2026-02-01T09:44:52.874335Z	51870	307	96	0	0	14.42	2.86	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/02/01/S3A_OL_2_LFR____20260201T094453_20260201T094753_20260202T133524_0180_135_307_2700_PS1_O_NT_003.SEN3/iwv.nc	8855932	281b9418055da6aad735b41ed6a65ce0
2026-02	AFR_EUR	S3A_OL_2_LFR_20260202T091542_20260202T091842_0179_135_321_2520	2	2026-02-02T09:15:42.226751Z	51884	321	96	0	0	24.99	11.89	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/02/02/S3A_OL_2_LFR____20260202T091542_20260202T091842_20260203T131348_0179_135_321_2520_PS1_O_NT_003.SEN3/iwv.nc	7171747	635dbaf79507886dc4f3a2b0add3d306
2026-03	AFR_EUR	S3A_OL_2_LFR_20260308T075627_20260308T075927_0180_137_035_2700	1	2026-03-08T07:56:26.605718Z	52368	35	96	0	0	14.42	29.98	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/03/08/S3A_OL_2_LFR____20260308T075627_20260308T075927_20260309T115725_0180_137_035_2700_PS1_O_NT_003.SEN3/iwv.nc	9564495	59ffb863801a57a41208aaf8c86ea944
2026-03	AFR_EUR	S3A_OL_2_LFR_20260304T080012_20260304T080312_0179_136_363_2700	2	2026-03-04T08:00:11.828438Z	52311	363	95	0	0	14.42	29.04	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/03/04/S3A_OL_2_LFR____20260304T080012_20260304T080312_20260305T115645_0179_136_363_2700_PS1_O_NT_003.SEN3/iwv.nc	8724495	27d216d5aa915ab5e4f9709d00337cd7
2026-03	ASIA_AUS	S3A_OL_2_LFR_20260322T235445_20260322T235745_0179_137_244_3420	1	2026-03-22T23:54:44.600366Z	52577	244	96	1	0	-27.79	142.88	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/03/22/S3A_OL_2_LFR____20260322T235445_20260322T235745_20260324T034556_0179_137_244_3420_PS1_O_NT_003.SEN3/iwv.nc	14852763	5dc653f35f0ab03365ad28d96a96744c
2026-03	ASIA_AUS	S3A_OL_2_LFR_20260330T234718_20260330T235018_0179_137_358_3420	2	2026-03-30T23:47:17.721708Z	52691	358	95	2	0	-27.79	144.75	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/03/30/S3A_OL_2_LFR____20260330T234718_20260330T235018_20260401T034709_0179_137_358_3420_PS1_O_NT_003.SEN3/iwv.nc	13576138	050f02715edd4d302dcc2cf6a8b7b32e
2026-04	AMER	S3A_OL_2_LFR_20260424T124946_20260424T125246_0179_138_323_3240	1	2026-04-24T12:49:46.417687Z	53041	323	88	8	1	-17.28	-48.60	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/04/24/S3A_OL_2_LFR____20260424T124946_20260424T125246_20260425T163515_0179_138_323_3240_PS1_O_NT_003.SEN3/iwv.nc	15383992	ee9908319fd364bbfc0c8762038df431
2026-04	AMER	S3A_OL_2_LFR_20260420T125331_20260420T125631_0179_138_266_3240	2	2026-04-20T12:53:31.076150Z	52984	266	85	12	0	-17.28	-49.54	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/04/20/S3A_OL_2_LFR____20260420T125331_20260420T125631_20260421T163109_0179_138_266_3240_PS1_O_NT_003.SEN3/iwv.nc	14927970	95ec6b9f9aa925d2dc04b20d88c1d5ad
2026-04	ASIA_AUS	S3A_OL_2_LFR_20260414T235833_20260415T000133_0179_138_187_3420	1	2026-04-14T23:58:32.658057Z	52905	187	96	0	0	-27.79	141.95	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/04/14/S3A_OL_2_LFR____20260414T235833_20260415T000133_20260416T124141_0179_138_187_3420_PS1_O_NT_003.SEN3/iwv.nc	11644199	64f61ce902ec5ef9b3ebefb6a7a8a240
2026-04	ASIA_AUS	S3A_OL_2_LFR_20260422T235104_20260422T235404_0180_138_301_3420	2	2026-04-22T23:51:03.763982Z	53019	301	95	1	0	-27.79	143.83	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/04/22/S3A_OL_2_LFR____20260422T235104_20260422T235404_20260424T031954_0180_138_301_3420_PS1_O_NT_003.SEN3/iwv.nc	11813385	43368a7e38c9b1b3676e82a39af6a938
2026-05	AMER	S3A_OL_2_LFR_20260505T130445_20260505T130745_0179_139_095_3240	1	2026-05-05T13:04:44.841016Z	53198	95	95	2	0	-17.28	-52.34	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/05/05/S3A_OL_2_LFR____20260505T130445_20260505T130745_20260506T172129_0179_139_095_3240_PS1_O_NT_003.SEN3/iwv.nc	14967869	aba3a5e5537a346d7aa81648ba8cfada
2026-05	AMER	S3A_OL_2_LFR_20260512T132628_20260512T132928_0179_139_195_3420	2	2026-05-12T13:26:27.663874Z	53298	195	95	2	0	-27.78	-60.02	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/05/12/S3A_OL_2_LFR____20260512T132628_20260512T132928_20260513T174810_0179_139_195_3420_PS1_O_NT_003.SEN3/iwv.nc	10827891	26ae8d37f0a23b4f48f96f94680deb7e
2026-05	AFR_EUR	S3A_OL_2_LFR_20260501T075631_20260501T075931_0179_139_035_2700	1	2026-05-01T07:56:30.870113Z	53138	35	96	0	0	14.42	29.98	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/05/01/S3A_OL_2_LFR____20260501T075631_20260501T075931_20260502T120056_0179_139_035_2700_PS1_O_NT_003.SEN3/iwv.nc	9609121	29ec35998a42dce60197aa4cf694020b
2026-05	AFR_EUR	S3A_OL_2_LFR_20260524T080917_20260524T081217_0179_139_363_3240	2	2026-05-24T08:09:16.757207Z	53466	363	96	1	0	-17.28	21.53	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/05/24/S3A_OL_2_LFR____20260524T080917_20260524T081217_20260525T124426_0179_139_363_3240_PS1_O_NT_003.SEN3/iwv.nc	11836072	d3917f2b83da61c4cca5c62eed03e621
2026-06	AFR_EUR	S3A_OL_2_LFR_20260609T075419_20260609T075719_0179_140_206_3240	1	2026-06-09T07:54:19.313334Z	53694	206	96	0	0	-17.28	25.27	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/06/09/S3A_OL_2_LFR____20260609T075419_20260609T075719_20260610T121816_0179_140_206_3240_PS1_O_NT_003.SEN3/iwv.nc	10711974	517b82cd7dc4d969ecd1064f23ea4761
2026-06	AFR_EUR	S3A_OL_2_LFR_20260612T081646_20260612T081946_0179_140_249_3240	2	2026-06-12T08:16:45.577310Z	53737	249	96	0	1	-17.29	19.66	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/06/12/S3A_OL_2_LFR____20260612T081646_20260612T081946_20260613T122924_0179_140_249_3240_PS1_O_NT_003.SEN3/iwv.nc	9756647	22ea60bcbd9324e1fba28efb80e2cc9d
2026-06	ASIA_AUS	S3A_OL_2_LFR_20260624T060933_20260624T061233_0179_141_034_2340	1	2026-06-24T06:09:33.299948Z	53907	34	94	2	0	35.51	60.42	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/06/24/S3A_OL_2_LFR____20260624T060933_20260624T061233_20260625T105146_0179_141_034_2340_PS1_O_NT_003.SEN3/iwv.nc	11983020	9c823494cfb628bf963b1460c407123b
2026-06	ASIA_AUS	S3A_OL_2_LFR_20260609T055820_20260609T060120_0179_140_205_2340	2	2026-06-09T05:58:20.048532Z	53693	205	92	3	0	35.52	63.22	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/06/09/S3A_OL_2_LFR____20260609T055820_20260609T060120_20260610T102035_0179_140_205_2340_PS1_O_NT_003.SEN3/iwv.nc	11211371	7fb34ed97f85602c38a7d5f6c2fb9e4b
2026-07	AMER	S3A_OL_2_LFR_20260717T131214_20260717T131514_0179_141_366_3240	1	2026-07-17T13:12:13.514129Z	54239	366	94	2	0	-17.29	-54.21	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/07/17/S3A_OL_2_LFR____20260717T131214_20260717T131514_20260718T164402_0179_141_366_3240_PS1_O_NT_003.SEN3/iwv.nc	16357531	185b43a019353b549cc2ac5a745d9842
2026-07	AMER	S3A_OL_2_LFR_20260723T135405_20260723T135705_0179_142_067_3060	2	2026-07-23T13:54:05.495691Z	54325	67	94	2	0	-6.73	-62.78	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/07/23/S3A_OL_2_LFR____20260723T135405_20260723T135705_20260724T174906_0179_142_067_3060_PS1_O_NT_003.SEN3/iwv.nc	14181234	ddf086abed6d179b50c401210e73a19d
2026-07	ASIA_AUS	S3A_OL_2_LFR_20260731T235832_20260801T000132_0179_142_187_3420	1	2026-07-31T23:58:31.965009Z	54445	187	97	0	0	-27.79	141.96	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/07/31/S3A_OL_2_LFR____20260731T235832_20260801T000132_20260802T032621_0179_142_187_3420_PS1_O_NT_003.SEN3/iwv.nc	10134749	3ab0c0125e62aadf7a867a9ce25884e6
2026-07	ASIA_AUS	S3A_OL_2_LFR_20260716T001331_20260716T001631_0179_141_344_3420	2	2026-07-16T00:13:31.044470Z	54217	344	96	1	0	-27.79	138.22	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/07/16/S3A_OL_2_LFR____20260716T001331_20260716T001631_20260717T040416_0179_141_344_3420_PS1_O_NT_003.SEN3/iwv.nc	9895434	3265cde06c87be0e087a259b67ffebd9
2026-08	AMER	S3A_OL_2_LFR_20260817T130827_20260817T131127_0179_143_038_3240	1	2026-08-17T13:08:27.372389Z	54681	38	96	0	0	-17.28	-53.28	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/08/17/S3A_OL_2_LFR____20260817T130827_20260817T131127_20260818T164657_0179_143_038_3240_PS1_O_NT_003.SEN3/iwv.nc	13764370	014ee50455963e458a5cae3097308498
2026-08	AMER	S3A_OL_2_LFR_20260831T134251_20260831T134551_0180_143_238_3060	2	2026-08-31T13:42:51.412785Z	54881	238	95	1	0	-6.73	-59.99	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/08/31/S3A_OL_2_LFR____20260831T134251_20260831T134551_20260901T175228_0180_143_238_3060_PS1_O_NT_003.SEN3/iwv.nc	13626052	654dfd21066f4e126eceea473e418557
2026-08	AFR_EUR	S3A_OL_2_LFR_20260801T094927_20260801T095227_0179_142_193_2520	1	2026-08-01T09:49:27.271033Z	54451	193	96	0	0	24.98	3.47	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/08/01/S3A_OL_2_LFR____20260801T094927_20260801T095227_20260802T134259_0179_142_193_2520_PS1_O_NT_003.SEN3/iwv.nc	9702042	5bbf75b86b3fb4a7be59b8170a4c7548
2026-08	AFR_EUR	S3A_OL_2_LFR_20260806T091931_20260806T092231_0179_142_264_2520	2	2026-08-06T09:19:31.310530Z	54522	264	96	0	0	24.98	10.95	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/08/06/S3A_OL_2_LFR____20260806T091931_20260806T092231_20260807T132211_0179_142_264_2520_PS1_O_NT_003.SEN3/iwv.nc	8886917	04c5d0af38a22a7d814ed42a0bdfd7e6
2026-09	AFR_EUR	S3A_OL_2_LFR_20260902T091931_20260902T092231_0179_143_264_2520	1	2026-09-02T09:19:31.447400Z	54907	264	95	0	0	24.99	10.94	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/09/02/S3A_OL_2_LFR____20260902T091931_20260902T092231_20260903T132000_0179_143_264_2520_PS1_O_NT_003.SEN3/iwv.nc	9214047	6b3caa8e0203e14c8cac33e7d2ff8b2e
2026-09	AFR_EUR	S3A_OL_2_LFR_20260904T082710_20260904T083010_0179_143_292_2520	2	2026-09-04T08:27:09.817676Z	54935	292	95	0	1	24.99	24.04	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/09/04/S3A_OL_2_LFR____20260904T082710_20260904T083010_20260905T122437_0179_143_292_2520_PS1_O_NT_003.SEN3/iwv.nc	8873763	d71fc8a579ee5a41b8cd94925545d601
2026-09	ASIA_AUS	S3A_OL_2_LFR_20260920T000217_20260920T000517_0179_144_130_3420	1	2026-09-20T00:02:17.347701Z	55158	130	96	1	0	-27.79	141.01	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/09/20/S3A_OL_2_LFR____20260920T000217_20260920T000517_20260921T035153_0179_144_130_3420_PS1_O_NT_003.SEN3/iwv.nc	9503822	7da5ad717c8992faebca7e6b798acafa
2026-09	ASIA_AUS	S3A_OL_2_LFR_20260927T235449_20260927T235749_0179_144_244_3420	2	2026-09-27T23:54:48.816519Z	55272	244	96	1	0	-27.79	142.88	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/09/27/S3A_OL_2_LFR____20260927T235449_20260927T235749_20260929T034514_0179_144_244_3420_PS1_O_NT_003.SEN3/iwv.nc	11944877	79744e282900752d500724dd0b98abd9
2026-10	AMER	S3A_OL_2_LFR_20261022T160411_20261022T160711_0179_145_211_2340	1	2026-10-22T16:04:10.874030Z	55624	211	94	0	2	35.52	-88.26	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/10/22/S3A_OL_2_LFR____20261022T160411_20261022T160711_20261023T200456_0179_145_211_2340_PS1_O_NT_003.SEN3/iwv.nc	12707176	0bef5d771ef6703aea203550b7b08c07
2026-10	AMER	S3A_OL_2_LFR_20261024T134250_20261024T134550_0179_145_238_3060	2	2026-10-24T13:42:49.824275Z	55651	238	94	2	0	-6.74	-59.98	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/10/24/S3A_OL_2_LFR____20261024T134250_20261024T134550_20261025T173836_0179_145_238_3060_PS1_O_NT_003.SEN3/iwv.nc	12610120	d3191b14290c9b6681aa1ef170a28816
2026-10	ASIA_AUS	S3A_OL_2_LFR_20261022T055816_20261022T060116_0179_145_205_2340	1	2026-10-22T05:58:15.633162Z	55618	205	95	0	0	35.51	63.22	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/10/22/S3A_OL_2_LFR____20261022T055816_20261022T060116_20261023T100553_0179_145_205_2340_PS1_O_NT_003.SEN3/iwv.nc	10428660	0da365d5b77d05b7c69159f7a8aeae40
2026-10	ASIA_AUS	S3A_OL_2_LFR_20261018T060201_20261018T060501_0180_145_148_2340	2	2026-10-18T06:02:00.955138Z	55561	148	94	2	0	35.51	62.28	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/10/18/S3A_OL_2_LFR____20261018T060201_20261018T060501_20261019T101145_0180_145_148_2340_PS1_O_NT_003.SEN3/iwv.nc	10134326	081393940a65e2681eeb8c3c87e8dbfa
2026-11	AMER	S3A_OL_2_LFR_20261112T170019_20261112T170319_0179_146_126_2340	1	2026-11-12T17:00:19.447977Z	55924	126	94	2	0	35.52	-102.29	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/11/12/S3A_OL_2_LFR____20261112T170019_20261112T170319_20261113T210853_0179_146_126_2340_PS1_O_NT_003.SEN3/iwv.nc	12122807	bec7f8563ad54b56a3ce8406e88692a8
2026-11	AMER	S3A_OL_2_LFR_20261111T172630_20261111T172930_0179_146_112_2340	2	2026-11-11T17:26:30.256698Z	55910	112	92	2	1	35.52	-108.83	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/11/11/S3A_OL_2_LFR____20261111T172630_20261111T172930_20261112T213631_0179_146_112_2340_PS1_O_NT_003.SEN3/iwv.nc	11541256	9ba3466b7c3c1436f2cc56850403aa50
2026-11	AFR_EUR	S3A_OL_2_LFR_20261102T080013_20261102T080313_0179_145_363_2700	1	2026-11-02T08:00:13.248947Z	55776	363	96	0	0	14.42	29.04	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/11/02/S3A_OL_2_LFR____20261102T080013_20261102T080313_20261103T115309_0179_145_363_2700_PS1_O_NT_003.SEN3/iwv.nc	11306797	ecd240d0888453325cf29b39d7868318
2026-11	AFR_EUR	S3A_OL_2_LFR_20261114T092701_20261114T093001_0179_146_150_2520	2	2026-11-14T09:27:00.945862Z	55948	150	96	0	0	24.98	9.07	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_LFR___/2026/11/14/S3A_OL_2_LFR____20261114T092701_20261114T093001_20261115T132936_0179_146_150_2520_PS1_O_NT_003.SEN3/iwv.nc	8796710	5c931263dc0f3be03c22717bd484fda3
PLAN_EOF
mv "$PLAN.tmp" "$PLAN"

python3 - "$PLAN" "$EXPECTED_FILES" "$EXPECTED_TOTAL_BYTES" <<'PY'
import csv, re, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8"), delimiter="\t"))
if len(rows) != int(sys.argv[2]):
    raise SystemExit(f"FATAL: plan has {len(rows)} rows, expected {sys.argv[2]}")
if len({r["item_id"] for r in rows}) != len(rows) or len({r["url"] for r in rows}) != len(rows):
    raise SystemExit("FATAL: duplicate item or url in plan")
if len({(r["month"], r["sector"], r["rank"]) for r in rows}) != len(rows) or {r["rank"] for r in rows} != {"1", "2"}:
    raise SystemExit("FATAL: plan must hold exactly ranks 1 and 2 per slot")
if len({(r["month"], r["sector"]) for r in rows}) * 2 != len(rows):
    raise SystemExit("FATAL: every slot must have two candidates")
for r in rows:
    if r["sector"] not in ("AMER", "AFR_EUR", "ASIA_AUS") or not re.fullmatch(r"[0-9a-f]{32}", r["md5_hex"]) \
            or not re.fullmatch(
            r"https://sentinel3euwest\.blob\.core\.windows\.net/sentinel-3/OLCI/OL_2_LFR___/.+/S3A_OL_2_LFR____.+_PS1_O_NT_003\.SEN3/iwv\.nc",
            r["url"]) or r["shape"] not in ("4090x4865", "4091x4865"):
        raise SystemExit(f"FATAL: malformed plan row {r['item_id']}")
total = sum(int(r["size_bytes"]) for r in rows)
if total != int(sys.argv[3]):
    raise SystemExit(f"FATAL: plan bytes {total} != {sys.argv[3]}")
print(f"plan ok rows={len(rows)} slots={len(rows) // 2} bytes={total}")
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
  # account, key, or login is involved. Fetched fresh on every run (it expires
  # after about a day) and on every retry. Never logged.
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
while IFS=$'\t' read -r month sector item rank start aorb rorb land cloud saline clat clon shape url size md5; do
  [ "$item" != "item_id" ] || continue
  out="$NC_DIR/$item.nc"
  sen3="${url%/*}"
  product="${sen3##*/}"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] && valid_nc "$out" "$size" "$md5" "$product"; then
    echo "cache_hit month=$month sector=$sector rank=$rank item=$item bytes=$size"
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
  echo "fetch month=$month sector=$sector rank=$rank item=$item start=$start bytes=$size resume_from=$(fsize "$part")"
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
