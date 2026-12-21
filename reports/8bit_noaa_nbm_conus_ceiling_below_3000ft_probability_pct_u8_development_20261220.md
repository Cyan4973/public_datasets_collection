# NOAA NBM CONUS ceiling-below-3,000-ft probability uint8 development

## Outcome

Accepted `noaa_nbm_conus_ceiling_below_3000ft_probability_pct_u8` from the NOAA National Blend of Models (NBM) v4.2 CONUS GRIB2 archive on the NODD public bucket `s3://noaa-nbm-grib2-pds`.

The family is the calibrated, multi-model blended probability that the cloud ceiling is below 914.5 m AGL (3,000 ft, the MVFR aviation flight-category boundary).

- It is the first NBM source in the corpus.
- Its only same-type neighbour is `ecmwf_opendata_enfo_tpg1_exceedance_probability_grib_u8`. That family is ECMWF ENS 24 h precipitation above 1 mm, on a 0.5 % lattice and a global 0.4° grid.
- This family uses a 1 % lattice on a 2.5 km Lambert-conformal CONUS grid.

## Source and rights

- Files: `https://noaa-nbm-grib2-pds.s3.amazonaws.com/blend.<yyyymmdd>/12/core/blend.t12z.core.f001.co.grib2` plus the wgrib2-style `.idx` sidecar.
- Message selection: the exact descriptor `CEIL:cloud ceiling:1 hour fcst:prob <914.5:prob fcst 5/7:probability forecast`, never the message number (199 of 294 on every day). Length is 3,277,046 bytes on every day.
- Pinning: `scripts/plan.tsv` holds per-day offset, length, whole-file Content-Length and S3 ETag (single-part objects), plus message sha256 for 3 authoring days. Every realized message sha256 is recorded in `messages.tsv` and in the index.
- Download: 52 range GETs, 171.55 MB on disk.
- License: the AWS Open Data Registry `noaa-nbm.yaml` lists `arn:aws:s3:::noaa-nbm-grib2-pds` with "NOAA data disseminated through NODD are open to the public and can be used as desired ... NOAA requests attribution for the use or dissemination of unaltered NOAA data." Access is anonymous with no requester-pays. The data is operational weather guidance with no personal data.

## Shape and conversion

Each natural record is one GRIB2 message: one complete 2345 × 1597 (3,744,965-point) field for one cycle and lead time.

The pure-stdlib walker asserts this layout:
- centre 7/14, production status 0
- grid template 3.30 with the pinned projection, scan mode 0x50
- product template 4.5, category 6 / parameter 13, surface 215, probability 5/7, type 0, limit 91450e-2 m
- DRS 5.0 with R = E = D = 0, nbits 7
- bitmap indicator 255

The 7-bit codes are unpacked with a windowed MSB-first reader, and max ≤ 100 is asserted. The physical value is exactly X %.

Scan mode 0x50 stores rows south to north in boustrophedon order. Every odd stored row is reversed, so each sample is a plain row-major raster (south to north, west to east), the same raster wgrib2 and ecCodes return.

Scope and version window:
- **One quantity per sample:** one threshold, one cycle (12z), one lead time (f001), one grid, one packing.
- **Version start:** NBM v4.2 began with the 2024-05-15 12z run. The bucket shows `grd2txt/` at 11z and `qmd/` instead at 12z that day.
- **Version end:** the grid stops on 2025-05-08, ahead of the announced v4.3 run of 2025-05-20 12z.
- **Exclusions:** the other ceiling thresholds and the VIS, PTYPE, icing and thunder probabilities are left out as siblings or other quantities.

## Accepted output

- Series: `ceiling_below_914m_probability_pct_u8` (primary, native_numeric, uint8)
- Primary samples: 52, every 7th day from 2024-05-16 to 2025-05-08, none missing
- Values per sample: 3,744,965 (shape 1597 × 2345)
- Primary values and bytes: 194,738,180
- nbits: 7 on every day; distinct codes: 101 (0..100) on every day
- Code-0 share: 6.8 %–25.9 % (this is also the largest single-code share; worst 0.2585)
- Field mean: 13.3–37.3 %
- Unique sample sha256: 52 / 52
- Strict v2: OK. Nearest family is `gnomad_v21_exomes_coverage_median_depth_u8` at fdist 0.165, d_bf 8 %, c_top3 8.3 %, gap 1.67 %, not a clone. There are no redundant, sibling, fill or interleave flags.

## Judge checks

- `gate.py` PASS with no warnings.
- I ran `verify.sh` myself: exit 0. It re-decodes all 52 samples byte-exact with an independent per-value decoder and checks orientation on every field.
- I decoded `20241031.grib2` with my own stdlib script and confirmed every header field above. Sample row 0 equals stored row 0. Sample row 1 equals stored row 1 reversed, not unreversed.
- Bytes across 9 spread samples:
  - Horizontal and vertical mean abs diff are about 0.46–0.80 and equal, so the orientation is right.
  - A coarse map shows coherent marine-stratus and frontal structure.
  - Only 0.02 % of pixels are constant across all 52 days.
  - Successive weeks share 5–19 % of pixel values, so there are no near-duplicates.
- build.sh reads only local `.data/downloads`. There are no credentials and no network I/O in the Python.
- License: opened `noaa-nbm.yaml` and confirmed it names the exact bucket.
- Version start: probed the bucket listing for `blend.20240515/11/` and `/12/`.
- Novelty: `novelty.py` (URL, terms, type, instrument, archive, vocabulary) finds no NBM source locally, in the registry, the ledger or downstream. The breadth label is `new_source`: the measurement type already exists, so this is not a new modality.
