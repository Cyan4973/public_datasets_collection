# usdot_dcm_seattle_wsdot_loop_20s_scan_count_u16

Raw 20-second occupancy **scan counts** from WSDOT inductive-loop detectors in
the general-purpose mainline lanes of I-5 around Seattle. Source: the USDOT Data
Capture & Management test data set "Seattle 20 Second Freeway"
(data.transportation.gov view `ixg2-6cni`, CC BY-SA 3.0). The scope is 21
consecutive days, 2011-10-11 to 2011-10-31. Each sample is one loop for one
calendar day: 4,320 little-endian `uint16` values in time order.

`scan_count` counts the 1/60-s scans, out of the 1,200 in each 20-s interval,
during which the loop was occupied. Occupancy % is 100·scan_count/1200. Values
above 1200 mean the detector was malfunctioning (metadata).

## Source and licence

- View metadata: <https://data.transportation.gov/api/views/ixg2-6cni.json>.
  It has `"licenseId": "CC_30_BY_SA"` and `"license": {"name": "Creative Commons
  Attribution | Share Alike 3.0 Unported", "termsLink":
  "http://creativecommons.org/licenses/by-sa/3.0/legalcode"}`. download.sh
  re-checks this on every run.
- Citation: University of Washington Transportation Research Center (2012),
  Seattle 20 Second Freeway, ITS DataHub, doi:10.21949/1504499.
- Attachments used (all pinned in `scripts/pins.py`):

  | resource | assetId | bytes | content |
  |---|---|---|---|
  | `2011-10-11_to_2011-10-25.zip` | 74e3e96d-… | 813,243,060 | 15 daily CSVs, Deflate64 |
  | `2011-10-26_to_2011-10-31.zip` | b1aa4df1-… | 325,487,542 | 6 daily CSVs, Deflate64 |
  | `CabinetsInfo_and_LoopsInfo.zip` | e7e27c3d-… | 29,347 | loop metadata |

  The total download is about 1.14 GB. The daily CSVs hold about 8.4 GB in all.

## Pipeline

1. **download.sh** fetches the view JSON and checks the licence and the
   attachment list. It fetches the three ZIPs with resumable curl (`-C -`,
   stall detection, no `--max-time`). For each ZIP it then checks the pinned
   size, the pinned central directory (21 member names, method 9, sizes,
   CRC-32, offsets) and the local headers, runs `unzip -tqq`, and records the
   SHA-256 in `SHA256SUMS`.
2. **build.sh** checks for Info-ZIP `unzip` with `USE_DEFLATE64` and runs
   `scripts/selftest.py`. It then runs `scripts/build.py`, which streams each
   member through `unzip -p`, parses the mainline rows, applies the loop-day QC
   and writes the samples, `index/<id>/samples.jsonl` and
   `filtered/<id>/build_stats.json`.
3. **verify.sh** runs the self-test and then `scripts/verify.py`. verify.py
   decodes every member again with the pure-Python Deflate64 decoder
   `scripts/deflate64.py` and checks size and CRC-32. It parses the rows with
   `csv`, re-implements the QC, and requires the same kept set with identical
   bytes and SHA-256. It also checks the index, the files, the stored-uint16
   min/max, non-degeneracy and the manifest totals. `--quick` skips the
   re-derivation.

`scripts/deflate64.py` is a verbatim copy of the decoder in the accepted
`nist_ammt_overhang_x16_meltpool_camera_u8` recipe. Only the docstring
provenance note was added. It decodes about 18 MB/s of this CSV, so the
build's single streaming pass uses `unzip` (the same kind of external-tool
precedent as the zstd CLI for MPC COGs).

## Selection and QC (per loop-day)

- **Loops**: `LoopsInfo.csv` rows with LOOPTYPE `main`, Type `main` and isHOV
  0, which gives 1,069 general-purpose mainline lane loops. Several loop kinds
  are excluded because they sit at different levels or would clone the kept
  loops:
  - speed-trap second loops (`_MN__S*`, near-copies of the paired main loop)
  - HOV lanes
  - ramps (onramp, exit, demand, passage, queue)
  - reversible, auxiliary, connector and `dup` loops
- **Completeness**: exactly 4,320 rows on the 20-s grid, with the member's
  date, and `has_data == 1` on every row.
- **Range**: every `scan_count` is an integer from 0 to 1200.
- **Flags**: every flag is 0-3, and at most 43 rows (1 %) carry a soft flag
  1-3 (short pulse, chatter, outside the plausibility envelope). Flag 4
  (communication failure) and flags 5-7 (seen on stuck loops) drop the
  loop-day.
- **Degenerate output**: the loop-day is dropped if one value covers 80 % or
  more of the rows, if an identical non-zero value runs for 180 rows (1 h) or
  more, or if it has fewer than 64 distinct values.
- **Controller class**: the share of non-zero values divisible by 3 must be at
  most 0.5. See below.
- **Coarse lattice** (`coarse_lattice`): the share of non-zero values
  divisible by 21 must be at most 0.10, and the share of non-zero values with
  `v % 7` in {0, 1} at most 0.50. A third, lattice-agnostic test (the "dip
  fraction", integer arithmetic only) must also pass. Let c[v] be the number
  of rows with scan_count == v. For v in 10..60, s(v) is the sum of c[u] over
  u in v-3..v+3 with u ≠ v. v is eligible if s(v) ≥ 48, and an eligible v is
  a dip if 40·c[v] < s(v). The loop-day is rejected when there are eligible
  values and 10·dips > 3·eligible (dip fraction > 0.30). See below.
- **Duplicates**: a loop-day whose bytes are identical to a lower LOOPID's on
  the same day is dropped (`duplicate_of_lower_loopid`).
- **Partial copies** (`near_duplicate_of_lower_loopid`): each surviving
  loop-day is compared, in ascending LOOPID order, with the loop-days of the
  same WSDOTCAB and DIRECTION already kept that day. The share is the number
  of positions where both values are non-zero and equal, divided by the
  number of positions where either value is non-zero. A share above 0.20
  drops the loop-day.
- All thresholds are pinned in `scripts/pins.py`. Build (`loopday.py`,
  `build.select_day`) and verify (`verify.qc`, `verify.select_day`) implement
  them separately, and the self-test runs both on the same synthetic cases.

### Deviations from the screener notes (deliberate, evidence-based)

1. **Soft flags are tolerated, up to 1 % of rows.** The screener asked for
   `flag == 0` on every row. In the 2011-10-26 probe (the first 77 complete
   mainline loops), only 2 of 77 loop-days had zero flags. Almost all carry a
   few flag-3 rows: plausibility-envelope marks on single intervals, such as
   volume 1 with occupancy 70-90 at night (a long or slow vehicle). The kept
   60 Hz-class loop-days had 0-11 flagged rows each. These rows keep their
   published raw value, and nothing is masked or imputed. The strict rule
   would keep about 3 % of loop-days.
2. **SHA-256 pins for the two raw ZIPs were added after the first driver
   download** (2026-12-16; values in `scripts/pins.py` and the manifest).
   Before that, the archives were bound by size, the 21 per-member CRC-32
   values and uncompressed sizes, and a full CRC test. download.sh now
   enforces all three SHA-256 pins.
3. **Scope is 21 days, not only the 6-day ZIP.** The screener suggested the
   6-day ZIP alone. But the mainline restriction and the 60 Hz class
   restriction remove most loop-days: in the probe, 13 of 77 southern mainline
   loops were kept, all from the northern cabinets. So the 15-day ZIP just
   before it is added as well, giving three consecutive weeks of October 2011.
   The primary output stays far below 1 GB: at most 1,069 × 21 × 8,640 B ≈ 194
   MB.

### Controller classes (lattice)

Two loop populations share the unit but differ in quantization. In the
probe, the southern Federal Way cabinets (005es13969 … 005es14321 and part of
005es14364) report per-vehicle occupancy in 3-scan steps: 77-93 % of non-zero
values are multiples of 3. The other cabinets (part of 005es14364,
005es14398, 005es14460, …) sit at about 33 %, the expectation without a
3-scan lattice. (Some of them still carry finer low-value quantization
artifacts; see "Residual fine quantization" below.) The two classes are statistically different compression
regimes, so only the 60 Hz class is kept. A loop-day is classified by its own
data, with threshold 0.5, the midpoint of a clean gap of about 0.44 to 0.77
seen in the probe. `build_stats.json` reports the histogram and any loop whose
class flips across days.

### Coarse-lattice loops and same-cabinet partial copies (repair cycle 1)

The acceptance judge found 35 kept loop-days that contradicted the
homogeneity and de-duplication claims. Two pinned rules now remove them:

- **Coarse lattice, 28 loop-days.** A few loops pass the multiple-of-3 test
  but report occupancy on a coarser 21-scan or 7-scan lattice:
  - loop 1318 (`005es17025:_MS___4`): all 12 days that otherwise pass. Its
    13th evaluated day is lattice-3.
  - loop 1172 (`005es16756:_MN___1`): all 14 days that otherwise pass.
  - loop 456 (`005es15280:_MS___1`): 2011-10-23 and 2011-10-30, its only
    days that otherwise pass.

  Loop-days without a coarse lattice sit near 1/21 ≈ 0.048 on the first test and
  2/7 ≈ 0.29 on the second. Among the kept loop-days the maxima are 0.084 and
  0.492 (loop 546). Loop 546 stays.
- **Partial copy, 7 loop-days.** Loop 1162 (`005es16732:_MS___5`, lane 5)
  copies lane-4 loop 1161 at the same cabinet on 2011-10-11, -21, -22, -26,
  -27, -29 and -30. Its copy share is 0.37-0.49, while every other
  same-cabinet/direction pair among the kept loop-days is at most 0.029
  (loop 546 vs 544, 2011-10-16).

Every rejection and the largest share among kept loop-days are listed in
`build_stats.json` (`coarse_lattice_rejects`, `near_duplicate_rejects`,
`max_near_dup_share_among_kept`).

### ~11.5-scan lattice loops (repair cycle 2)

The judge's lattice-agnostic histogram test found 53 more kept loop-days on a
coarse lattice of about 11.5 scans: sharp peaks at 23, 46, 69 and 92 and
half-steps at 34-35 and 57-58, with empty bins in between. The 21-/7-scan
tests did not catch them. The dip-fraction test above now removes every
otherwise-passing day of four loops:

- 1316 (`005es17025:_MS___2`): 16 days
- 1317 (`005es17025:_MS___3`): 14 days. Cabinet 005es17025 S is also where
  the already excluded loop 1318 sits.
- 1777 (`005es17927:_MN___1`): 9 days
- 1778 (`005es17927:_MN___2`): 14 days

Their dip fraction is 0.368-0.762. The 21-/7-scan loops 1318 and 1172 score
0.48-0.81 on it too, so the dip test is a superset check for those loops. It
removed nothing else: near_duplicate stays at 7, and every other reason count
is unchanged. `coarse_lattice_rejects` in `build_stats.json` now carries
`dip_fraction` (with `dip_eligible` and `dip_count`) for each rejection, and
every index row carries `dip_fraction`.

### Residual fine quantization (kept, disclosed)

After the coarse-lattice tests, no coarse lattice remains: every kept
loop-day has dip fraction ≤ 0.30, and the realized maximum is 0.234
(2011-10-27, loop 1305). Over the 6,651 kept loop-days, the 0.05-bin
histogram of the dip fraction is 5,538 at [0, 0.05), 583 at [0.05, 0.10),
44 at [0.10, 0.15), 446 at [0.15, 0.20) and 40 at [0.20, 0.25)
(`dip_fraction_hist_of_kept_0.05_bins`).

530 kept loop-days have dip fraction ≥ 0.10 (`kept_dip_fraction_ge_0.10`).
They come from controllers with fine low-value quantization artifacts. These
are kept because they report the same unit at the same scale, and their
values outside the empty bins follow the ordinary occupancy distribution.
There are two kinds:

- **Fine comb, 444 loop-days.** These come from 28 loops in LOOPID range
  2923-2961 at the seven cabinets 005es15821, 005es15920, 005es16040,
  005es16097, 005es16377, 005es16396 and 005es16426, with dip fraction
  0.152-0.225. One integer is empty about every 7 scans, at 17, 24, 31,
  37/38, 44, 51, 58, … This pattern is consistent with a rescale by about
  1.17. Every kept day of these loops shows it.
- **Isolated empty bins at low values, 86 loop-days.** These come from 18
  loops at 13 cabinet/direction groups, with dip fraction 0.100-0.234. A few
  empty bins sit next to a sharp single-vehicle mode at about 10-16 scans,
  and they fade above about 35 scans. For example, loop 592 on 2011-10-21 has
  bins 13, 14, 17, 21, 24 and 33 empty against 129 at 15. The largest groups:
  - 005es17025 N (loops 1304-1306): 33
  - 005es15569 S (loop 592): 16
  - 005es15465 S (loops 546, 547): 14
  - 005es18931 N (loops 2486, 2487): 8
  - 005es16942 S (loop 1253): 5
  - 005es14771 N: 2
  - 005es17131 S: 2
  - six other cabinets: 1 each

Removing these loops as well would cost a further 8 % of the samples, and
the 0.30 cut sits in a clean gap: kept loop-days reach at most 0.234, and
the rejected ~11.5-lattice loop-days start at 0.368.

## Not collected

- `volume` (vehicles per 20 s) is in the u8 range and would be a different
  quantity. It is not emitted at all.
- `CorrectionFactors.zip`, the other date-range ZIPs and the ramp/HOV/speed
  loops are not collected either.

## Output

- `samples/<id>/wsdot_mainline_loop_scan_count_u16/<YYYYMMDD>_loop<LOOPID>.bin`:
  8,640 bytes each.
- Index rows also carry `min`, `max`, `sha256`, `date`, `loop_id`,
  `loop_name`, `cabinet`, `direction`, `lane`, `flagged_rows`, `zero_share`,
  `mult3_share_nonzero`, `mult21_share_nonzero`, `mod7_01_share_nonzero` and
  `dip_fraction`.
- `sample_count` / `total_size_bytes` in the manifest must match the realized
  output; verify.sh checks them.

## Realized output (build of 2026-12-16, repair cycle 2)

- **6,651 samples, 57,464,640 bytes** (6,651 × 8,640 B), from 459 distinct
  loops on 16 of the 21 days. Directions: N 3,444 / S 3,207. Lanes 1-6:
  1,786 / 1,771 / 1,642 / 1,305 / 118 / 29.
- **Width**: 80.1 % of samples have a maximum above 255. The median sample
  maximum is 391 and the overall maximum is 1200.
- **Pass rate**: 30.6 % of the 21,740 mainline loop-days present in the CSVs
  (709 more were absent). Rejections:
  - no_data 5,184
  - flag_share 4,071
  - lattice3_class 2,694
  - hard_flag 2,320
  - out_of_range 535
  - low_distinct 188
  - coarse_lattice 81 (28 from the 21-/7-scan tests, 53 from the dip test)
  - fill 7
  - near_duplicate_of_lower_loopid 7
  - time_grid 2
  - duplicate_of_lower_loopid 0
- **Five whole days yield nothing**: 2011-10-13, -19, -20, -25 and -28. Each
  has a short outage across the whole system, with `has_data != 1` on every
  loop: on 2011-10-28, 26 intervals between 10:08:00 and 10:40:00. Missing
  rows are never imputed, so these loop-days are dropped. The other 16 days
  keep 368-451 loop-days each.
- **Controller classes**: the multiple-of-3 share of the 9,433 loop-days that
  reach the class test is bimodal:
  - 6,739 fall at 0.25-0.50, the bulk at 0.30-0.35, which is the
    expectation of 1/3 without a 3-scan lattice.
  - 2,694 fall at 0.55-1.0, the bulk at 0.75-0.85.
  - Only 5 fall in 0.45-0.60: 4 pass (0.45-0.50) and 1 is rejected
    (0.55-0.60).

  Of the 6,739 loop-days below 0.5, the coarse-lattice tests remove 81 and
  the partial-copy rule removes 7. 239 loops are lattice-3 on every
  evaluated day. These loops drop out entirely:
  - 1318: coarse lattice on 12 days, lattice-3 on 1. It is the only loop
    whose classification is mixed across days (`loops_class_mixed_across_days`).
  - 1172, 456, 1316, 1317, 1777 and 1778: coarse lattice.
  - 1162: partial copy of 1161.

  Kept loop-days still include the residual fine quantization described
  above.
- Full per-day counts are in `filtered/<id>/build_stats.json`.
