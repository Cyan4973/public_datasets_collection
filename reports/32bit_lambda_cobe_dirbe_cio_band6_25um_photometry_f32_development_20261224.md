# COBE DIRBE CIO Band 6 (25 um) photometry float32 development

## Outcome

Accepted `lambda_cobe_dirbe_cio_band6_25um_photometry_f32`. It emits the native float32 Band 6 (25 um) photometry column `Phot06` from the NASA LAMBDA COBE/DIRBE Calibrated Individual Observations (CIO) Pass 3B daily files.

This is the first COBE/DIRBE family at any width, locally or downstream. The only other recipe on the LAMBDA host is `nasa_wmap_healpix_sky_maps_f32`, which holds full-sky HEALPix microwave maps from a different mission. This recipe holds 1/8-second individual mid-infrared photometer observations. Novelty kind: `new_source`. Strict v2 verdict: OK.

## Source and rights

- Source: `https://lambda.gsfc.nasa.gov/data/cobe/dirbe/cio/DIRBE_CIO_P3B_<YYDDD>.FITS`. The list comes from the publisher's bulk script `dirbe_cio_data_curl.sh` (285 files, 89345..90264, sha256 `1d1328bc…2dade`).
- Selection: every 5th file of the sorted list (57 picks), minus 2 days whose Band 6 column holds no valid value. That leaves 55 files and 3,023,904,960 bytes, pinned by size and NAXIS2 in `selection.tsv`. Per-file sha256 values are logged to `logs/<id>/source_sha256.txt`.
- Rights: COBE/DIRBE is NASA GSFC mission data, a US Government work.
  - The LAMBDA contact page says "There is no cost involved in the use of LAMBDA" and asks only for an acknowledgement.
  - The NASA images-and-media guidance says NASA content is "generally not subject to copyright in the United States", that NASA is "committed to ... making data available to everyone", and it sets non-endorsement and attribution conditions for training models.
  - This is the same basis and host as the accepted WMAP recipe. Both pages are captured and content-checked by `download.sh`.

## Shape and conversion

- Natural record: one daily CIO FITS file. It holds a primary HDU plus one BINTABLE of 109-byte rows, one row per 1/8-s observation, sorted by quad-cube pixel and then by time.
- One sample is the complete `Phot06` column of one day: TTYPE18, TFORM18='1E', TUNIT18='MJy/sr', no TSCAL/TZERO.
- Values are copied bit-for-bit. Only the byte order changes, from big- to little-endian, and stored row order is kept. A sample is therefore a pixel-sorted daily scan, not a time series.
- The data offset is computed by walking the 2880-byte header blocks. The schema (COBE/DIRBE/Pass 3B/ZLREMOV=F/NAXIS1=109/TFIELDS=33, Phot06 at byte 66) and the padded file size are validated.
- Missing values: publisher sentinels ≤ -16375 are kept as stored. The index records per-sample `sentinel_count`/`sentinel_fraction`, stored-dtype min/max and valid min/max.
- Excluded days:
  - 90125: all 521,468 rows are sentinels, found by the whole-file degeneracy check in the first download run.
  - 90230: ten 300-row probes spread over the file were all -16378.
  - No other day is dropped, whatever its sentinel share.

## Accepted output

- Primary samples: 55 (days 89345..90260)
- Primary values: 27,721,209
- Primary bytes: 110,884,836
- Sample size: min 353,504, median 512,496, max 522,492 values
- Sentinels: 1,420,678 (5.12%). Per-day share is min 2.80%, median 3.76%, max 45.46% (day 90120). Observed codes: -16378, -16379, -16380, -16381, -16382, -16383, -16384, -16388, -16389, -16391, -16400.
- Valid values: p1 about 19, median about 28-29, p99 about 100 MJy/sr.
  - 1,362 values are above 700, with a maximum of 5,968.16.
  - 17 small negative non-sentinel values on 7 days, minimum -275.824.
  - No valid value is integral.
- Distinct valid values per day: 2,716 to 6,052 (median 2,995)
- Aggregate decoded SHA-256 (samples concatenated in selection order): `f702f7e948b10522b8bfe4bbdfe4eb0172120d03a38e863b9e7d6fe5e33124cb`
- Strict v2: OK.
  - best_bf 4.43, top op `zl.tokenize_numeric_sorted`, transformer gap -4.86%.
  - Nearest family: `local:ensembl_compara113_fish65_gerp_takifugu_score_f32` at fdist 0.195 (d_bf 18.5%).
  - No redundant series, sibling clones, fill or interleave warnings.

## Judge checks

- `tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- Ran `verify.sh` myself: exit 0.
  - The synthetic-FITS selftest passed.
  - All 55 samples byte-match an independent decode that unpacks every row with a struct built from the 33 TFORM cards.
  - Manifest totals match.
  - `build.sh` and `dirbe_cio.py` contain no network code and read only `.data/downloads`.
  - `download.latest.log` shows 55 validated files.
  - No credentials appear in any script.
- **Lattice structure, measured by me.** This is more precise than the builder's README/manifest wording.
  - On single-gain days, every valid value sits exactly on `g × m × 2^e`, where `g` is a per-day gain and `m` is an integer in [1024, 2048): a 10-bit-mantissa floating lattice. The maximum deviation is 0.0012 step, i.e. float32 rounding.
  - The adjacent step therefore doubles with each octave of brightness. It is about 0.0134 MJy/sr near 14-28, about 0.027 near 28-55, about 0.054 near 55-110, and so on. It does not double "in some stretches".
  - Any factor-of-2 range holds exactly 1,024 distinct values: [32,64) holds 1,024 on every single-gain day checked.
  - The per-day gain drifts from 0.013462 (89345) to 0.013254 (90260).
  - The 9 "double-lattice" days are a single mid-day calibration update, not two offset lattices. On 90130, every valid value before mid-day fits gain 0.0134006 and every value after it fits 0.0133949 (a 0.04% change). The pixel-sorted stored order interleaves the two halves.
  - The manifest lists -16375 among observed sentinels, but it never occurs; -16384 (140,073 values) and five other codes do occur.
  - These wording issues do not change the bytes or the verdict.
- **Width honesty.**
  - This is not the hollow integral-float case of `lambda_wmap_uncal_tod_radiometer_counts_f32` or `usgs_namss_boem_b8784tx_cdp_stack_amplitude_f32`. There are no integral values, the low mantissa byte takes 251-256 distinct values, and the mean count of trailing-zero mantissa bits is 1.3-1.5.
  - Information content is a ≤16-bit pseudo-float code times a calibration gain. This matches the accepted `fairmast_xsx_tcam_soft_xray_f32` precedent: scaled ADC codes in the archive's only, float32, representation.
  - The LAMBDA DIRBE product table offers CIO and Time-Ordered Data, both calibrated, and no raw-count product. A local u16 code would require an inferred per-segment gain, which is an arbitrary remap.
- **Rights.** Read the captured LAMBDA contact page and NASA images-and-media page; the quotes above are verbatim.
- **Novelty.** `novelty.py --url` crashes on an unrelated bracketed URL in the corpus, so I ran a /tmp copy patched to skip unparsable URLs.
  - URL: same host only as WMAP.
  - Terms dirbe/cobe: no hits outside this recipe.
  - `--type`/`--instrument`/`--archive`: 0/0/0.
  - The vocabulary neighbours are SPHEREx/GALEX image rasters and WMAP maps.
- **Volume.** 55 content-blind days, about 111 MB, sized to the downstream target out of a 285-day population. The 27:1 download ratio is forced by the row-interleaved FITS layout, and the absolute kept signal is large.
