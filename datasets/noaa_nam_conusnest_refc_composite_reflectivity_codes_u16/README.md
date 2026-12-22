# NOAA NAM CONUS Nest Simulated Composite Reflectivity (REFC), 00 UTC f01, Every 15th Day 2021-2026, GRIB2 Codes UInt16

This recipe collects 125 complete fields of model-simulated composite radar reflectivity
(REFC: the maximum simulated reflectivity factor in each column). They come from NOAA's
North American Mesoscale (NAM) CONUS nest, a 3 km convection-allowing NMMB run, and
cover the 1799 x 1059 Lambert-conformal CONUS grid. Each field is from the 00 UTC cycle
at forecast hour 1 (valid 01 UTC). Each sample is one GRIB2 message, decoded from
complex packing with order-2 spatial differencing (data template 5.3) into the integer
codes that NOAA stores, for the 1,905,065 grid points that are present under the
message's bitmap.

- Source: NOAA NODD bucket `s3://noaa-nam-pds`, anonymous HTTPS. Each message is
  fetched by HTTP range request, using the byte offsets from the file's `.idx` sidecar.
  The file is `nam.<yyyymmdd>/nam.t00z.conusnest.hiresf01.tm00.grib2`. Whole files
  (~0.95 GB) are never fetched.
- License: NOAA NODD open data. The AWS registry entry
  (`https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-nam.yaml`,
  checked 2026-12-22) says the data "are open to the public and can be used as desired".
  NOAA asks for attribution and forbids implying NOAA endorsement. It is the same text as
  for the accepted HRRR CAPE and GEFS AOD recipes.

## Quantity and codes

Physical value dBZ = (R + X * 2^E) / 10^D, with R = -2000, E = 0 and D = 2 in every
message. That gives dBZ = (X - 2000) / 100: one code step is 0.01 dBZ. Code 0 is the
-20 dBZ floor that NCEP writes where the column holds no hydrometeors. Stratiform rain,
snow and ice cloud sit at roughly codes 1,000-4,000 (-10..20 dBZ). Convective cores reach
8,000-9,500 (60-75 dBZ).

Probe fields (fully decoded at authoring, 2026-12-22; build and verify decoders agree
byte for byte):

| date (00z f01) | message bytes | groups | max code (dBZ) | distinct codes | floor share | >= 20 dBZ share |
| --- | --- | --- | --- | --- | --- | --- |
| 2021-09-16 | 1,132,790 | 51,845 | 9,064 (70.6) | 7,661 | 0.789 | 0.036 |
| 2022-08-27 | 407,321 | 13,603 | 8,013 (60.1) | 6,510 | 0.966 | 0.006 |
| 2024-01-14 | 1,408,096 | 48,845 | 8,239 (62.4) | 7,139 | 0.623 | 0.046 |
| 2024-07-13 | 1,117,606 | 60,753 | 9,093 (70.9) | 7,541 | 0.824 | 0.020 |

## Fill share (the main caveat)

The -20 dBZ floor (code 0) dominates every field. Realized over all 125 built samples
(2026-12-22): floor share min / median / max = 0.569 / 0.757 / 0.966, pooled 0.746;
27 samples are at or above 0.80 and only one (2022-08-27) is above 0.87. Monthly median
floor share runs from 0.66-0.67 (December, January) to 0.80-0.82 (July-September). Strict
v2 reports a fill warning (its sampled mode_share is 0.84). Code 0 is the model's physical
no-echo floor, not a missing-value sentinel. Notes:

- The screener suggested weighting the dates toward the warm season to lower the floor
  share. The probes point the other way: the January field (broad winter
  stratiform/snow shields) has the lowest floor share (0.62), while the July and
  late-August evening fields have the highest (0.82, 0.97). The recipe therefore keeps
  an even, content-neutral 15-day stride across all seasons and reports the floor share
  of each sample in the index (`floor_fraction`) and in `filtered/<id>/field_stats.tsv`.
  It does not mix cycles or leads, and it does not drop quiet days.
- 2022-08-27 is an unusually quiet field: 96.6% floor and only 13.6k packing groups. Its
  layout matches the pin exactly, and it still has a 60 dBZ maximum and 6,510 distinct
  codes. It is kept as a genuine natural record. verify.sh only rejects fields with a
  floor share of 0.99 or more.
- Away from the floor, the material is information-rich: 5,747-7,854 distinct codes per
  realized field on a 0.01 dBZ lattice (max code 6,879-9,427, i.e. 48.8-74.3 dBZ), with
  sharp-edged echo patches.

## Selection and homogeneity

- One quantity (REFC, entire atmosphere), one model (NAM CONUS nest, generating process
  84), one cycle (00 UTC), one lead (f01), one grid (3.30, 1799 x 1059, scan mode 0x40),
  one packing lattice (R = -2000, E = 0, D = 2, nbits 15) and one fixed bitmap. All of
  these are asserted for every message in download, build and verify.
- Date rule: every 15th day from 2021-09-16 (the first daily prefix of the bucket) through
  2026-11-03 (the last prefix on 2026-12-22). That gives 125 candidates, 2021-09-16 ..
  2026-10-20. All 125 were present and matched the pin, so none was dropped
  (`scripts/candidates_all.tsv`). The year split is 8 / 24 / 24 / 25 / 24 / 20 from
  2021 to 2026, with 10-13 dates per calendar month.
- The registry entry says NAM is replaced by RRFS effective 2026-10-14. Daily prefixes
  continue to 2026-11-03, and the one post-cutover date in the plan (2026-10-20) still
  carries generating process 84 (NAM), the same grid and the same packing. It is kept on
  that evidence. Whether it is the last NAM output or a parallel run was not
  investigated further.

## Bitmap and sample layout

Section 6 holds an explicit bitmap that is identical in every probed message (sha256
`066d3b461406471f5c7f86c0fd08742f431e832c185098e1d59bb6f8a9b47798` over the bitmap bytes).
Its 76 zero bits form a wedge in the south-east corner: in scan rows 0-22, counting from
the south, the last 6 down to 1 columns are absent. These points lie outside the nest's own
domain. Section 5 counts only the present points (ndata = 1,905,065), and both the
differencing and the packing run over that present-point sequence. Each sample is
therefore a 1-D vector of 1,905,065 little-endian uint16 codes in GRIB scan order (rows
south to north, columns west to east), with the 76 absent points skipped. Nothing is
filled in. verify.sh checks the exact masked positions.

## Scripts

- `discover.sh` regenerates `scripts/plan.tsv` (date, offset, length, sha256) and
  `scripts/candidates_all.tsv` from the rule above. It pages through the anonymous S3
  `list-type=2` listing for the daily prefixes, then fetches each candidate's `.idx`. It
  locates the unique REFC line; the end is the next larger offset, because sub-messages
  such as `15.1`/`15.2` share one offset. It then range-fetches the first 400 bytes of the
  message and checks sections 1-5 and the section-6 indicator against the pin. It is not
  part of the download path.
- `download.sh` fetches about 164 MB in total (157.5 MB of messages plus about 6 MB of
  idx files). For each date it fetches the `.idx` and checks that REFC still sits at the
  pinned range. It then range-GETs exactly that message, with every range validated as
  numeric and under 4 MB and curl capped with `--max-filesize`. It checks the length, the
  `GRIB`/`7777` framing and the sha256 where one is pinned, and finally fully decodes the
  message with every layout assertion. Realized sha256 values go to
  `downloads/<id>/messages.tsv`. All 125 message sha256 values from the first full
  download (2026-12-22) are now pinned in `plan.tsv`, so download, build and verify
  reject any changed byte. Re-running `discover.sh` would reset them to `-`.
- `build.sh` decodes each message to `samples/<id>/refc_codes_u16/<yyyymmdd>.bin`. It also
  writes `index/<id>/samples.jsonl`, with R, E, D, nbits, groups, bitmap sha256, code and
  dBZ ranges, floor share, >= 20 dBZ share and checksums, plus
  `filtered/<id>/field_stats.tsv`. Decoding takes about 0.4 s per field.
- `verify.sh` runs `scripts/verify_refc.py`. It re-derives every field with an independent
  section walker (WMO 1-based octets), an independent bitmap reader and a per-value
  streaming bit reader with two-pass integration, and requires byte equality with the
  built sample. It also checks the index, the manifest totals and the date rule (15-day
  stride, all six years, all 12 months), and that the bitmap is the same in every
  message. Finally it rejects degenerate fields: constant fields, fewer than 1,000 distinct
  codes, a maximum below 20 dBZ, a floor share of 0.99 or more, a dominant code other than
  the floor, duplicates, and consecutive samples sharing more than 50% of their echo
  points.
- `scripts/nam_refc_grib2.py selftest` runs at the start of download and build. It
  round-trips synthetic fields through a test-only template-5.3 encoder, covering
  order 1 and 2, 1-4 extra-descriptor octets, width-0 groups, length increments of 1-3
  and reflectivity-like floor-plus-patches fields. It also checks a synthetic
  1,905,141-point bitmap with 76 masked points. The decoder core comes from the accepted
  HRRR CAPE and GEFS AOD recipes; the bitmap handling is new.

## Novelty and risks

- No simulated-reflectivity field and no NAM output exist in the local corpus. The
  nearest 16-bit families are other NODD GRIB-code recipes:
  `noaa_hrrr_conus_sfc_cape_grib_codes_u16` (a different model and quantity, CAPE on a
  10 J/kg lattice, on the same 1799 x 1059 grid) and `noaa_mrms_conus_echotop18_codes_u16`
  (measured radar echo-top heights, template 5.41). Measured-radar 16-bit families are
  `unidata_nexrad_level2_khgx_beryl_zdr_u16` and `dwd_radolan_rw_precip_i16`. Strict v2
  (run at build, 2026-12-22): verdict STRONG, not redundant, no sibling clones. The nearest
  neighbour by feature distance is `dsec_lidar_gt_event_disparity_u16` (fdist 0.497, d_bf
  0.29), then Sentinel-2 L2A reflectance (0.52-0.54) and RADOLAN RW (0.59, d_bf 2.1); none
  meets the clone thresholds. Best ratio 6.15 with top op `zl.sparse_num`.
- Fill share: see above.
- Authoring incident: a probe-script bug (an unguarded empty byte range) briefly fetched
  three whole conusnest files (about 2.8 GB) into `/tmp`. They were deleted at once. The
  recipe scripts guard against this: every range is validated, and every curl call has
  `--max-filesize`.
