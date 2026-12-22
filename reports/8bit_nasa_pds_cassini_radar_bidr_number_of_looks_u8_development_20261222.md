# Cassini RADAR BIDR number-of-looks uint8 development

## Outcome

Accepted `nasa_pds_cassini_radar_bidr_number_of_looks_u8` from the anonymous
USGS Astrogeology PDS Cassini S3 bucket (`asc-pds-cassini`).

This family is distinct from the accepted `nasa_pds_cassini_radar_bidr_sigma0_u8`
recipe. The earlier recipe takes the USGS-produced BIBQH byte sigma0 (dB)
backscatter images and explicitly excludes the M/L backplanes. This recipe takes
the JPL-produced BILQH product. That is a separate PDS file holding a different
quantity: the per-pixel count of SAR looks averaged into the backscatter value.
The two recipes share no source file. Novelty kind: new quantity from a known
archive.

## Source and rights

- Source: `https://asc-pds-cassini.s3.us-west-2.amazonaws.com/RADAR/CORADR_vvvv/DATA/BIDR/BILQH*.ZIP`
  (data set `CO-SSA-RADAR-5-BIDR-V1.0`, 234 CORADR volumes, `RADAR/superseded/` ignored)
- Pinned plan: `sources.tsv`, SHA-256 `3cc15c8cfcdb09265b8e982c4cb3463574ba984bcec82e9dd1ce6e16ff1151ba`.
  For each product it pins the ZIP size and MD5 (S3 ETag), the member CRC32, the IMG size and MD5, and the label geometry.
- Downloaded ZIP bytes: 10,660,556 (32 objects)
- License basis: the NASA SMD Scientific Information Policy (public release of
  SMD-funded information; mission data released as soon as possible) plus PDS
  archival with no use restriction. The volume AAREADME carries no restriction
  text. Every label declares `PRODUCER_INSTITUTION_NAME = "JET PROPULSION LABORATORY"`.
  This is the same basis as the accepted `nasa_pds_cassini_vims_qube_i16` and
  `nasa_pds_cassini_radar_bidr_sigma0_u8`.

## Shape and conversion

Each natural record is one BILQH product: the whole `LINES x LINE_SAMPLES` uint8
raster of one Titan SAR imaging segment on the oblique-cylindrical 128 pix/deg
grid.

1. Inflate the single DEFLATE member.
2. Skip the attached PDS3 label (`(^IMAGE-1) x RECORD_BYTES`, with RECORD_BYTES
   896–8064 and LABEL_RECORDS 1–5 varying per product).
3. Copy `LINES x LINE_SAMPLES` bytes unchanged in line order.

There is no scaling, remap, crop or tiling. Every label must carry
`SAMPLE_BITS 8`, `SCALING_FACTOR 1`, `OFFSET 0`, `MISSING_CONSTANT 0` and the
NOTE "number of looks used to produce the backscatter values for each pixel".

Selection is content-blind:

1. Take the 159 Titan BILQH products. Enceladus E016 is excluded.
2. Keep the highest version per (flyby, segment).
3. Sort by flyby, then segment.
4. Keep population ordinals 1, 6, …, 156.

The full set is 3.68 GB, over the 1 GB cap, which is why only every 5th product
is taken.

Excluded: the 256 pix/deg BILQI products, the BIM beam mask, the other BIDR
kinds, and superseded files.

`0` (MISSING_CONSTANT, frame pixels outside the swath strip) is kept in place.
7 of the 32 labels carry an unpopulated `CHECKSUM = 0`. Those products are still
covered by the pinned IMG MD5 and the ZIP CRC32.

## Accepted output

- Primary series: `cassini_radar_bidr_number_of_looks_u8` (uint8, native numeric)
- Samples: 32 (28 V03, 4 V02; 8 of them S01), 28 flybys T00A–T126 (2004-10 to 2017-04)
- Primary values and bytes: 591,347,712
- Smallest sample: 688,128 values (T065 S03, 768x896)
- Median sample: 7,602,176 values (mean of the middle two; upper median 7,929,856)
- Largest sample: 91,865,088 values (T039 S06, 11392x8064)
- Missing (0) pixels: 516,972,253 (87.4%); per product 64.6% (T061 S01) to 99.3% (T113 S05);
  22 of 32 products are at least 80% zero
- Non-missing look counts: 74,375,459; multiple-of-4 share 72.6%
- Distinct non-zero counts per product: 4 to 255; the maximum reaches 255 in T00A S01, T019 S05 and T065 S03

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by the judge: `verify_ok samples=32 bytes=591347712 missing_fraction=0.8742`.
  The independent decoder hand-parses the ZIP header, inflates with raw zlib,
  checks the CRC32, IMG MD5 and populated checksum, and byte-compares every sample.
- `build.sh` reads only `$DATA_ROOT/downloads`. A live listing of CORADR_0285
  matches the pinned T126 S01 ZIP and IMG ETags and sizes.
- Bytes: full histograms of all 32 samples.
  - Main swaths are dominated by 8/12/16/28/32 (multiples of 4).
  - High-altitude segments hold 1–8 with graded distributions.
  - Clipping at 255 is real, with an excess at 255 over 250–254.
  - Row width is confirmed: nonzero equality at lag W is well above lag W±k and lag W/2.
- Fill warning (Strict v2 mode_share 0.966): justified. It is the label
  MISSING_CONSTANT outside the swath in the projected frame. The accepted
  sigma0 recipe on the same grid keeps the same fill. Cropping or a fill-based
  product cut would be preparation or content-based selection.
- Novelty: `novelty.py`, URL and term searches, run through a /tmp wrapper
  because the tool crashes on a malformed URL in an existing recipe. The only
  related family is the sigma0 recipe (BIBQH only, excludes L backplanes).
  `--type sar_number_of_looks_map` has no members. Downstream has only the
  sigma0 family.
- Strict v2: OK. best_bf 76.4, top op `zl.delta_int`, gap 3.85%, nearest
  `local:beck2023_koppen_geiger_cmip6_0p1deg_climate_class_u8` at fdist 0.263.
  No redundant series, sibling clones or interleave warnings.
- Rights: the judge fetched the NASA SMD policy page (quote present) and
  scanned AAREADME (no restrictions). No credentials in the recipe.
- Minor documentation note: the builder's summary quoted a 251 M-pixel maximum.
  The real maximum is 91.9 M, which the README states correctly.
