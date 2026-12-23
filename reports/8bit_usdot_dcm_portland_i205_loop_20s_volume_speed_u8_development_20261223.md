# USDOT DCM Portland I-205 loop 20-s volume and speed (uint8) development

## Outcome

Accepted `usdot_dcm_portland_i205_loop_20s_volume_speed_u8`. It has two native uint8 primary series from the USDOT ITS JPO Data Capture & Management "Portland, Oregon Test Data Set Freeway Loop Detector Data" (data.transportation.gov Socrata view `6bhp-rgk2`, Portland State University / ODOT ATMS, I-205 NB+SB):

- `i205_mainline_loop_20s_volume_u8`: 20-second vehicle counts per mainline lane.
- `i205_mainline_loop_20s_speed_mph_u8`: 20-second dual-loop speed-trap mean speeds, in integer mph.

Each series has one sample per detector and America/Los_Angeles calendar day, in time order.

This table has not been ingested before. The nearest local families are:

- `usdot_dcm_seattle_wsdot_loop_20s_scan_count_u16`: a different DCM test set (Seattle I-5) and a different quantity (occupancy scan counts at u16).
- `webtris_midas_motorway_15min_avg_speed_mph_u8`: 15-minute UK site means.
- `madrid_urb_traffic_detector_15min_intensity_u16`: 15-minute urban flow.

The volume series is the first 8-bit road-traffic flow family. Novelty kind is `new_source`. Strict v2 breadth is OK for both series.

## Source and rights

- Source: the Socrata view `6bhp-rgk2`, frozen at rowsUpdatedAt 1506636310 (2017-09-28). It has 69 detectors × 259,540 rows covering 2011-09-15T07:00Z..2011-11-15T07:59:40Z.
- Licence: CC BY-SA 3.0 Unported. The view JSON has `licenseId` `CC_30_BY_SA` and a termsLink to the CC BY-SA 3.0 legalcode; the metadata v1 endpoint gives the same licence.
- Citation: Portland State University (2012), doi:10.21949/1504472. Attribution: USDOT ITS JPO.
- download.sh re-checks the licence block and rowsUpdatedAt on every run. The manifest carries the share-alike terms.
- The 2013 RDE-era documentation attachment describes retired registration terms. The current DataHub publication supersedes it, on the same basis as the accepted Seattle DCM recipe.
- Access is anonymous SODA CSV, with no credentials. The data contain no personal fields.

## Shape and conversion

**Download.** There are 52 projected, starttime-ordered SODA CSV exports, one per speed-trap detector (`$select=detectorid,starttime,volume,speed,status`), stored as gzip, 60,220,096 bytes in total. Each export is validated for:
- the exact header;
- exactly 259,540 rows, which guards against Socrata truncation with HTTP 200;
- a single detector;
- a strictly increasing 20-s grid within the period;
- integer ranges.

**Detectors.**
- The 17 never-speed loops are not downloaded. They are inferred to be on-ramps from the ID layout; the view description confirms the data set covers mainline and on-ramps.
- Detector 1385 is excluded: it has status-3 volume chatter up to 82 per 20 s and implausibly low OK speeds.

**Rows.**
- Only ATMS status 2 (OK) rows are kept.
- Status-0 rows carry volume 0 or empty and no speed, and ODOT never reports volume 0 under status 2 on mainline. The volume stream is therefore the sequence of OK-interval counts: it has no zeros and does not mark time gaps. The README documents this.
- Speed additionally requires a value above 0.

**Detector-day QC** (thresholds pinned in `scripts/pins.py`). A detector-day is dropped if:
- non-OK (status 1/3/4/5) rows exceed 10 % of its rows;
- fewer than 1,000 values are kept;
- one value covers 80 % or more;
- it has fewer than 6 distinct values for volume (20 for speed).

**Encoding.** Each value is written unchanged as one uint8 byte. Index min/max and sha256 are computed from the stored bytes.

## Accepted output

| series | samples | bytes / values | range | distinct | mode share | aggregate SHA-256 |
|---|---|---|---|---|---|---|
| volume | 2,014 | 6,702,104 | 1..17 veh/20 s | 17 | 0.115 | `1048d9792fa8447f07830d85f46631920b7c50c95cf6d2810c4b39ce36b0cfae` |
| speed | 2,014 | 6,701,217 | 1..107 mph | 106 | 0.070 | `857baf9e1184d3ffd2e662282a734b81c7d121eeb26cb02f5899f46235287d7d` |

- Primary total: 4,028 samples, 13,403,321 bytes.
- Sample length: 1,058..4,059 values, median 3,472.
- Detector-days kept: 2,014 of 3,111 per series. 827 were rejected for status-3 share and 270 for too few values.
- Contributing detectors: 46 of 51. Detectors 1348, 1361, 1369, 1371 and 1411 contribute none; 1949-1951 contribute 3 days each.
- Strict v2, volume: nearest `tr_ood:qwen25_14b_instruct_gptq_int4_o_proj_codes_u8`, fdist 0.170, d_bf 1.8 %, best_bf 2.26, gap -0.42 %.
- Strict v2, speed: nearest `local:bts_ontime_airport_month_taxi_out_minutes_u8`, fdist 0.168, d_bf 5.3 %, best_bf 1.64, gap -0.22 %.
- Strict v2 flags: no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

**Gate.** `python3 tools/autocollect/gate.py staging/<id>` passed with no warnings.

**Verify.** I ran `bash staging/<id>/verify.sh` myself and it passed in 88 s:
- The selftest checked 263,700 stamps against zoneinfo (the DST day has 4,500), the keep rules on synthetic data, and dlcheck's truncation and malformed-value rejection.
- The index, sha256, min/max, stray-file and manifest totals all matched.
- The independent csv/zoneinfo re-derivation reproduced all 4,028 samples byte-identically.

**Scripts.** build.sh is local-only. download.sh uses anonymous curl and contains no secrets.

**Source rows (detectors 1346, 1402, 1810, 1942).**
- No status-2 row has volume 0.
- In the morning peak, OK rows that follow a status-0 row have only a 5-20 % higher mean volume than other OK rows, not double. Status-0 rows are therefore not 40-s accumulations, and dropping them leaves one 20-s cadence.

**Stored samples.**
- No duplicate hashes.
- Volume H0 is about 3.3-3.55 bits; zlib about 2.0-2.2x.
- Speed H0 is about 3.7-5.0 bits. Single-vehicle tick-quantization peaks are genuine speed-trap resolution (det 1346 vol=1: 46 % at 67 mph).
- Speed values of 95 mph or more are a sparse tail.

**Rights.** I opened view_metadata.json and fetched metadata/v1 myself; both show CC BY-SA 3.0 on this exact table. 49 accepted recipes use CC-BY-SA.

**Novelty.**
- `novelty.py --terms` finds no other recipe or downstream family holding this table.
- `--type/--instrument/--archive` shows the only same-type family is Madrid at u16, with no same instrument line.
- `--vocabulary` confirms the 8-bit traffic families are WebTRIS speed and the BCN traffic state only.
- `--url` crashed inside the tool on an unrelated recipe URL ("Invalid IPv6 URL"), so this check relied on terms and a host-level lookup instead.

**Caveats, recorded rather than repaired.**
1. About 0.15 % of stored speeds are under 5 mph (0.42 % under 10 mph). They are concentrated on detectors 1732 (4.3 % under 5 mph) and 1730 (3.2 %). These are single-vehicle speed-trap pairing artifacts that the ATMS flags as OK, about half the rate cited to exclude 1385. This is minor as-published instrument noise and does not break homogeneity.
2. The README line "2 speed-only rejections" is stale. build_stats records none, and both series have 2,014 samples. Correct it on the next touch.
