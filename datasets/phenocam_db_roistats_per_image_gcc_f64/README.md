# PhenoCam DB ROI per-image gcc (float64)

Per-image **green chromatic coordinate** `gcc = G/(R+G+B)` of the
deciduous-broadleaf (DB) canopy region of interest of PhenoCam Network
repeat-photography cameras. One sample per camera site: the `gcc` column of
that site's `<site>_DB_<seq>_roistats.csv`, every processed image dated on or
before **2026-11-30**, in stored row order, little-endian IEEE-754 float64.

- Source: PhenoCam archive, Northern Arizona University
  (`https://phenocam.nau.edu/data/archive/<site>/ROI/<roi>_roistats.csv`),
  ROI list from `https://phenocam.nau.edu/api/roilists/?format=json&limit=2000`.
- License: CC BY 4.0. The PhenoCam Fair Use Data Policy (updated 3 March 2026,
  <https://phenocam.nau.edu/webcam/fairuse_statement/>) says: "imagery and data
  from the PhenoCam archive are made publicly available, without restriction,
  following the CC BY 4.0 license". `download.sh` and `build.sh` fetch the
  page and check it. Use the acknowledgment text from that page, plus
  site-specific acknowledgments.

## Selection (pinned in `selection.tsv`)

The rule was applied once, to the 2026-12-23 roilists API page (1,663 ROIs,
`next` null):

1. `roitype == "DB"` and `site_years >= 5`, giving 153 ROIs over 131 sites.
2. Exactly one ROI per site: most `site_years`, ties broken by the lowest
   `sequence_number`. For example `harvard_DB_0001` beats `harvard_DB_1000`:
   both cover the same images at 18.6 site-years. This avoids near-duplicate
   series from two masks over the same images. Sites whose camera was replaced
   (e.g. `queens` 1000 → 2000) contribute only their longest ROI.

The result is 131 ROIs: 104 active and 27 retired cameras, first images from
2001 to 2021. At authoring the roistats files totalled 3,099,058,214 bytes
(HEAD), from 0.6 MB (marcell, one image per day) to 80.7 MB (proctor).
`check-api` re-applies the rule to the downloaded API page and reports any
difference, but the pin is what counts.

## Live files and reproducibility

Active roistats files are regenerated and appended every day, so they cannot
be sha-pinned:

- `build.sh` uses only rows with `date <= 2026-11-30`.
- `pinned_output.tsv` is written once from the first build (`phenocam_gcc.py
  pin`). It records the value count and sample sha256 of each ROI, plus any
  whole-file exclusions.
- `verify.sh` fails if a re-downloaded copy gives different counts or hashes,
  for example after upstream reprocessing of older rows, and names the
  drifted ROIs. Set `PHENOCAM_ALLOW_DRIFT=1` to accept such a copy; the drift
  is still reported.
- `download.sh` reuses an existing file that still passes validation. It
  re-fetches a file from byte 0 if a resumed transfer fails validation.

## Conversion

- Skip the 17 `#` header lines. Locate `date`, `filename`, `mask_index` and
  `gcc` by column name.
- Rows dated after the cutoff are not used.
- `gcc` equal to `NA` or empty: the row is dropped and counted.
- A token not matching `^[01]\.[0-9]{5}$` within 0..1 is dropped and counted
  as off-lattice. A file is excluded whole if such tokens exceed 0.1% of its
  non-NA tokens, if fewer than 1,000 values remain, if fewer than 100
  distinct values remain, or if more than 1% of its used rows repeat an image
  filename already seen. The last rule catches files where every image is
  processed with two ROI masks and the rows alternate mask A / mask B, which
  would put two interleaved series in one sample.
- `float(token)` is packed as `<d`. No sorting and no dedupe. Changes of
  `mask_index` inside a file (ROI mask redrawn after a camera shift) are part
  of the native product: they are kept and counted per sample. Duplicate image
  rows and backwards dates are kept and counted too.
- Sample path: `samples/<id>/gcc_f64/<roi_name>.bin`. Per-sample statistics
  are in `index/<id>/samples.jsonl`, totals and exclusions in
  `filtered/<id>/ingest_stats.json`.

## Realized output (build of 2026-12-23)

- 129 samples, 12,296,118 values, 98,368,944 bytes. Per sample: min 2,534
  values (marcell), median 88,527, max 351,690.
- Excluded by the interleave rule: `NEON.D05.STEI.DP1.00033_DB_1000`
  (83,829 duplicate-image rows of 179,814) and `caryinstitute_DB_1000`
  (48,471 of 223,064).
- 0 off-lattice tokens. 503,523 NA gcc rows were dropped, mostly in
  `woodshole_DB_1000`. 51,492 rows were dated after the cutoff.
- Kept native irregularities: 542 mask_index changes over 69 files, 58
  duplicate-image rows (at most 28 in one file), and 0 date regressions.
  Black or saturated frames leave 36 values below 0.05 or above 0.8, in
  ICOSFR-Fon1, shenandoah and woodshole.
- zlsim Strict v2: OK, not redundant. Nearest is `jpl_cad_h` at feature
  distance 0.116, and the best foreign compressor is about 19-23% worse.

## Width honesty

gcc is printed with five decimals (about five significant digits), so the
decimal value also survives a float32 round trip. Build counts this per
sample (`f32_print_lossless_values`). The emitted doubles are not
float32-exact values, though. Each is the nearest float64 to `n/1e5`, and
verify asserts this for every value (`v == n/100000.0` and
`'%.5f' % v == token`). Low-digit decimal text parsed to f64 has precedent:
GRAV-D 0.01 mGal gravity, fastText 4-decimal vectors.

## Not emitted

`rcc`, the R/G/B means, standard deviations, quantiles and correlations,
`solar_elev`, `exposure`, `awbflag` and `mask_index`. This is a deliberate
single-quantity family.

## Files

- `download.sh`: license page, API page, 131 roistats files (resumable curl,
  semantic validation)
- `build.sh` / `verify.sh`: wrappers around `scripts/phenocam_gcc.py`
- `scripts/phenocam_gcc.py`: selftest, check-license, check-api, check-csv,
  build, verify, pin. Pure standard library, with two independent parsers.
- `selection.tsv`: the pinned ROI list; `pinned_output.tsv`: realized per-ROI
  output (created at build time)
