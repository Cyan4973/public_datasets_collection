# NOAA NAM CONUS-nest simulated composite reflectivity (REFC) uint16 development

## Outcome

Accepted `noaa_nam_conusnest_refc_composite_reflectivity_codes_u16`. It is the first model-simulated radar reflectivity field in the corpus, and the first NAM output at any width.

Each sample is one complete REFC field from the NAM CONUS nest, a 3 km convection-allowing NMMB run. All samples come from the 00 UTC cycle at forecast hour 1. The values are the integer codes NOAA stores in the disseminated GRIB2 message, emitted unchanged.

It is distinct from the following neighbours:
- the accepted HRRR CAPE GRIB-code recipe: a different model and quantity, on the same 1799x1059 grid;
- measured radar families: MRMS echo-top codes, NEXRAD ZDR, RADOLAN, and the MET Norway composite (f32).

## Source and rights

- **Source:** NOAA NODD bucket `s3://noaa-nam-pds` (us-east-1), accessed by anonymous HTTPS.
- **Files:** `nam.<yyyymmdd>/nam.t00z.conusnest.hiresf01.tm00.grib2`, with the `.idx` sidecar for each.
- **Access:** only the REFC message (idx message 20) is range-fetched. Whole files of about 0.95 GB are never downloaded.
- **Download:**
  - 125 messages, 157,453,566 bytes;
  - 125 idx sidecars, 6,129,789 bytes;
  - all 125 message sha256 values are pinned in `scripts/plan.tsv`.
- **License:** NOAA NODD open data. The AWS Open Data Registry entry `noaa-nam.yaml` covers the resource ARN `arn:aws:s3:::noaa-nam-pds`. It says "NOAA data disseminated through NODD are open to the public and can be used as desired", requests attribution and forbids implying endorsement. The same text covers the accepted HRRR CAPE and GEFS AOD recipes.

## Shape and conversion

**Natural record.** One GRIB2 message: the full REFC field of one model run.

**Layout check.** Every message is asserted against the pinned layout, and any deviation is fatal:
- grid template 3.30 Lambert, 1799x1059, scan mode 0x40;
- product template 4.0 with category 16, parameter 196, generating process 84, forecast hour 1, surface 200;
- data template 5.3 with R=-2000, E=0, D=2, nbits 15, order-2 differencing and 2 extra octets;
- a section-6 explicit bitmap with 1,905,065 of 1,905,141 points present.

**Decoding.** The decoder:
1. undoes the complex group packing;
2. undoes the order-2 spatial differencing over the present-point sequence;
3. writes the integer codes X as little-endian uint16 in GRIB scan order.

Physical value: dBZ = (X-2000)/100, on a 0.01 dBZ lattice. Code 0 is the -20 dBZ floor that NCEP writes where the column holds no hydrometeors. It is a physical value, not a missing-value sentinel.

**Masked points.** The 76 bitmap-absent points form a fixed wedge in the south-east corner. The bitmap is identical in all 125 messages. These points are omitted, and verify.sh checks their exact positions.

**Date rule.** Every 15th day from 2021-09-16, the bucket's first daily prefix. All 125 candidate dates were present and matched the pinned layout, so none was dropped or substituted.

## Accepted output

- Primary series: `refc_codes_u16` (uint16 LE)
- Samples: 125 (2021: 8, 2022: 24, 2023: 24, 2024: 25, 2025: 24, 2026: 20)
- Values per sample: 1,905,065 (3,810,130 bytes)
- Primary values: 238,133,125
- Primary bytes: 476,266,250
- Code range: 0 to 6,879-9,427 per field (48.8-74.3 dBZ maxima)
- Distinct codes per field: 5,747-7,854
- Floor (code 0) share: min 0.569 / median 0.757 / max 0.966, pooled 0.746. 27 samples are at or above 0.80; only 2022-08-27 is above 0.87.
- Monthly median floor share: 0.66-0.67 in December and January, 0.80-0.82 in July to September.

## Judge checks

- **gate.py:** PASS with no warnings.
- **verify.sh:** I re-ran it; it passes in 70 s. It is an independent second decoder that requires byte equality with all 125 built samples. It also checks:
  - the index and manifest totals;
  - the date stride;
  - the bitmap wedge;
  - degeneracy (constant fields, fewer than 1,000 distinct codes, maximum below 20 dBZ, floor share of 0.99 or more);
  - duplicates and consecutive-sample echo overlap.
- **build.sh:** local files only.
- **Bytes:** I inspected 9 samples across all years with stdlib `array`:
  - Distributions are physical: non-zero codes start at 1, the median is about 0 dBZ, q95 is 20-35 dBZ, and maxima are 49-71 dBZ.
  - When rebuilt as a 1059x1799 grid, neighbouring points differ by about 130 codes across a row and about 140 down a column, against about 900 for random pairs. That confirms the row layout and the order-2 integration.
  - ASCII thumbnails show coherent fronts and convection.
  - Over all 7,750 pairs of samples, the highest echo-mask Jaccard is 0.41 and at most 7 non-zero values are identical in 40k sampled points: no near-duplicates.
  - uint16 is the native container for codes of about 14 bits.
- **Rights:** I fetched `noaa-nam.yaml` myself. The licence applies to this bucket, which is not requester-pays. There are no credentials in any script.
- **Novelty:** `novelty.py --terms` matched only this staging recipe, plus an unrelated substring hit in a measured-radar f32 recipe.
  - The `--url` mode crashes on a bracketed URL in another recipe, a tool bug. I grepped all manifests and scripts for the host myself instead: no other recipe uses it.
  - No downstream 16-bit family is NAM, HRRR or simulated reflectivity.
  - The `--type`, `--instrument` and `--archive` breadth keys have 0 matches.
- **Strict v2:** STRONG. Not redundant, no sibling clones, no interleave warnings. Nearest is `dsec_lidar_gt_event_disparity_u16` (fdist 0.497, d_bf 0.29); best_bf is 6.15 with top op `zl.sparse_num`.
- **Fill warning (sampled mode_share 0.84):** justified. Code 0 is the source's physical no-echo floor. It covers 74.6% of points pooled, and 98 of 125 samples are under 80%. The remaining roughly 25% (about 60M values) is rich echo structure. Precedent: `dsec_lidar_gt_event_disparity_u16` was accepted with an 81.6% native fill.
- **Post-cutover date:** the registry announces RRFS replacing NAM on 2026-10-14. The one later date (2026-10-20) still carries generating process 84 and the identical layout, and is kept.
- **Cosmetic nit (no repair needed):** the header comments of `download.sh` and `discover.sh` give the last stride date as 2026-10-26. It is actually 2026-10-20, as the manifest and README state.
