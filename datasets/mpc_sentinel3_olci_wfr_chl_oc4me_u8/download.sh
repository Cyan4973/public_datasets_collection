#!/usr/bin/env bash
# Download 36 pinned Sentinel-3 OLCI OL_2_WFR (Level-2 water, full resolution,
# NT timeliness, collection-3 baseline OL__L2M.003.05.01) chl_oc4me.nc members
# from the Microsoft Planetary Computer collection
# sentinel-3-olci-wfr-l2-netcdf (Copernicus Sentinel data).
#
# Only the chl_oc4me.nc member of each SAFE product is fetched (no other
# bands). Network I/O is curl only. Python is used only to parse the
# anonymous Planetary Computer SAS response and to validate the downloaded
# files (exact size, MD5 = STAC file:checksum = Azure Content-MD5, and the
# HDF5 structure / attributes of CHL_OC4ME via scripts/olci_chl.py validate).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_olci_wfr_chl_oc4me_u8"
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
VALIDATOR="$RECIPE_DIR/scripts/olci_chl.py"
PLAN="$DOWNLOAD_DIR/download_plan.tsv"
EXPECTED_FILES=36
EXPECTED_TOTAL_BYTES=497400570

# Resolved by discover.sh on 2026-11-30: one STAC search per month
# 2024-12 .. 2025-11 (s3:saline_water >= 80, eo:cloud_cover <= 20, NT),
# s3:land == 0, baseline 003, 3 granules per month (alternating 2xS3A+1xS3B /
# 1xS3A+2xS3B) evenly spaced over UTC time of day. size_bytes = STAC
# file:size = blob Content-Length; md5_hex = STAC file:checksum =
# base64-decoded blob Content-MD5. processing_baseline OL__L2M.003.05.01
# was confirmed on all 36 headers with 128 KiB range reads.
cat > "$PLAN.tmp" <<'EOF'
item_id	platform	start_utc	absolute_orbit	relative_orbit	saline_water_pct	cloud_cover_pct	invalid_pct	shape	url	size_bytes	md5_hex
S3A_OL_2_WFR_20241203T114124_20241203T114424_0180_120_023_2520	Sentinel-3A	2024-12-03T11:41:23.667875Z	45811	23	82	14	4	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2024/12/03/S3A_OL_2_WFR____20241203T114124_20241203T114424_20241204T221824_0180_120_023_2520_MAR_O_NT_003.SEN3/chl_oc4me.nc	19710786	cca9c6e2364f610baafc128c9424b5fc
S3A_OL_2_WFR_20241208T212022_20241208T212322_0180_120_100_2700	Sentinel-3A	2024-12-08T21:20:22.445572Z	45888	100	80	16	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2024/12/08/S3A_OL_2_WFR____20241208T212022_20241208T212322_20241210T043641_0180_120_100_2700_MAR_O_NT_003.SEN3/chl_oc4me.nc	13972962	ed8160c933d914706b7731270a2113fa
S3B_OL_2_WFR_20241217T183301_20241217T183601_0180_101_084_3060	Sentinel-3B	2024-12-17T18:33:00.545770Z	34621	84	81	15	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2024/12/17/S3B_OL_2_WFR____20241217T183301_20241217T183601_20241219T020835_0180_101_084_3060_MAR_O_NT_003.SEN3/chl_oc4me.nc	13049671	66551aeb0329f12d6bfda478c631f197
S3B_OL_2_WFR_20250122T194017_20250122T194317_0179_102_213_3060	Sentinel-3B	2025-01-22T19:40:17.086414Z	35135	213	86	10	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/01/22/S3B_OL_2_WFR____20250122T194017_20250122T194317_20250124T034649_0179_102_213_3060_MAR_O_NT_003.SEN3/chl_oc4me.nc	15069247	b948b5b7f79272a32754bc36a15b901a
S3A_OL_2_WFR_20250124T192647_20250124T192947_0180_121_384_3060	Sentinel-3A	2025-01-24T19:26:46.871330Z	46557	384	85	11	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/01/24/S3A_OL_2_WFR____20250124T192647_20250124T192947_20250126T013351_0180_121_384_3060_MAR_O_NT_003.SEN3/chl_oc4me.nc	14960952	3a817dd8a7b81cc55b99d7f6441729c1
S3B_OL_2_WFR_20250129T113402_20250129T113702_0179_102_308_3060	Sentinel-3B	2025-01-29T11:34:01.519065Z	35230	308	87	9	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/01/29/S3B_OL_2_WFR____20250129T113402_20250129T113702_20250130T191620_0179_102_308_3060_MAR_O_NT_003.SEN3/chl_oc4me.nc	14690883	d34f5653aaf01605ca690198b3cb47e9
S3A_OL_2_WFR_20250204T062250_20250204T062550_0179_122_148_3600	Sentinel-3A	2025-02-04T06:22:49.779546Z	46706	148	81	17	3	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/02/04/S3A_OL_2_WFR____20250204T062250_20250204T062550_20250205T133111_0179_122_148_3600_MAR_O_NT_003.SEN3/chl_oc4me.nc	16686917	6457a2a6b88630622ab22263b2ca0dfc
S3B_OL_2_WFR_20250208T190210_20250208T190510_0180_103_070_3240	Sentinel-3B	2025-02-08T19:02:09.642227Z	35377	70	85	12	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/02/08/S3B_OL_2_WFR____20250208T190210_20250208T190510_20250210T014944_0180_103_070_3240_MAR_O_NT_003.SEN3/chl_oc4me.nc	11138737	b992527edd90b0b30197939f88bcaef6
S3A_OL_2_WFR_20250214T201954_20250214T202254_0179_122_299_2880	Sentinel-3A	2025-02-14T20:19:54.216562Z	46857	299	85	10	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/02/14/S3A_OL_2_WFR____20250214T201954_20250214T202254_20250216T023721_0179_122_299_2880_MAR_O_NT_003.SEN3/chl_oc4me.nc	15926901	5c99a58702d972df8c550d62f8c05171
S3A_OL_2_WFR_20250312T191402_20250312T191702_0180_123_284_3420	Sentinel-3A	2025-03-12T19:14:01.698226Z	47227	284	86	11	3	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/03/12/S3A_OL_2_WFR____20250312T191402_20250312T191702_20250314T021453_0180_123_284_3420_MAR_O_NT_003.SEN3/chl_oc4me.nc	10543687	549d2c5eff28d53a02763c6f4178ed3a
S3B_OL_2_WFR_20250322T053931_20250322T054231_0180_104_276_2880	Sentinel-3B	2025-03-22T05:39:30.519145Z	35968	276	80	16	4	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/03/22/S3B_OL_2_WFR____20250322T053931_20250322T054231_20250323T123959_0180_104_276_2880_MAR_O_NT_003.SEN3/chl_oc4me.nc	13632984	66a70b95d5ad16105188d4c8dd7030eb
S3B_OL_2_WFR_20250328T213617_20250328T213917_0179_104_371_3060	Sentinel-3B	2025-03-28T21:36:16.538170Z	36063	371	82	14	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/03/28/S3B_OL_2_WFR____20250328T213617_20250328T213917_20250330T044022_0179_104_371_3060_MAR_O_NT_003.SEN3/chl_oc4me.nc	12352522	9b234006ac5cc9f627af9db57c94911a
S3B_OL_2_WFR_20250403T134713_20250403T135013_0179_105_067_2520	Sentinel-3B	2025-04-03T13:47:13.431089Z	36144	67	82	14	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/04/03/S3B_OL_2_WFR____20250403T134713_20250403T135013_20250404T214511_0179_105_067_2520_MAR_O_NT_003.SEN3/chl_oc4me.nc	10464643	a5c9aa17688ebaf3afc741908839cca9
S3A_OL_2_WFR_20250416T185740_20250416T190040_0180_125_013_2880	Sentinel-3A	2025-04-16T18:57:39.790924Z	47726	13	80	16	4	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/04/16/S3A_OL_2_WFR____20250416T185740_20250416T190040_20250418T015708_0180_125_013_2880_MAR_O_NT_003.SEN3/chl_oc4me.nc	13993931	7b7de9eb91317748d5e8400fa87e0d7c
S3A_OL_2_WFR_20250420T052901_20250420T053201_0180_125_062_3060	Sentinel-3A	2025-04-20T05:29:01.151462Z	47775	62	93	3	4	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/04/20/S3A_OL_2_WFR____20250420T052901_20250420T053201_20250421T114945_0180_125_062_3060_MAR_O_NT_003.SEN3/chl_oc4me.nc	13647593	1b468f4d448b1b1899e41b241d086235
S3A_OL_2_WFR_20250501T154955_20250501T155255_0179_125_225_3060	Sentinel-3A	2025-05-01T15:49:55.469166Z	47938	225	88	8	4	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/05/01/S3A_OL_2_WFR____20250501T154955_20250501T155255_20250502T224155_0179_125_225_3060_MAR_O_NT_003.SEN3/chl_oc4me.nc	17248957	2759759d7167f7b526a2cd4d6af31661
S3B_OL_2_WFR_20250504T221428_20250504T221728_0180_106_129_2880	Sentinel-3B	2025-05-04T22:14:28.056026Z	36591	129	86	10	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/05/04/S3B_OL_2_WFR____20250504T221428_20250504T221728_20250506T045707_0180_106_129_2880_MAR_O_NT_003.SEN3/chl_oc4me.nc	16435051	bb6d8b7b0f00ab907fac1cc4071a2e3b
S3B_OL_2_WFR_20250515T053935_20250515T054235_0180_106_276_2880	Sentinel-3B	2025-05-15T05:39:35.226904Z	36738	276	82	14	4	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/05/15/S3B_OL_2_WFR____20250515T053935_20250515T054235_20250516T130526_0180_106_276_2880_MAR_O_NT_003.SEN3/chl_oc4me.nc	13014679	ac5ee76ef9e84d03f040ee806622f294
S3A_OL_2_WFR_20250605T204526_20250605T204826_0179_126_342_3060	Sentinel-3A	2025-06-05T20:45:25.568721Z	48440	342	80	16	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/06/05/S3A_OL_2_WFR____20250605T204526_20250605T204826_20250607T040150_0179_126_342_3060_MAR_O_NT_003.SEN3/chl_oc4me.nc	15143187	64e169e379efd1881ff3bc0da8639ea2
S3B_OL_2_WFR_20250616T184339_20250616T184639_0180_107_355_3240	Sentinel-3B	2025-06-16T18:43:39.359171Z	37202	355	85	12	4	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/06/16/S3B_OL_2_WFR____20250616T184339_20250616T184639_20250618T014201_0180_107_355_3240_MAR_O_NT_003.SEN3/chl_oc4me.nc	15588662	4c2eb7ffa19d44d4c03b5065ea453c1b
S3A_OL_2_WFR_20250619T111955_20250619T112255_0180_127_151_3240	Sentinel-3A	2025-06-19T11:19:54.539444Z	48634	151	80	17	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/06/19/S3A_OL_2_WFR____20250619T111955_20250619T112255_20250620T200330_0180_127_151_3240_MAR_O_NT_003.SEN3/chl_oc4me.nc	14232911	eae291e5b7cd8e6a745667ca0e8c5b19
S3B_OL_2_WFR_20250705T133613_20250705T133913_0180_108_238_2520	Sentinel-3B	2025-07-05T13:36:13.380480Z	37470	238	81	14	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/07/05/S3B_OL_2_WFR____20250705T133613_20250705T133913_20250706T205827_0180_108_238_2520_MAR_O_NT_003.SEN3/chl_oc4me.nc	10808917	1690fda553dbb2146a8bee4f78ac0192
S3B_OL_2_WFR_20250711T210504_20250711T210804_0180_108_328_2520	Sentinel-3B	2025-07-11T21:05:03.911596Z	37560	328	80	16	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/07/11/S3B_OL_2_WFR____20250711T210504_20250711T210804_20250713T052800_0180_108_328_2520_MAR_O_NT_003.SEN3/chl_oc4me.nc	12249623	2b3bf4a7de2ef3c6438b55a29f597f01
S3A_OL_2_WFR_20250720T194107_20250720T194407_0180_128_213_3240	Sentinel-3A	2025-07-20T19:41:06.949633Z	49081	213	87	9	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/07/20/S3A_OL_2_WFR____20250720T194107_20250720T194407_20250722T023932_0180_128_213_3240_MAR_O_NT_003.SEN3/chl_oc4me.nc	12923104	e19e9ad3c2105126e775557bf481a151
S3A_OL_2_WFR_20250806T134459_20250806T134759_0179_129_067_2520	Sentinel-3A	2025-08-06T13:44:58.616215Z	49320	67	86	10	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/08/06/S3A_OL_2_WFR____20250806T134459_20250806T134759_20250807T210750_0179_129_067_2520_MAR_O_NT_003.SEN3/chl_oc4me.nc	11731797	315d8909596a76fc37ec11f16f96d649
S3B_OL_2_WFR_20250809T184043_20250809T184343_0179_109_355_3060	Sentinel-3B	2025-08-09T18:40:43.272316Z	37972	355	81	15	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/08/09/S3B_OL_2_WFR____20250809T184043_20250809T184343_20250811T015400_0179_109_355_3060_MAR_O_NT_003.SEN3/chl_oc4me.nc	16329303	131fd9d1bdabebbaee791db8d21d88e0
S3A_OL_2_WFR_20250830T215325_20250830T215625_0179_130_029_2880	Sentinel-3A	2025-08-30T21:53:25.404804Z	49667	29	80	15	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/08/30/S3A_OL_2_WFR____20250830T215325_20250830T215625_20250901T045659_0179_130_029_2880_MAR_O_NT_003.SEN3/chl_oc4me.nc	15110220	bdcabfeb63db7787c3051dba2bed83ef
S3B_OL_2_WFR_20250901T133231_20250901T133531_0180_110_295_2520	Sentinel-3B	2025-09-01T13:32:31.292833Z	38297	295	84	11	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/09/01/S3B_OL_2_WFR____20250901T133231_20250901T133531_20250902T203641_0180_110_295_2520_MAR_O_NT_003.SEN3/chl_oc4me.nc	10792806	f02881141704d36a49a07e27a6c08333
S3A_OL_2_WFR_20250905T191619_20250905T191919_0179_130_113_2880	Sentinel-3A	2025-09-05T19:16:18.511309Z	49751	113	80	16	4	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/09/05/S3A_OL_2_WFR____20250905T191619_20250905T191919_20250907T022800_0179_130_113_2880_MAR_O_NT_003.SEN3/chl_oc4me.nc	14800062	22b2a205ccc79ebf2f0b3dad8e46423f
S3B_OL_2_WFR_20250910T212345_20250910T212645_0180_111_043_2520	Sentinel-3B	2025-09-10T21:23:45.150725Z	38430	43	80	16	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/09/10/S3B_OL_2_WFR____20250910T212345_20250910T212645_20250912T040328_0180_111_043_2520_MAR_O_NT_003.SEN3/chl_oc4me.nc	11461666	a737fb427ba011631b094349deb6f7e3
S3A_OL_2_WFR_20251001T212633_20251001T212933_0180_131_100_3060	Sentinel-3A	2025-10-01T21:26:33.466221Z	50123	100	81	15	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/10/01/S3A_OL_2_WFR____20251001T212633_20251001T212933_20251003T053430_0180_131_100_3060_MAR_O_NT_003.SEN3/chl_oc4me.nc	14194317	5692b92d39f20eac6fa633f7da7733cf
S3B_OL_2_WFR_20251011T211959_20251011T212259_0179_112_100_2520	Sentinel-3B	2025-10-11T21:19:58.995805Z	38872	100	83	13	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/10/11/S3B_OL_2_WFR____20251011T211959_20251011T212259_20251013T053723_0179_112_100_2520_MAR_O_NT_003.SEN3/chl_oc4me.nc	12448804	bec5ffd4529e9bf74912d1d1723b00a2
S3A_OL_2_WFR_20251029T122628_20251029T122928_0180_132_109_2520	Sentinel-3A	2025-10-29T12:26:27.710502Z	50517	109	81	14	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/10/29/S3A_OL_2_WFR____20251029T122628_20251029T122928_20251030T190219_0180_132_109_2520_MAR_O_NT_003.SEN3/chl_oc4me.nc	14932918	3d16e5d519bc55aa5762987cb578f073
S3A_OL_2_WFR_20251122T185656_20251122T185956_0179_133_070_3060	Sentinel-3A	2025-11-22T18:56:55.835047Z	50863	70	80	16	4	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/11/22/S3A_OL_2_WFR____20251122T185656_20251122T185956_20251124T022605_0179_133_070_3060_MAR_O_NT_003.SEN3/chl_oc4me.nc	13636979	592161086d1e382d8a5c19816a8e12ec
S3B_OL_2_WFR_20251130T062356_20251130T062656_0180_114_034_3060	Sentinel-3B	2025-11-30T06:23:56.427183Z	39576	34	83	13	4	4091x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/11/30/S3B_OL_2_WFR____20251130T062356_20251130T062656_20251201T134502_0180_114_034_3060_MAR_O_NT_003.SEN3/chl_oc4me.nc	11805322	9af9e52d0b75493152800b12c2a2828d
S3B_OL_2_WFR_20251130T212650_20251130T212950_0179_114_043_2700	Sentinel-3B	2025-11-30T21:26:49.562796Z	39585	43	81	14	4	4090x4865	https://sentinel3euwest.blob.core.windows.net/sentinel-3/OLCI/OL_2_WFR___/2025/11/30/S3B_OL_2_WFR____20251130T212650_20251130T212950_20251202T052715_0179_114_043_2700_MAR_O_NT_003.SEN3/chl_oc4me.nc	12668869	cebc20a4d251d3823283033b4cf510f0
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
    if not re.fullmatch(r"[0-9a-f]{32}", r["md5_hex"]) or not re.fullmatch(
            r"https://sentinel3euwest\.blob\.core\.windows\.net/sentinel-3/OLCI/OL_2_WFR___/.+_MAR_O_NT_003\.SEN3/chl_oc4me\.nc",
            r["url"]):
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
while IFS=$'\t' read -r item platform start aorb rorb saline cloud invalid shape url size md5; do
  [ "$item" != "item_id" ] || continue
  out="$NC_DIR/$item.nc"
  sen3="${url%/*}"
  product="${sen3##*/}"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] && valid_nc "$out" "$size" "$md5" "$product"; then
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
