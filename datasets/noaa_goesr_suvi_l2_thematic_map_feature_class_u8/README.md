# GOES-R SUVI L2 solar thematic maps: per-pixel feature class (uint8)

The NOAA NCEI operational GOES-R Series Solar Ultraviolet Imager (SUVI)
Level-2 thematic map product (`suvi-l2-thmap`, doi:10.25921/D60Q-G238). Each
4-minute map is a 1280x1280, 2.5 arcsec/pixel helioprojective full-disk image.
Every pixel holds the class that NCEI's probabilistic concentric random-forest
classifier assigned from the six co-temporal SUVI EUV composites
(94/131/171/195/284/304 Å):

| code | feature |
|---:|---|
| 0 | unlabeled |
| 1 | empty_outer_space |
| 3 | bright_region |
| 4 | filament |
| 5 | prominence |
| 6 | coronal_hole |
| 7 | quiet_sun |
| 8 | limb |
| 9 | flare |

The table is read from each file's BINTABLE extension and must match the
pinned table exactly. It is identical for v1-0-2 and v1-0-3 and for GOES-16,
GOES-18 and GOES-19.

## Scope

There are 140 maps, pinned in `sources.tsv` by `discover.sh` on 2026-12-20:

| satellite | instrument | slot | maps | span | streams |
|---|---|---|---:|---|---|
| GOES-16 | FM1 | East | 38 | 2021-04-16 .. 2025-03-26 | dr_ v1-0-2 (20), dr_ v1-0-3 (17), dn_ v1-0-3 (1) |
| GOES-18 | FM3 | West | 60 | 2022-12-07 .. 2026-12-01 | dr_ v1-0-2 (3), dr_ v1-0-3 (18), dn_ v1-0-3 (39) |
| GOES-19 | FM4 | East (1 map at GOES-Test) | 42 | 2025-03-11 .. 2026-12-01 | dn_ v1-0-3 (42) |

Selection rule (`scripts/suvi_discover.py`):

- Selection days are 2021-01-01 + 15·k days, up to 2026-12-15.
- For each satellite and selection day, discovery lists the day prefix with
  S3 ListObjectsV2, following continuation tokens. It parses the file names
  without hard-coding them, groups files by start time and prefers `dn_` over
  `dr_`.
- It then takes the first map at or after 12:00 UTC (at most 15 candidates)
  with size 1,653,120, EMPTY=F, DEGRADED=F and ECLIPSE=0, whose INST_ID and
  DATE-BEG match the file name. It reads these from an 11.5 KB header range
  GET.
- 90 satellite-days were skipped because every candidate had DEGRADED=T. In
  the `dr_` (Realtime) stream, whole days are flagged. This thins GOES-16
  2023 (4 maps) and GOES-18 2022-2023 (6 maps).
- 205 day listings were empty because they fall outside the satellite's
  coverage.
- No selection day held both prefixes, so the dn/dr preference did not change
  the pinned set.

## Output

- Series `thematic_class_u8` holds one sample per map:
  `samples/<id>/thematic_class_u8/g<SAT>_<start>.u8`.
- Each sample is 1,638,400 raw uint8 values in FITS storage order (NAXIS1
  fastest), not cropped and not remapped.
- The total is 140 samples and 229,376,000 bytes. The download is about
  231.6 MB (140 × 1,653,120 bytes plus about 207 KB of evidence).
- `index/<id>/samples.jsonl` adds these fields per sample: satellite, INST_ID,
  ORB_SLOT, `file_prefix`, `product_version`, DATA_SRC, DATE-BEG, source key,
  MD5, the code histogram, min/max and SHA-256.
- `index/<id>/skipped.tsv` lists the maps that build.sh skipped. It is
  expected to be empty.
- Realized code presence (build of 2026-12-20): codes 1, 3, 5, 7 and 8 appear
  in all 140 maps, 6 (coronal hole) in 129, 4 (filament) in 126 and 9 (flare)
  in 10. Code 0 (unlabeled) does not appear in any selected map. Pooled pixel
  shares: 1 69.4%, 7 25.0%, 3 3.5%, 6 0.9%, 5 0.6%, 8 0.6%, 4 0.04%,
  9 < 0.01%. No map was skipped.

## Validation

- `download.sh` checks the pinned size, MD5 (the S3 ETag), FITS structure,
  DATASUM of the image and the label table, label table, code set
  {0,1,3..9}, DATE-BEG and INST_ID.
- It also fetches the NCEI ISO record (rights phrases are checked) and the
  SUVI L2 ReadMe (MD5 is pinned).
- `build.sh` repeats these checks. It skips maps with EMPTY=T or DEGRADED=T,
  maps where one code is at least 95%, and maps with fewer than 3 codes.
- `verify.sh` decodes every file again with an independent card scanner and
  DATASUM, then compares bytes and all index fields. It re-derives the skip
  set and checks at least 10 samples per satellite, at least 7 codes overall,
  unique sample contents and the manifest totals.

## Rights

- **Licence basis.** This is a U.S. Government work (NOAA NCEI, 17 U.S.C.
  105). The NCEI ISO record states no use restriction. It gives only a
  citation request and liability disclaimers.
- **Citation.** Darnel, Jonathan; Seaton, Daniel; Hsu, Vicki (2018): GOES-R
  Series Level 2 Solar Ultraviolet Imager (SUVI) Products. NOAA NCEI.
  https://doi.org/10.25921/D60Q-G238.
- **Caveat.** The SUVI L2 ReadMe (Nov 2026) says "Do not redistribute these
  files. Refer all users to the NCEI file distribution site". The recipe does
  not redistribute files. It fetches from NCEI and emits decoded arrays
  locally. See the manifest licence notes.

## Known product caveats (from the NCEI ReadMe)

- GOES-16 coordinate registration is accurate only to about ±2 pixels.
- Since about 2025-05-21 17:00 UTC, L1b radiometric units have been wrong,
  for example 94 Å is about 1.8 times too bright. NCEI states that this
  affects thematic map performance. 73 of the 140 maps (G18 35, G19 38) are
  after that date. They use the same code table and classifier family, and
  they are kept as the product NCEI distributes.
- The headers differ between versions. v1-0-2 uses `MAP_MTHD`; v1-0-3 adds
  `ALGORTHM` and `TRAINING` (e.g. `rf_prob_model_g19_sk15.h5`). Per-satellite
  trained models are used.

## Running

```
bash staging/noaa_goesr_suvi_l2_thematic_map_feature_class_u8/download.sh
bash staging/noaa_goesr_suvi_l2_thematic_map_feature_class_u8/build.sh
bash staging/noaa_goesr_suvi_l2_thematic_map_feature_class_u8/verify.sh
```

`discover.sh` makes metadata requests only. Re-run it only to re-pin the
selection.
